"""Local screenshot intake for the Campaign Progress Tracker (Tiến độ): OCR, field parsers, review.

What it does, and nothing more:
- Takes a screenshot the player pasted or picked (PNG, JPEG or BMP bytes, or a data: URL) of one of
  four screens: campaign map, quest journal, permanent rewards, Conquerors battle result.
- Reads its text with the OCR built into Windows (Windows.Media.Ocr through PowerShell 5.1), on this
  machine only. Nothing is sent to any network service.
- Matches the text against the catalog (objective names and aliases, reward wording, area names) and
  returns an editable preview. Only those fields are recognized; everything else is ignored.
- Writes nothing until the player confirms the preview (`confirm`). The image and the OCR text are
  not stored unless the player asks to keep the image (`keep_image=True`, removable with
  `delete_image`).

What a screenshot can prove is limited, so most fields ask for confirmation: a quest name in the
journal only shows the quest is listed, an area name on the map does not prove a visit, and reward
wording can also be an item modifier. When Windows OCR is not available, the preview is empty with a
reason and the player enters everything by hand (manual entry never needs OCR).
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import unicodedata
from dataclasses import dataclass, field
from difflib import SequenceMatcher, get_close_matches
from functools import cache
from pathlib import Path
from typing import Any, Callable, Iterable, TypedDict

from . import campaign, cleanup, db
from .campaign_contracts import CONFIDENCE

SCREENS = ("auto", "campaign_map", "quest_journal", "rewards", "battle_result")
MAX_IMAGE_BYTES = 20 * 1024 * 1024
OCR_TIMEOUT = 30.0
ENGINE = "windows.media.ocr"
MATCH_THRESHOLD = 0.75      # below: the field needs confirmation and lists alternatives
MIN_SCORE = 0.6             # below: the line is not about anything in the catalog
HIGH_SCORE = 0.92
TIE_MARGIN = 0.02           # two targets this close are ambiguous
WINDOW_PENALTY = 0.95       # a name found inside a longer line scores a little lower than the whole line
MAX_ALTERNATIVES = 3
MIN_NAME_CHARS = 4
IMAGES_DIR = "campaign_screens"
_SHA_RE = re.compile(r"^[0-9a-f]{64}$")
_DATA_URL_RE = re.compile(r"^data:image/[a-z0-9.+-]+;base64,", re.IGNORECASE)
_RANK = {c: i for i, c in enumerate(CONFIDENCE)}  # high=0, medium=1, low=2

QUEST_CATEGORIES = ("story_quest", "side_quest", "ascendancy_trial", "troop_unlock")
COMPLETED_MARKERS = ("completed", "complete", "done", "finished")
COMPLETED_SYMBOLS = ("✓", "✔", "☑")
VICTORY_WORDS = ("victory", "victorious")
DEFEAT_WORDS = ("defeat", "defeated")
SCREEN_KEYWORDS: dict[str, tuple[tuple[str, int], ...]] = {
    "battle_result": (("victory", 3), ("defeat", 3), ("battle", 1), ("conquerors", 1), ("troops", 1),
                      ("casualties", 1), ("retreat", 1)),
    "quest_journal": (("quest", 1), ("quests", 2), ("journal", 3), ("objectives", 1)),
    "campaign_map": (("world map", 3), ("waypoint", 1), ("waypoints", 1), ("map", 1)),
    "rewards": (("reward", 2), ("rewards", 2), ("passive skill points", 1), ("book of specialisation", 1),
                ("to spirit", 1), ("resistance", 1)),
}


class OcrLine(TypedDict):
    text: str
    box: list[float] | None   # [x, y, w, h], normalized 0..1


class OcrError(RuntimeError):
    """The OCR engine ran but failed on this image."""


class OcrUnavailable(OcrError):
    """No usable OCR engine on this machine."""


# ---------------------------------------------------------------- image input


_MAGIC = ((b"\x89PNG\r\n\x1a\n", "png"), (b"\xff\xd8\xff", "jpg"))
_BMP_HEADER_SIZES = {12, 40, 52, 56, 64, 108, 124}


def _image_type(data: bytes) -> str | None:
    for magic, ext in _MAGIC:
        if data.startswith(magic):
            return ext
    if data[:2] == b"BM" and len(data) >= 26 and int.from_bytes(data[14:18], "little") in _BMP_HEADER_SIZES:
        return "bmp"
    return None


def load_image(image: bytes | bytearray | str) -> tuple[bytes, str]:
    """Raw bytes and extension (png|jpg|bmp) of a screenshot given as bytes or a data:image URL."""
    if isinstance(image, str):
        image = _decode_data_url(image)
    if not isinstance(image, (bytes, bytearray)):
        raise ValueError(f"screenshot must be image bytes or a data:image URL, not {type(image).__name__}")
    data = bytes(image)
    if not data:
        raise ValueError("the screenshot is empty")
    if len(data) > MAX_IMAGE_BYTES:
        raise ValueError(f"the screenshot is {len(data) // (1024 * 1024)} MB; the limit is "
                         f"{MAX_IMAGE_BYTES // (1024 * 1024)} MB")
    ext = _image_type(data)
    if ext is None:
        raise ValueError("not a PNG, JPEG or BMP image: paste a screenshot or pick an image file")
    return data, ext


def _decode_data_url(url: str) -> bytes:
    head = _DATA_URL_RE.match(url.strip())
    if head is None:
        raise ValueError("expected a data:image/...;base64, URL")
    payload = re.sub(r"\s+", "", url.strip()[head.end():])
    if len(payload) * 3 // 4 > MAX_IMAGE_BYTES + 2:
        raise ValueError(f"the screenshot is larger than {MAX_IMAGE_BYTES // (1024 * 1024)} MB")
    try:
        return base64.b64decode(payload, validate=True)
    except (binascii.Error, ValueError) as e:
        raise ValueError(f"the data URL is not valid base64: {e}") from e


# ---------------------------------------------------------------- Windows OCR backend

# Runs in Windows PowerShell 5.1. The image path and the mode come from environment variables, so
# nothing from the caller is ever pasted into the script text.
_PS_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
try {
    Add-Type -AssemblyName System.Runtime.WindowsRuntime
    $null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
    $null = [Windows.Storage.StorageFile, Windows.Storage, ContentType = WindowsRuntime]
    $null = [Windows.Storage.Streams.IRandomAccessStream, Windows.Storage.Streams, ContentType = WindowsRuntime]
    $null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics, ContentType = WindowsRuntime]
    $asTask = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
        $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
        $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' } | Select-Object -First 1
    function Await($op, [Type]$type) {
        $task = $asTask.MakeGenericMethod($type).Invoke($null, @($op))
        $null = $task.Wait(-1)
        $task.Result
    }
    $langs = @([Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages)
    $tags = @($langs | ForEach-Object { $_.LanguageTag })
    $lang = $langs | Where-Object { $_.LanguageTag -eq 'en-US' } | Select-Object -First 1
    if (-not $lang) { $lang = $langs | Where-Object { $_.LanguageTag -like 'en*' } | Select-Object -First 1 }
    $english = $null
    if ($lang) { $english = $lang.LanguageTag }
    if ($env:POE2C_OCR_MODE -eq 'probe') {
        @{ ok = $true; languages = $tags; english = $english } | ConvertTo-Json -Compress
        return
    }
    if (-not $lang) { throw 'no English OCR language is installed' }
    $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($lang)
    if (-not $engine) { throw "cannot create an OCR engine for $english" }
    $tFile = [Windows.Storage.StorageFile]
    $tStream = [Windows.Storage.Streams.IRandomAccessStream]
    $tDecoder = [Windows.Graphics.Imaging.BitmapDecoder]
    $file = Await ($tFile::GetFileFromPathAsync($env:POE2C_OCR_IMAGE)) $tFile
    $stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) $tStream
    try {
        $decoder = Await ($tDecoder::CreateAsync($stream)) $tDecoder
        $bitmap = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
        $result = Await ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
        $lines = @(foreach ($line in $result.Lines) {
            @{ text = $line.Text; words = @(foreach ($w in $line.Words) {
                $r = $w.BoundingRect
                @{ x = $r.X; y = $r.Y; w = $r.Width; h = $r.Height } }) } })
        @{ ok = $true; language = $english; width = $bitmap.PixelWidth; height = $bitmap.PixelHeight;
           lines = $lines } | ConvertTo-Json -Depth 6 -Compress
    } finally { $stream.Dispose() }
} catch {
    @{ ok = $false; error = $_.Exception.Message } | ConvertTo-Json -Compress
}
"""


