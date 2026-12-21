"""Report and apply the bundled Lua fixes for the installed PoB version.

The patch changes PoB's own Lua files, which live outside git: each PC needs it applied, and a PoB
update replaces the files and drops it without a message. `status` only reads those files and looks
for text that each fix adds. `apply_patch` is the one place that writes them: it is started by the
player (the Settings button or `poe2c pob-patch --apply`), never by itself.

The patch is applied here rather than with `git apply`: PoB ships its Lua files with CRLF line ends
while the patch has LF, which `git apply` rejects outside a repo that converts them, and the app
must not need git.
"""

from __future__ import annotations

import os
import re
import sys
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

from . import evaluator

SUPPORTED_VERSIONS = ("0.26.0", "0.27.0")

# (fix id, what it does, file in the PoB folder, text the patch adds to that file)
COMMON_FIXES: tuple[tuple[str, str, str, str], ...] = (
    ("skill_weapon_set", "A skill keeps its weapon set when its supports change",
     "Classes/ImportTab.lua", "local function uniqueSocketGroupsByActiveGem(groups)"),
    ("stats_weapon_set", "Saves record the weapon set PoB calculates stats for",
     "Modules/Build.lua", "statsWeaponSet = self.calcsTab.mainEnv"),
    ("resistance_penalty", "Import keeps the resistance penalty the player chose",
     "Classes/ImportTab.lua", "configTab.input.resistancePenaltyEstimate = tostring(configTab.input.resistancePenalty)"),
)

QUEST_MARKERS = {
    "0.26.0": "local hasQuestStats = next(statTotals) ~= nil",
    "0.27.0": "preserveQuestRewardNodes(self.build.spec, tree, hashes, variantOverrides)",
}

APPLY_HOW = "Settings → Bản vá PoB → Vá PoB in the window, or `poe2c pob-patch --apply`"


class PatchError(ValueError):
    """The patch failed validation or could not be written."""


def _fixes(version: str | None) -> tuple[tuple[str, str, str, str], ...]:
    marker = QUEST_MARKERS.get(version or "", QUEST_MARKERS[SUPPORTED_VERSIONS[0]])
    quest = ("quest_rewards", "Import keeps quest rewards when the API sends none", "Classes/ImportTab.lua", marker)
    return (quest, *COMMON_FIXES)


def _patch_name(version: str) -> str:
    return f"pob-{version}-import-and-spirit.patch"


def find_patch_file(version: str) -> Path | None:
    """The patch in a source checkout, bundled in the packaged app, or next to a dist folder built in the repo."""
    roots = [Path(__file__).resolve().parents[2] / "tools" / "patches",  # source checkout
             Path(__file__).resolve().parent / "patches",  # packaged app (packaging/poe2c.spec)
             Path(sys.executable).resolve().parent.parent / "tools" / "patches"]
    for root in roots:
        path = root / _patch_name(version)
        if path.is_file():
            return path
    return None


# ---------------------------------------------------------------- reading the patch


@dataclass
class _Hunk:
    old_start: int
    old: list[str] = field(default_factory=list)
    new: list[str] = field(default_factory=list)


_HUNK_HEADER = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def _pob_path(diff_path: str) -> str:
    """"b/POB/Classes/ImportTab.lua" -> "Classes/ImportTab.lua" (the patch is made from the repo root)."""
    parts = diff_path.strip().split("/")
    unsafe = any(p in ("", ".", "..") or ":" in p or "\\" in p for p in parts[1:])
    if len(parts) < 3 or parts[0] not in ("a", "b") or unsafe:
        raise PatchError(f"unexpected path in the patch: {diff_path}")
    return "/".join(parts[2:])


