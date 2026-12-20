"""Read build guides exported as `.build` files (Mobalytics "Download build").

A download is a zip with one `.build` JSON file per leveling stage. Each file has:
author, link, name, ascendancy, skills[], passives[], inventory_slots[].
"""

from __future__ import annotations

import hashlib
import json
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .gamedata import gem_key

_LEVEL_RANGE = re.compile(r"^\s*(?:lvl|level)?\s*(\d+)\s*(?:-\s*(\d+)|(\+))", re.I)
MAX_LEVEL = 100

# Order of phases (stages named without a level range, such as Early / Midgame / Uber Endgame), by the
# first word that matches. A phase matching none sits between mid and late: "Hybrid swap" of an
# Early / Midgame / Hybrid swap / Uber Endgame guide. Ties keep name order.
_PHASE_ORDER = [
    (re.compile(r"\b(uber|pinnacle|mirror|max(ed)?|bis|best)\b", re.I), 4),
    (re.compile(r"\b(early|start(er|ing)?|beginner|budget|cheap|leveling|campaign|ssf)\b", re.I), 0),
    (re.compile(r"\bmid", re.I), 1),
    (re.compile(r"\b(late|end ?game|final|full)\b", re.I), 3),
]
_PHASE_UNKNOWN = 2


@dataclass
class Stage:
    """One stage of a guide. A stage named with a level range ("lvl 22-30") is chosen by level; one
    named without ("Early", "Uber Endgame") is a phase: the player says which phase they are at.
    A phase is stored with levels 1-100 (the columns are required) and `phase` set."""

    name: str
    level_min: int
    level_max: int
    skills: list[dict[str, Any]]
    passives: list[dict[str, Any]]
    gear: list[dict[str, Any]]
    warnings: list[str] = field(default_factory=list)

    @property
    def phase(self) -> str | None:
        return stage_phase(self.name)

    def to_json(self) -> dict[str, Any]:
        return {"skills": self.skills, "passives": self.passives, "gear": self.gear, "warnings": self.warnings}


def stage_phase(name: str) -> str | None:
    """The phase label of a stage named without a level range ("Early - [1.0] Guide" -> "Early"), else None."""
    if _level_range(name) is not None:
        return None
    label = name.partition(" - ")[0].strip()
    return label or name.strip() or "?"


def phase_rank(label: str) -> int:
    for pattern, rank in _PHASE_ORDER:
        if pattern.search(label):
            return rank
    return _PHASE_UNKNOWN


def stage_order(name: str, level_min: int, level_max: int) -> tuple:
    """Sort key of a stage: stages with a level range first, by level; then phases from early to late."""
    phase = stage_phase(name)
    if phase is None:
        return (0, level_min, level_max, "", name)
    return (1, phase_rank(phase), 0, phase.lower(), name)


def stage_sort_key(stage: Stage) -> tuple:
    return stage_order(stage.name, stage.level_min, stage.level_max)


@dataclass
class Guide:
    title: str
    author: str | None
    link: str | None
    ascendancy: str | None
    source_name: str
    content_hash: str
    stages: list[Stage]
    # True when the title comes from stage names, where Mobalytics cuts it short (no zip or folder name to use).
    title_cut: bool = False


_MARKUP = re.compile(r"<[^<>]*>\{([^{}]*)\}")


def clean_text(text: str) -> str:
    """Drop game text markup: `<rgb(242, 191, 67)>{Pounce}` -> `Pounce`."""
    return _MARKUP.sub(r"\1", text or "")


def _interval(obj: dict[str, Any]) -> tuple[int | None, int | None]:
    iv = obj.get("level_interval")
    if isinstance(iv, list) and len(iv) == 2:
        return int(iv[0]), int(iv[1])
    return None, None


def _level_range(name: str) -> tuple[int, int] | None:
    m = _LEVEL_RANGE.match(name)
    if not m:
        return None
    lo = int(m.group(1))
    hi = MAX_LEVEL if m.group(3) else int(m.group(2))
    return (lo, hi) if lo <= hi else (hi, lo)