def _stdin_command() -> str:
    # `powershell -Command -` reads stdin line by line and silently stops at a multi-line block that is
    # not followed by a blank line, so the script travels as one line that decodes and runs it.
    b64 = base64.b64encode(_PS_SCRIPT.encode("utf-8")).decode("ascii")
    return (f"& ([ScriptBlock]::Create([System.Text.Encoding]::UTF8.GetString("
            f"[System.Convert]::FromBase64String('{b64}'))))\n")


def _run_powershell(mode: str, image_path: Path | None = None, timeout: float = OCR_TIMEOUT) -> dict[str, Any]:
    env = dict(os.environ, POE2C_OCR_MODE=mode, POE2C_OCR_IMAGE=str(image_path or ""))
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", "-"], input=_stdin_command().encode("utf-8"),
            capture_output=True, timeout=timeout, env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except FileNotFoundError as e:
        raise OcrUnavailable("Windows PowerShell (powershell.exe) was not found") from e
    except subprocess.TimeoutExpired as e:
        raise OcrError(f"Windows OCR did not answer within {timeout:.0f} s") from e
    out = proc.stdout.decode("utf-8", errors="replace").strip()
    try:
        answer = json.loads(out.splitlines()[-1]) if out else None
    except ValueError:
        answer = None
    if not isinstance(answer, dict):
        err = proc.stderr.decode("utf-8", errors="replace").strip()[:300]
        raise OcrError(f"Windows OCR gave no readable answer (exit {proc.returncode}){': ' + err if err else ''}")
    if not answer.get("ok"):
        raise OcrError(f"Windows OCR failed: {answer.get('error') or 'unknown error'}")
    return answer