def parse_patch(text: str) -> list[tuple[str, list[_Hunk]]]:
    """The files of a unified diff (git format) and their hunks, in order."""
    files: list[tuple[str, list[_Hunk]]] = []
    lines = [line.rstrip("\r") for line in text.split("\n")]
    i = 0
    while i < len(lines):
        line = lines[i]
        i += 1
        if line.startswith("+++ "):
            files.append((_pob_path(line[4:]), []))
            continue
        m = _HUNK_HEADER.match(line)
        if not m:
            continue
        if not files:
            raise PatchError("hunk before any file in the patch")
        old_left = int(m.group(2)) if m.group(2) is not None else 1
        new_left = int(m.group(4)) if m.group(4) is not None else 1
        hunk = _Hunk(int(m.group(1)))
        while old_left or new_left:
            if i >= len(lines):
                raise PatchError(f"the patch ends inside a hunk of {files[-1][0]}")
            body = lines[i]
            i += 1
            tag, rest = (body[:1], body[1:]) if body else (" ", "")  # some tools drop a blank context line's space
            if tag == " ":
                hunk.old.append(rest)
                hunk.new.append(rest)
                old_left -= 1
                new_left -= 1
            elif tag == "-":
                hunk.old.append(rest)
                old_left -= 1
            elif tag == "+":
                hunk.new.append(rest)
                new_left -= 1
            elif tag == "\\":  # "\ No newline at end of file"
                continue
            else:
                raise PatchError(f"unexpected line in a hunk of {files[-1][0]}: {body[:40]!r}")
            if old_left < 0 or new_left < 0:
                raise PatchError(f"a hunk of {files[-1][0]} is longer than its header says")
        files[-1][1].append(hunk)
    if not files or not any(h for _, h in files):
        raise PatchError("the patch has no changes")
    return files


# ---------------------------------------------------------------- applying


def _find(lines: list[str], block: list[str], start: int, hint: int) -> int | None:
    """Where `block` sits in `lines` at or after `start`, nearest to line `hint` (as `patch` does)."""
    if not block:
        return max(start, min(hint, len(lines)))
    first, n = block[0], len(block)
    end = len(lines) - n + 1
    if start <= hint < end and lines[hint:hint + n] == block:
        return hint
    found = (i for i in range(start, end) if lines[i] == first and lines[i:i + n] == block)
    return min(found, key=lambda i: abs(i - hint), default=None)


def _split(data: bytes) -> tuple[list[str], str]:
    text = data.decode("utf-8", "surrogateescape")
    newline = "\r\n" if "\r\n" in text else "\n"
    return text.split(newline), newline


def _patch_file(rel: str, lines: list[str], hunks: list[_Hunk], reverse: bool) -> tuple[list[str], int, int]:
    """The file's lines after the hunks, how many hunks changed it and how many were already in place."""
    out = list(lines)
    floor = delta = changed = present = 0
    for n, hunk in enumerate(hunks, 1):
        old, new = (hunk.new, hunk.old) if reverse else (hunk.old, hunk.new)
        hint = hunk.old_start - 1 + delta
        done = _find(out, new, floor, hint) if new != old else None
        at = _find(out, old, floor, hint)
        if done is not None and at is not None:
            # Both texts occur: trust the one nearer the hunk's line, and at the same distance the longer
            # one (a hunk that only adds or only removes lines at its end matches both ways there).
            if (abs(done - hint), -len(new)) <= (abs(at - hint), -len(old)):
                at = None
            else:
                done = None
        if done is not None:
            present += 1
            floor = done + len(new)
            continue
        if at is None:
            raise PatchError(f"{rel}: change {n} of {len(hunks)} (near line {hunk.old_start}) does not match "
                             "this PoB's file, so nothing was changed. PoB may be a different version than the patch.")
        out[at:at + len(old)] = new
        floor = at + len(new)
        delta += len(new) - len(old)
        changed += 1
    return out, changed, present