def parse_stage(data: dict[str, Any]) -> Stage:
    name = str(data.get("name") or "").strip()
    warnings: list[str] = []

    skills = []
    for s in data.get("skills") or []:
        lo, hi = _interval(s)
        skills.append({
            "id": gem_key(s["id"]),
            "from": lo,
            "to": hi,
            "supports": [gem_key(x["id"]) for x in s.get("support_skills") or []],
        })

    passives, seen = [], set()
    for p in data.get("passives") or []:
        pid = p["id"]
        if pid in seen:
            warnings.append(f"duplicate passive {pid} ignored")
            continue
        seen.add(pid)
        entry: dict[str, Any] = {"id": pid}
        if p.get("weapon_set"):
            entry["weapon_set"] = int(p["weapon_set"])
        passives.append(entry)

    gear = []
    for g in data.get("inventory_slots") or []:
        lo, hi = _interval(g)
        gear.append({
            "slot": g.get("inventory_id"),
            "x": g.get("slot_x", 0),
            "y": g.get("slot_y", 0),
            "from": lo,
            "to": hi,
            "text": (g.get("additional_text") or "").strip(),
        })

    rng = _level_range(name) or (1, MAX_LEVEL)  # no level range: a phase, see Stage
    return Stage(name=name, level_min=rng[0], level_max=rng[1], skills=skills, passives=passives, gear=gear, warnings=warnings)


def _title_from_stage_name(name: str, fallback: str) -> str:
    _, sep, rest = name.partition(" - ")
    return rest.strip() if sep and rest.strip() else fallback


def _whole_title(guide: Guide, name: str) -> Guide:
    """Use a zip or folder name as the whole title when it is the guide's title.

    Mobalytics names its zip after the guide, and extracting it usually keeps that name, but the user
    may have renamed it or extracted the files elsewhere (Downloads). The name counts only when it
    starts with the title the stage names carry; a browser's " (1)" copy suffix is dropped first.
    """
    name = re.sub(r"\s*\(\d+\)$", "", name).strip()
    if guide.title_cut and name.startswith(guide.title):
        guide.title, guide.title_cut = name, False
    return guide


def read(path: Path) -> Guide:
    """Read a downloaded zip, a single `.build` file, or a folder of `.build` files."""
    path = Path(path)
    if path.is_dir():
        files = [(p.name, p.read_bytes()) for p in sorted(path.glob("*.build"))]
        name = path.name
    elif zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as zf:
            files = [(Path(n).name, zf.read(n)) for n in sorted(zf.namelist()) if n.lower().endswith(".build")]
        name = path.stem
    else:
        files = [(path.name, path.read_bytes())]
        name = ""
    if not files:
        raise ValueError(f"no .build files found in {path}")
    return _whole_title(_guide(files, "", path.name, path.stem), name)


def read_files(paths: list[Path]) -> Guide:
    """Read `.build` files picked together (stages of one guide taken out of its zip) as one guide."""
    paths = sorted((Path(p) for p in paths), key=lambda p: p.name)
    if not paths:
        raise ValueError("no .build files given")
    files = [(p.name, p.read_bytes()) for p in paths]
    folder = paths[0].parent.name
    # Extracted to a folder named after the zip: that name is the whole title.
    return _whole_title(_guide(files, "", folder, paths[0].stem), folder)


def _guide(files: list[tuple[str, bytes]], title: str, source_name: str, fallback_title: str) -> Guide:
    digest = hashlib.sha256()
    raw: list[dict[str, Any]] = []
    for fname, blob in files:
        digest.update(fname.encode("utf-8") + b"\0" + blob + b"\0")
        raw.append(json.loads(blob.decode("utf-8-sig")))

    stages = sorted((parse_stage(d) for d in raw), key=stage_sort_key)
    first = raw[0]
    title_cut = not title
    if title_cut:
        # Each stage name carries the guide title cut at a different length: keep the longest.
        title = max((_title_from_stage_name(str(d.get("name") or ""), fallback_title) for d in raw), key=len)
    return Guide(
        title=title,
        author=first.get("author"),
        link=first.get("link"),
        ascendancy=first.get("ascendancy"),
        source_name=source_name,
        content_hash=digest.hexdigest(),
        stages=stages,
        title_cut=title_cut,
    )