@cache
def _probe() -> dict[str, Any]:
    status: dict[str, Any] = {"available": False, "engine": None, "languages": [], "reason": None}
    if sys.platform != "win32":
        status["reason"] = "screenshot recognition uses the OCR built into Windows 10/11; enter progress by hand"
        return status
    try:
        answer = _run_powershell("probe", timeout=OCR_TIMEOUT)
    except OcrError as e:
        status["reason"] = f"Windows OCR is not usable here: {e}"
        return status
    langs = answer.get("languages") or []
    status["languages"] = [langs] if isinstance(langs, str) else list(langs)
    if not answer.get("english"):
        status["reason"] = ("no English OCR language is installed (game text is English): add English in "
                            "Settings > Time & language > Language & region, then restart the app")
        return status
    status.update(available=True, engine=ENGINE, english=answer["english"])
    return status


def engine_status() -> dict[str, Any]:
    """{available, engine, languages, reason}; probed once per process (PowerShell start-up is slow)."""
    s = _probe()
    return {"available": s["available"], "engine": s["engine"], "languages": list(s["languages"]),
            "reason": s["reason"]}


def _union_box(words: Iterable[dict[str, Any]], width: float, height: float) -> list[float] | None:
    rects = [w for w in words if isinstance(w, dict)]
    if not rects or width <= 0 or height <= 0:
        return None
    x0 = min(float(r["x"]) for r in rects)
    y0 = min(float(r["y"]) for r in rects)
    x1 = max(float(r["x"]) + float(r["w"]) for r in rects)
    y1 = max(float(r["y"]) + float(r["h"]) for r in rects)
    return [round(max(0.0, x0 / width), 4), round(max(0.0, y0 / height), 4),
            round(min(1.0, (x1 - x0) / width), 4), round(min(1.0, (y1 - y0) / height), 4)]