def apply_patch(pob_dir: Path | None, patch_file: Path | None = None, reverse: bool = False) -> dict[str, Any]:
    """Apply the patch to the PoB folder (or take it out with reverse=True).

    Every hunk is matched before any file is written, so a patch that does not fit this PoB changes
    nothing. Hunks already in place are skipped, which also finishes a partial patch. Files keep their
    line ends (CRLF in PoB) and are replaced through a temporary file in the same folder.
    """
    if pob_dir is None:
        raise LookupError("Path of Building (PoE2) folder not found: choose the PoB program in Settings")
    version = evaluator.pob_version(pob_dir).get("number") or None
    if patch_file is None:
        if version not in SUPPORTED_VERSIONS:
            raise PatchError(f"PoB {version or '(unknown version)'} has no matching patch. "
                             f"Supported versions: {', '.join(SUPPORTED_VERSIONS)}. No files were changed.")
        patch_file = find_patch_file(version)
        if patch_file is None:
            raise LookupError(f"the patch {_patch_name(version)} was not found next to this app")
    files = parse_patch(patch_file.read_text(encoding="utf-8"))

    results: list[dict[str, Any]] = []
    writes: dict[Path, tuple[bytes, bytes]] = {}
    for rel, hunks in files:
        path = pob_dir / rel
        try:
            data = path.read_bytes()
        except OSError as e:
            raise PatchError(f"cannot read {rel}: {e}") from e
        lines, newline = _split(data)
        new_lines, changed, present = _patch_file(rel, lines, hunks, reverse)
        results.append({"file": rel, "changed": changed, "already": present})
        if changed:
            writes[path] = (data, newline.join(new_lines).encode("utf-8", "surrogateescape"))

    if not reverse:  # the markers status() looks for must all be there before anything is written
        for fix_id, _label, rel, marker in _fixes(version):
            path = pob_dir / rel
            data = writes[path][1] if path in writes else path.read_bytes()
            text = data.decode("utf-8", "surrogateescape")
            if marker not in text:
                raise PatchError(f"after patching, {rel} would still lack the {fix_id} fix; nothing was changed")

    _write_changes(pob_dir, writes)

    from . import pobapp
    return {"changed": bool(writes), "files": results, "pob_running": pobapp.is_running(),
            "status": status(pob_dir, patch_file)}


def _write_changes(pob_dir: Path, writes: dict[Path, tuple[bytes, bytes]]) -> None:
    temps: list[tuple[Path, Path]] = []
    replaced: list[str] = []
    try:
        for path, (_, updated) in writes.items():
            with NamedTemporaryFile(dir=path.parent, prefix=path.name + "-", suffix=".poe2c-tmp", delete=False) as tmp:
                temps.append((Path(tmp.name), path))
                tmp.write(updated)
        for tmp, path in temps:
            original, updated = writes[path]
            current = path.read_bytes()
            if current == updated:
                continue
            if current != original:
                raise OSError(f"{path.name} changed while the patch was being applied")
            os.replace(tmp, path)
            replaced.append(path.name)
    except OSError as e:
        detail = f"Updated {', '.join(replaced)}. Retry to finish." if replaced else "No files were changed."
        raise PatchError(f"Could not update PoB in {pob_dir}: {e}. {detail}") from e
    finally:
        for tmp, _ in temps:
            with suppress(OSError):
                tmp.unlink(missing_ok=True)


# ---------------------------------------------------------------- status


def _fix_states(pob_dir: Path, version: str | None) -> tuple[list[dict[str, Any]], list[str]]:
    texts: dict[str, str | None] = {}
    errors: list[str] = []
    fixes = []
    for fix_id, label, rel, marker in _fixes(version):
        if rel not in texts:
            try:
                texts[rel] = (pob_dir / rel).read_text(encoding="utf-8", errors="replace")
            except OSError as e:
                texts[rel] = None
                errors.append(f"cannot read {rel}: {e}")
        text = texts[rel]
        fixes.append({"id": fix_id, "label": label, "file": rel,
                      "applied": None if text is None else marker in text})
    return fixes, errors


def status(pob_dir: Path | None, patch_file: Path | None = None) -> dict[str, Any]:
    """Report installed fixes and whether a matching bundled patch is available."""
    out: dict[str, Any] = {"supported_versions": SUPPORTED_VERSIONS}
    if pob_dir is None:
        return {**out, "state": "no_pob"}
    version = evaluator.pob_version(pob_dir).get("number") or None
    supported = version in SUPPORTED_VERSIONS
    name = _patch_name(version) if supported else None
    if patch_file is not None:
        name = patch_file.name
    fixes, errors = _fix_states(pob_dir, version)
    applied = [f for f in fixes if f["applied"]]
    state = "applied" if len(applied) == len(fixes) else "partial" if applied else "missing"
    out.update({"state": state, "pob_dir": str(pob_dir), "pob_version": version, "patch": name,
                "version_matches": supported and name == _patch_name(version), "fixes": fixes, "errors": errors})
    if state != "applied":
        found = patch_file or (find_patch_file(version) if supported else None)
        out["can_apply"] = found is not None
        if found:
            out["apply"] = APPLY_HOW
        elif supported:
            out["apply"] = f"the patch file {name} is missing from this app"
        else:
            out["apply"] = f"supported PoB versions: {', '.join(SUPPORTED_VERSIONS)}"
    return out
