"""Whether the PoB install carries this repo's patch (tools/patches/pob-0.26.0-import-and-spirit.patch).

The patch changes PoB's own Lua files, which live outside git: each PC needs it applied by hand, and a
PoB update replaces the files and drops it without a message. This module only reads those files and
looks for text that each fix adds; it never changes PoB.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

from . import evaluator

PATCH_NAME = "pob-0.26.0-import-and-spirit.patch"
PATCH_POB_VERSION = "0.26.0"

# (fix id, what it does, file in the PoB folder, text the patch adds to that file)
FIXES: tuple[tuple[str, str, str, str], ...] = (
    ("quest_rewards", "Import keeps quest rewards when the API sends none",
     "Classes/ImportTab.lua", "local hasQuestStats = next(statTotals) ~= nil"),
    ("skill_weapon_set", "A skill keeps its weapon set when its supports change",
     "Classes/ImportTab.lua", "local function uniqueSocketGroupsByActiveGem(groups)"),
    ("stats_weapon_set", "Saves record the weapon set PoB calculates stats for",
     "Modules/Build.lua", "statsWeaponSet = self.calcsTab.mainEnv.weaponSet"),
)


def find_patch_file() -> Path | None:
    """The patch in a source checkout, or next to a packaged app built into the repo's dist\\."""
    roots = [Path(__file__).resolve().parents[2], Path(sys.executable).resolve().parent.parent]
    for root in roots:
        path = root / "tools" / "patches" / PATCH_NAME
        if path.is_file():
            return path
    return None


def apply_command(pob_dir: Path, patch_file: Path | None) -> dict[str, str]:
    """The git command that applies the patch, and the folder to run it in."""
    repo = pob_dir.parent
    if pob_dir.name == "POB" and (repo / "tools" / "patches" / PATCH_NAME).is_file():
        # Portable PoB inside the repo: the patch's paths (POB/...) are relative to the repo root.
        return {"cwd": str(repo), "command": f"git apply tools/patches/{PATCH_NAME}"}
    patch = str(patch_file) if patch_file else rf"<repo>\tools\patches\{PATCH_NAME}"
    return {"cwd": str(pob_dir), "command": f'git apply -p2 "{patch}"'}


def _fix_states(pob_dir: Path) -> tuple[list[dict[str, Any]], list[str]]:
    texts: dict[str, str | None] = {}
    errors: list[str] = []
    fixes = []
    for fix_id, label, rel, marker in FIXES:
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
    """state: applied | partial | missing | no_pob. A PoB version other than the patch's is reported
    apart: the files may still carry the fixes, but a missing patch may no longer apply."""
    out: dict[str, Any] = {"patch": PATCH_NAME, "patch_pob_version": PATCH_POB_VERSION}
    if pob_dir is None:
        return {**out, "state": "no_pob"}
    version = evaluator.pob_version(pob_dir).get("number") or None
    fixes, errors = _fix_states(pob_dir)
    applied = [f for f in fixes if f["applied"]]
    state = "applied" if len(applied) == len(fixes) else "partial" if applied else "missing"
    out.update({"state": state, "pob_dir": str(pob_dir), "pob_version": version,
                "version_matches": version == PATCH_POB_VERSION, "fixes": fixes, "errors": errors})
    if state != "applied":
        out["apply"] = apply_command(pob_dir, patch_file or find_patch_file())
    return out