def windows_ocr(image_path: Path) -> list[OcrLine]:
    """Lines of text with normalized boxes, read by Windows.Media.Ocr with an English recognizer."""
    status = engine_status()
    if not status["available"]:
        raise OcrUnavailable(status["reason"] or "Windows OCR is not available")
    answer = _run_powershell("recognize", image_path)
    width, height = float(answer.get("width") or 0), float(answer.get("height") or 0)
    raw = answer.get("lines") or []
    lines: list[OcrLine] = []
    for line in [raw] if isinstance(raw, dict) else raw:
        words = line.get("words") or []
        words = [words] if isinstance(words, dict) else words
        lines.append({"text": str(line.get("text") or ""), "box": _union_box(words, width, height)})
    return lines


# Injectable: tests (and other engines) replace it with a callable (image_path) -> list[OcrLine].
BACKEND: Callable[[Path], list[OcrLine]] = windows_ocr


def _backend_status() -> dict[str, Any]:
    if BACKEND is windows_ocr:
        return engine_status()
    name = getattr(BACKEND, "engine_name", None) or getattr(BACKEND, "__name__", None) or "custom"
    return {"available": True, "engine": str(name), "languages": [], "reason": None}


# ---------------------------------------------------------------- text matching


def _fix_token(tok: str) -> str:
    # OCR reads letters as look-alike digits inside words ("Ge0nor"); pure numbers stay numbers.
    if re.search(r"[a-z]", tok) and re.search(r"\d", tok):
        return tok.translate(str.maketrans("015", "ols"))
    return tok


def normalize(text: str) -> str:
    """Case-folded, accent-free words: punctuation, apostrophes, '+' and '%' dropped."""
    t = unicodedata.normalize("NFKD", text or "")
    t = "".join(c for c in t if not unicodedata.combining(c)).casefold()
    t = re.sub(r"['‘’`´]", "", t)
    t = re.sub(r"[^a-z0-9 ]+", " ", t)
    return " ".join(_fix_token(tok) for tok in t.split())


@dataclass(frozen=True)
class Target:
    value: str
    objective_id: str | None = None
    reward_id: str | None = None
    area_id: str | None = None

    def as_dict(self, score: float) -> dict[str, Any]:
        return {"value": self.value, "objective_id": self.objective_id, "reward_id": self.reward_id,
                "area_id": self.area_id, "score": round(score, 3)}


@dataclass
class Candidate:
    norm: str
    tokens: tuple[str, ...]
    numbers: tuple[str, ...]
    targets: list[Target] = field(default_factory=list)


def _candidates(pairs: Iterable[tuple[str | None, Target]]) -> list[Candidate]:
    """One candidate per normalized text; texts shared by several targets keep all of them."""
    by_norm: dict[str, Candidate] = {}
    for text, target in pairs:
        norm = normalize(text or "")
        if len(norm.replace(" ", "")) < MIN_NAME_CHARS:
            continue
        cand = by_norm.setdefault(norm, Candidate(norm, tuple(norm.split()), tuple(re.findall(r"\d+", norm))))
        if target not in cand.targets:
            cand.targets.append(target)
    return list(by_norm.values())


def _ratio(sm: SequenceMatcher, text: str, floor: float) -> float:
    sm.set_seq1(text)
    if sm.real_quick_ratio() < floor or sm.quick_ratio() < floor:
        return 0.0
    return sm.ratio()


def _score(tokens: list[str], cand: Candidate, sm: SequenceMatcher) -> float:
    """Similarity of a line to a candidate: the whole line, or the best run of words inside it."""
    def checked(text: str, raw: float) -> float:
        if cand.numbers and tuple(re.findall(r"\d+", text)) != cand.numbers:
            return raw * 0.6  # "+5% to Fire Resistance" is not "+10% to Fire Resistance"
        return raw

    whole = " ".join(tokens)
    best = checked(whole, _ratio(sm, whole, MIN_SCORE))
    n = len(cand.tokens)
    for size in (n, n + 1):
        if len(tokens) <= size:
            continue
        for i in range(len(tokens) - size + 1):
            text = " ".join(tokens[i:i + size])
            best = max(best, checked(text, _ratio(sm, text, MIN_SCORE / WINDOW_PENALTY) * WINDOW_PENALTY))
    return best


def match(text: str, candidates: list[Candidate]) -> list[tuple[float, Target]]:
    """Targets whose text resembles `text`, best first (score >= MIN_SCORE), one entry per target."""
    tokens = normalize(text).split()
    if len("".join(tokens)) < 3:
        return []
    best: dict[Target, float] = {}
    sm = SequenceMatcher(None, autojunk=False)
    for cand in candidates:
        sm.set_seq2(cand.norm)
        s = _score(tokens, cand, sm)
        if s < MIN_SCORE:
            continue
        for t in cand.targets:
            if s > best.get(t, 0.0):
                best[t] = s
    return sorted(((s, t) for t, s in best.items()), key=lambda st: (-st[0], st[1].value))


def _confidence(score: float) -> str:
    return "high" if score >= HIGH_SCORE else "medium" if score >= MATCH_THRESHOLD else "low"


def _cap(conf: str, cap: str) -> str:
    return conf if _RANK[conf] >= _RANK[cap] else cap


def _field(name: str, kind: str, line: OcrLine, ranked: list[tuple[float, Target]], *,
           cap: str = "high", confirm: bool = False) -> dict[str, Any]:
    """A preview field from a line's ranked matches: ambiguous or weak matches need confirmation."""
    score, best = ranked[0]
    tied = [t for s, t in ranked if score - s <= TIE_MARGIN]
    ambiguous = len(tied) > 1
    weak = score < MATCH_THRESHOLD
    chosen = None if ambiguous else best
    conf = "low" if ambiguous else _cap(_confidence(score), cap)
    alternatives = [t.as_dict(s) for s, t in ranked[:MAX_ALTERNATIVES]] if (ambiguous or weak) else []
    return {
        "field": name, "value": chosen.value if chosen else None, "text": line["text"],
        "confidence": conf, "score": round(score, 3),
        "objective_id": chosen.objective_id if chosen else None,
        "reward_id": chosen.reward_id if chosen else None,
        "area_id": chosen.area_id if chosen else None,
        "kind": kind, "needs_confirmation": bool(confirm or ambiguous or weak),
        "alternatives": alternatives, "box": line.get("box"),
    }


def _key(f: dict[str, Any]) -> tuple:
    alts = tuple((a["objective_id"], a["reward_id"], a["area_id"]) for a in f["alternatives"])
    return f["kind"], f["objective_id"], f["reward_id"], f["area_id"], alts if not f["objective_id"] else ()


def _dedupe(fields: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The same target read on several lines is one field (the best read)."""
    best: dict[tuple, dict[str, Any]] = {}
    for f in fields:
        k = _key(f)
        if k not in best or f["score"] > best[k]["score"]:
            best[k] = f
    return [f for f in fields if best[_key(f)] is f]


# ---------------------------------------------------------------- screen parsers (pure)


def _objectives(catalog: dict[str, Any], categories: Iterable[str]) -> list[dict[str, Any]]:
    cats = set(categories)
    return [o for o in catalog.get("objectives") or [] if o.get("category") in cats]


def _has_words(norm: str, words: Iterable[str]) -> bool:
    padded = f" {norm} "
    return any(f" {w} " in padded for w in words)


def parse_campaign_map(lines: list[OcrLine], catalog: dict[str, Any]) -> list[dict[str, Any]]:
    """Area names on a world/act map. A name on the map does not prove a visit: always confirm."""
    cands = _candidates((n, Target(a["name"], area_id=a["id"]))
                        for a in catalog.get("areas") or [] for n in [a.get("name"), *(a.get("aliases") or [])])
    fields = [_field("area", "area_seen", line, ranked, cap="medium", confirm=True)
              for line in lines if (ranked := match(line["text"], cands))]
    return _dedupe(fields)


def parse_quest_journal(lines: list[OcrLine], catalog: dict[str, Any]) -> list[dict[str, Any]]:
    """Quest names in the journal: listed means started, so in_progress unless the line says completed."""
    cands = _candidates((n, Target(o["name"], objective_id=o["id"]))
                        for o in _objectives(catalog, QUEST_CATEGORIES)
                        for n in [o.get("name"), *(o.get("aliases") or [])])
    fields = []
    for line in lines:
        ranked = match(line["text"], cands)
        if not ranked:
            continue
        done = _has_words(normalize(line["text"]), COMPLETED_MARKERS) or any(
            s in line["text"] for s in COMPLETED_SYMBOLS)
        fields.append(_field("quest", "completed" if done else "in_progress", line, ranked, cap="medium",
                             confirm=True))
    return _dedupe(fields)


def _reward_pairs(catalog: dict[str, Any]) -> Iterable[tuple[str, Target]]:
    for o in catalog.get("objectives") or []:
        for r in o.get("rewards") or []:
            detail = r.get("detail")
            if not detail or not r.get("id"):
                continue
            target = Target(detail, objective_id=o["id"], reward_id=r["id"])
            yield detail, target
            for part in detail.split(":") if ":" in detail else []:
                if len(part.strip()) >= 8:
                    yield part, target


def parse_rewards(lines: list[OcrLine], catalog: dict[str, Any]) -> list[dict[str, Any]]:
    """Reward wording (e.g. "+30 to Spirit"). The same words can be an item modifier: always confirm."""
    cands = _candidates(_reward_pairs(catalog))
    fields = [_field("reward", "reward_claimed", line, ranked, cap="medium", confirm=True)
              for line in lines if (ranked := match(line["text"], cands))]
    return _dedupe(fields)


def _mission_candidates(catalog: dict[str, Any]) -> list[Candidate]:
    areas = {a["id"]: a for a in catalog.get("areas") or []}
    pairs: list[tuple[str | None, Target]] = []
    for o in _objectives(catalog, ("conquerors_mission",)):
        area_ids = [a for a in o.get("area_ids") or [] if a in areas]
        target = Target(o["name"], objective_id=o["id"], area_id=area_ids[0] if area_ids else None)
        pairs.append((o["name"], target))
        pairs.extend((areas[a].get("name"), target) for a in area_ids)
    return _candidates(pairs)


def _troop_candidates(catalog: dict[str, Any]) -> list[Candidate]:
    pairs: list[tuple[str | None, Target]] = []
    for o in catalog.get("objectives") or []:
        troops = [r for r in o.get("rewards") or [] if r.get("type") == "troop_unlock" and r.get("id")]
        for r in troops:
            target = Target(r.get("detail") or r["id"], objective_id=o["id"], reward_id=r["id"])
            pairs.append((r.get("detail"), target))
            pairs.extend((name, target) for name in (o.get("troop_unlocks") or []) if len(troops) == 1)
    return _candidates(pairs)


def _has_word_like(norm: str, words: Iterable[str]) -> bool:
    """A word, or an OCR misread of it ("UICTORY"): one wrong letter in a long word is tolerated."""
    words = tuple(words)
    return any(tok in words or (len(tok) >= 5 and get_close_matches(tok, words, n=1, cutoff=0.8))
               for tok in norm.split())


def _outcomes(lines: list[OcrLine]) -> list[tuple[str, OcrLine]]:
    out = []
    for line in lines:
        norm = normalize(line["text"])
        if _has_word_like(norm, VICTORY_WORDS):
            out.append(("victory", line))
        elif _has_word_like(norm, DEFEAT_WORDS):
            out.append(("defeat", line))
    return out


def parse_battle_result(lines: list[OcrLine], catalog: dict[str, Any]) -> list[dict[str, Any]]:
    """Victory/Defeat of a Conquerors mission, plus troop unlocks named on the result screen."""
    outcomes = _outcomes(lines)
    missions = _mission_candidates(catalog)
    ranked: list[tuple[float, Target]] = []
    mission_line: OcrLine | None = None
    for line in lines:
        r = match(line["text"], missions)
        if r and (not ranked or r[0][0] > ranked[0][0]):
            ranked, mission_line = r, line
    kinds = {k for k, _ in outcomes}
    kind = outcomes[0][0] if len(kinds) == 1 else ("attempt" if not kinds else _headline(outcomes))
    head = outcomes[0][1] if outcomes else mission_line
    fields: list[dict[str, Any]] = []
    if head is not None:
        if ranked:
            f = _field("battle", kind, mission_line or head, ranked, confirm=len(kinds) != 1)
        else:
            f = {"field": "battle", "value": None, "text": head["text"], "confidence": "low", "score": 0.0,
                 "objective_id": None, "reward_id": None, "area_id": None, "kind": kind,
                 "needs_confirmation": True, "alternatives": [], "box": head.get("box")}
        f["outcome_text"] = [ln["text"] for _, ln in outcomes]
        if len(kinds) != 1:
            f["confidence"] = "low"
        fields.append(f)
    troops = _troop_candidates(catalog)
    fields.extend(_field("troop", "troop_unlocked", line, r, cap="medium", confirm=True)
                  for line in lines if line is not head and line is not mission_line
                  and (r := match(line["text"], troops)))
    return _dedupe(fields)


def _headline(outcomes: list[tuple[str, OcrLine]]) -> str:
    """Both words on screen: the taller text is the heading."""
    def height(item: tuple[str, OcrLine]) -> float:
        box = item[1].get("box")
        return box[3] if box else 0.0
    return max(outcomes, key=height)[0]


PARSERS: dict[str, Callable[[list[OcrLine], dict[str, Any]], list[dict[str, Any]]]] = {
    "campaign_map": parse_campaign_map,
    "quest_journal": parse_quest_journal,
    "rewards": parse_rewards,
    "battle_result": parse_battle_result,
}


def detect_screen(lines: list[OcrLine]) -> tuple[str | None, bool]:
    """(screen, certain) from keywords; (None, False) when nothing points at a screen."""
    text = " ".join(f" {normalize(line['text'])} " for line in lines)
    scores = {}
    for screen, words in SCREEN_KEYWORDS.items():
        scores[screen] = sum(w for kw, w in words if f" {kw} " in text)
    if re.search(r" act \d{1,2} ", text):
        scores["campaign_map"] += 1
    ranked = sorted(scores.items(), key=lambda kv: -kv[1])
    if ranked[0][1] == 0:
        return None, False
    return ranked[0][0], ranked[0][1] > ranked[1][1]


def parse(lines: list[OcrLine], catalog: dict[str, Any], screen: str = "auto") -> tuple[str, list[dict], list[str]]:
    """(screen, fields, unsupported reasons) for OCR lines; pure, no I/O."""
    if screen not in SCREENS:
        raise ValueError(f"screen must be one of {', '.join(SCREENS)}")
    unsupported: list[str] = []
    certain = True
    if screen == "auto":
        detected, certain = detect_screen(lines)
        if detected is None:
            counts = {s: len(p(lines, catalog)) for s, p in PARSERS.items()}
            detected = max(counts, key=lambda s: counts[s])
            if counts[detected] == 0:
                return "auto", [], ["screen not recognized: pick the screen type or enter progress by hand"]
        if not certain:
            unsupported.append("screen type uncertain: check every field or pick the screen type")
        screen = detected
    fields = PARSERS[screen](lines, catalog)
    for i, f in enumerate(fields):
        f["index"] = i
        if not certain:
            f["needs_confirmation"] = True
    if lines and not fields:
        unsupported.append(f"no catalog names recognized on the {screen.replace('_', ' ')} screenshot")
    if screen == "battle_result" and fields and fields[0]["kind"] == "attempt":
        unsupported.append("no Victory/Defeat heading found: pick the outcome")
    return screen, fields, unsupported


# ---------------------------------------------------------------- service


def _images_dir() -> Path:
    return db.data_dir() / IMAGES_DIR


def _preview(preview_id: str, screen: str, engine: str | None, lines: int, fields: list[dict],
             unsupported: list[str], kept: str | None) -> dict[str, Any]:
    return {"preview_id": preview_id, "screen": screen, "engine": engine, "lines_found": lines, "fields": fields,
            "unsupported": unsupported, "kept_image": kept}


def _read_lines(data: bytes, ext: str) -> list[OcrLine]:
    fd, name = tempfile.mkstemp(prefix=cleanup.temp_prefix("screen"), suffix=f".{ext}")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        return [ln for ln in BACKEND(Path(name)) if str(ln.get("text") or "").strip()]
    finally:
        try:
            os.unlink(name)
        except OSError:  # still locked by PowerShell: cleanup.remove_stale_temp takes it after this process ends
            pass


def recognize(conn: Any, scope_id: int, image: bytes | str, screen: str = "auto", *,
              keep_image: bool = False) -> dict[str, Any]:
    """Read a screenshot into an editable preview; nothing is recorded until confirm()."""
    if screen not in SCREENS:
        raise ValueError(f"screen must be one of {', '.join(SCREENS)}")
    data, ext = load_image(image)
    preview_id = hashlib.sha256(data).hexdigest()
    catalog = campaign.evaluate(conn, scope_id).catalog
    kept = _keep(data, preview_id, ext) if keep_image else None
    status = _backend_status()
    if not status["available"]:
        return _preview(preview_id, screen, None, 0, [], [status["reason"] or "OCR not available"], kept)
    try:
        lines = _read_lines(data, ext)
    except OcrError as e:
        return _preview(preview_id, screen, status["engine"], 0, [], [str(e)], kept)
    detected, fields, unsupported = parse(lines, catalog, screen)
    if not lines:
        unsupported.append("no text found in the screenshot")
    return _preview(preview_id, detected, status["engine"], len(lines), fields, unsupported, kept)


def _keep(data: bytes, preview_id: str, ext: str) -> str:
    folder = _images_dir()
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{preview_id}.{ext}"
    path.write_bytes(data)
    return str(path)


def delete_image(preview_id: str) -> dict[str, Any]:
    """Remove a kept screenshot; {deleted: n}."""
    if not _SHA_RE.match(str(preview_id or "")):
        raise ValueError("preview_id must be the 64-character sha256 of the screenshot")
    folder = _images_dir()
    deleted = 0
    for ext in ("png", "jpg", "bmp"):
        path = folder / f"{preview_id}.{ext}"
        if path.is_file():
            path.unlink()
            deleted += 1
    return {"preview_id": preview_id, "deleted": deleted}


_IDS = ("objective_id", "reward_id", "area_id")


def _source_field(obs: dict[str, Any], fields: list[dict[str, Any]]) -> dict[str, Any] | None:
    idx = obs.get("index")
    if isinstance(idx, int) and not isinstance(idx, bool) and 0 <= idx < len(fields):
        return fields[idx]
    return None


def _observation(n: int, obs: dict[str, Any], preview: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(obs, dict):
        raise campaign.CampaignError(f"observation {n}: expected an object")
    src = _source_field(obs, preview.get("fields") or [])
    chosen = {k: (obs.get(k) or None) for k in _IDS}
    kind = obs.get("kind") or (src or {}).get("kind")
    if not any(chosen.values()):
        raise campaign.CampaignError(f"observation {n}: pick the objective, reward or area it is about")
    edited = src is None or bool(obs.get("edited")) or kind != src.get("kind") or any(
        chosen[k] != (src.get(k) or None) for k in _IDS)
    ocr_conf = (src or {}).get("confidence")
    confidence = "high" if edited else (ocr_conf if ocr_conf in CONFIDENCE else "low")
    detail = {"preview_id": preview["preview_id"], "screen": preview["screen"],
              "field": (src or {}).get("field") or obs.get("field"),
              "ocr_value": (src or {}).get("value"), "edited": edited}
    return {**chosen, "kind": kind, "confidence": confidence, "detail": detail,
            "observed_at": None, "tz_certain": False, "is_correction": False}


def confirm(conn: Any, scope_id: int, preview: dict[str, Any], observations: list[dict[str, Any]]) -> dict[str, Any]:
    """Record the fields the player kept (and edited) from a preview as one undoable screenshot action.

    Each observation is a preview field, possibly edited, with its `index` in preview["fields"] (no index:
    added by hand). Unedited fields keep the OCR confidence; edited ones are the player's word (high).
    """
    if not isinstance(preview, dict) or not _SHA_RE.match(str(preview.get("preview_id") or "")):
        raise campaign.CampaignError("preview_id missing: recognize the screenshot first")
    if preview.get("screen") not in SCREENS:
        raise campaign.CampaignError(f"unknown screen: {preview.get('screen')}")
    obs = [_observation(n, o, preview) for n, o in enumerate(observations or [])]
    label = str(preview["screen"]).replace("_", " ")
    return campaign.record(conn, scope_id, obs, source="screenshot", kind="screenshot",
                           summary=f"Screenshot ({label}): {len(obs)} observation(s)")
