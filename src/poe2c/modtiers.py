"""Where each modifier of an item sits among the tiers it can roll, from Path of Building's mod tables
(Data/ModItem.lua, Data/ModJewel.lua) and base types (Data/Bases/*.lua) of the local PoB install.

Tiers are counted from the best: tier 1 is the highest-level modifier of its group that the item's
base can roll, whatever the item level. The game's own "(Tier: n)" in Ctrl+Alt+C text is not used
for this. A line is matched by its text with the numbers taken out; when the item text names the
affix (Ctrl+Alt+C), only modifiers with that name are considered. A line that matches nothing is
left unrated, never guessed.
"""

from __future__ import annotations

import re
import sqlite3
import threading
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import gamedata, luadata

MOD_FILES = ("ModItem.lua", "ModJewel.lua")
_RANGE = re.compile(r"\((-?\d+(?:\.\d+)?)-(-?\d+(?:\.\d+)?)\)")
_NUMBER = re.compile(r"\d+(?:\.\d+)?")
TOLERANCE = 0.01


def template(line: str) -> tuple[str, list[tuple[float, float]]]:
    """'+(10-19) to maximum Life' or '+14 to maximum Life' -> ('+# to maximum life', ranges).
    A plain number is a range of one value. Signs stay part of the text."""
    ranges: list[tuple[float, float]] = []

    def take_range(m: re.Match) -> str:
        ranges.append((float(m.group(1)), float(m.group(2))))
        return "\0"

    text = _RANGE.sub(take_range, line)
    parts = []
    numbers = iter(ranges)
    out_ranges: list[tuple[float, float]] = []
    for piece in re.split(r"(\0|\d+(?:\.\d+)?)", text):
        if piece == "\0":
            out_ranges.append(next(numbers))
            parts.append("#")
        elif piece and _NUMBER.fullmatch(piece):
            out_ranges.append((float(piece), float(piece)))
            parts.append("#")
        else:
            parts.append(piece)
    return re.sub(r"\s+", " ", "".join(parts)).strip().lower(), out_ranges


@dataclass(frozen=True)
class Mod:
    id: str
    affix: str          # "prefix" | "suffix"
    name: str           # affix name, e.g. "Hale"
    group: str
    level: int
    lines: tuple[tuple[str, tuple[tuple[float, float], ...]], ...]
    weights: tuple[tuple[str, int], ...]

    def spawns_on(self, tags: frozenset[str]) -> bool:
        """PoB's rule: the first weight key the base has decides."""
        for key, val in self.weights:
            if key in tags:
                return val > 0
        return False


class ModTable:
    def __init__(self, mods: list[Mod], base_tags: dict[str, frozenset[str]], origin: str):
        self.mods = mods
        self.base_tags = base_tags
        self.origin = origin
        self.by_template: dict[str, list[tuple[Mod, int]]] = defaultdict(list)
        self.by_group: dict[str, list[Mod]] = defaultdict(list)
        for m in mods:
            self.by_group[m.group].append(m)
            for i, (tpl, _) in enumerate(m.lines):
                self.by_template[tpl].append((m, i))

    def ladder(self, group: str, tags: frozenset[str], shape: tuple[str, ...]) -> list[Mod]:
        """The group's modifiers this base can roll with the same lines, best first."""
        mods = [m for m in self.by_group[group] if tuple(t for t, _ in m.lines) == shape and m.spawns_on(tags)]
        return sorted(mods, key=lambda m: (-m.level, -sum(hi for _, r in m.lines for _, hi in r)))


def _mods_from(data: dict[str, Any]) -> list[Mod]:
    out = []
    for mod_id, e in data.items():
        if not isinstance(e, dict) or e.get("type") not in ("Prefix", "Suffix") or not e.get("group"):
            continue
        texts = [e[i] for i in range(1, 9) if isinstance(e.get(i), str)]
        if not texts:
            continue
        lines = tuple((tpl, tuple(r)) for tpl, r in (template(t) for t in texts))
        weights = tuple(zip(e.get("weightKey") or [], e.get("weightVal") or []))
        out.append(Mod(mod_id, e["type"].lower(), e.get("affix") or "", e["group"], int(e.get("level") or 0),
                       lines, weights))
    return out


def load(pob_dir: Path) -> ModTable:
    mods: list[Mod] = []
    for name in MOD_FILES:
        path = pob_dir / "Data" / name
        if path.is_file():
            mods += _mods_from(luadata.loads(path.read_text(encoding="utf-8")))
    if not mods:
        raise LookupError(f"no modifier tables in {pob_dir / 'Data'}")
    base_tags: dict[str, frozenset[str]] = {}
    for path in sorted((pob_dir / "Data" / "Bases").glob("*.lua")):
        for entry in gamedata.parse_item_bases(path.read_text(encoding="utf-8")).values():
            if isinstance(entry, dict) and entry.get("name") and isinstance(entry.get("tags"), dict):
                base_tags[entry["name"]] = frozenset(k for k, v in entry["tags"].items() if v)
    return ModTable(mods, base_tags, str(pob_dir))


_cache: dict[str, tuple[tuple, ModTable]] = {}
_lock = threading.Lock()


def _stamp(pob_dir: Path) -> tuple:
    files = [pob_dir / "Data" / n for n in MOD_FILES] + [pob_dir / "Data" / "Bases"]
    return tuple(p.stat().st_mtime_ns if p.exists() else 0 for p in files)


def table_for(pob_dir: Path) -> ModTable:
    """Parsed once per PoB folder (about half a second), again only when PoB's data files change."""
    key, stamp = str(pob_dir), _stamp(pob_dir)
    with _lock:
        hit = _cache.get(key)
        if hit and hit[0] == stamp:
            return hit[1]
    table = load(pob_dir)
    with _lock:
        _cache[key] = (stamp, table)
    return table


def table(conn: sqlite3.Connection) -> ModTable:
    from . import evaluator
    pob = evaluator.find_pob_dir(conn)
    if pob is None:
        raise LookupError("Path of Building (PoE2) folder not found: modifier tiers come from its data files")
    return table_for(pob)


# ---------------------------------------------------------------- rating an item


def _fits(values: list[float], ranges: tuple[tuple[float, float], ...]) -> bool:
    return len(values) == len(ranges) and all(lo - TOLERANCE <= v <= hi + TOLERANCE
                                              for v, (lo, hi) in zip(values, ranges))


def _roll(values: list[float], ranges: tuple[tuple[float, float], ...]) -> float | None:
    parts = [(v - lo) / (hi - lo) for v, (lo, hi) in zip(values, ranges) if hi > lo]
    return round(max(0.0, min(1.0, sum(parts) / len(parts))), 2) if parts else None


def _values(line: str) -> tuple[str, list[float]]:
    tpl, ranges = template(line)
    return tpl, [lo for lo, _ in ranges]


@dataclass
class _Line:
    index: int          # position in item["mods"]
    text: str
    tpl: str
    values: list[float]
    affix_name: str | None
    affix_kind: str | None   # from Ctrl+Alt+C headers
    tags: list[str]


def _rating(ladder: list[Mod], picked: Mod, values_by_line: list[list[float]], item_level: int | None) -> dict[str, Any]:
    rank = ladder.index(picked) + 1
    best_at = next((i + 1 for i, m in enumerate(ladder) if item_level is None or m.level <= item_level), None)
    rolls = [r for vals, (_, rng) in zip(values_by_line, picked.lines) if (r := _roll(vals, rng)) is not None]
    return {"affix": picked.affix, "group": picked.group, "tier": rank, "tiers": len(ladder),
            "best_tier_at_ilvl": best_at, "mod_level": picked.level, "affix_name": picked.name,
            "roll": round(sum(rolls) / len(rolls), 2) if rolls else None}


def _pick(ladder: list[Mod], values_by_line: list[list[float]]) -> tuple[Mod | None, bool]:
    """The tier whose ranges hold the values; else the nearest one (approximate)."""
    for m in ladder:
        if all(_fits(v, rng) for v, (_, rng) in zip(values_by_line, m.lines)):
            return m, True
    if not ladder:
        return None, False

    def distance(m: Mod) -> float:
        total = 0.0
        for vals, (_, rng) in zip(values_by_line, m.lines):
            for v, (lo, hi) in zip(vals, rng):
                total += 0 if lo <= v <= hi else min(abs(v - lo), abs(v - hi)) / max(abs(hi), 1)
        return total
    return min(ladder, key=distance), False


def rate(tbl: ModTable, item: dict[str, Any]) -> dict[str, Any]:
    """Tier of every explicit modifier line of a parsed item (itemtext.parse), and free affix slots."""
    out: dict[str, Any] = {"lines": [], "unrated": [], "source": f"Path of Building data ({tbl.origin})"}
    base = item.get("base")
    tags = tbl.base_tags.get(base or "")
    if tags is None:
        out["reason"] = f"base type {base!r} is not in Path of Building's data" if base else "base type unknown"
        return out
    lines = [_Line(i, m["text"], *_values(m["text"]), m.get("affix_name"),
                   m.get("affix") if m.get("affix") in ("prefix", "suffix") else None, m.get("tags") or [])
             for i, m in enumerate(item.get("mods") or []) if m.get("kind") == "explicit"]
    used: set[int] = set()

    # Multi-line (hybrid) modifiers first: every one of their lines must be on the item, in range.
    present = defaultdict(list)
    for ln in lines:
        present[ln.tpl].append(ln)
    hybrids = {}
    for ln in lines:
        for mod, _ in tbl.by_template.get(ln.tpl, []):
            if len(mod.lines) > 1 and mod.spawns_on(tags) and all(t in present for t, _ in mod.lines):
                hybrids.setdefault((mod.group, tuple(t for t, _ in mod.lines)), mod)
    for (group, shape), _ in sorted(hybrids.items(), key=lambda kv: -len(kv[0][1])):
        members = []
        for tpl in shape:
            free = [ln for ln in present[tpl] if ln.index not in used]
            if not free:
                break
            members.append(free[0])
        if len(members) != len(shape):
            continue
        names = {ln.affix_name for ln in members if ln.affix_name}
        ladder = tbl.ladder(group, tags, shape)
        picked, exact = _pick(ladder, [ln.values for ln in members])
        if picked is None or not exact or (names and picked.name not in names):
            continue
        # Plain Ctrl+C text does not show which lines belong together, and a hybrid's lines often fit
        # single modifiers too. Take the hybrid only with evidence: the affix names say so, a line
        # fits no single modifier, or as singles the item would have more affixes than it can.
        too_many = len(lines) > 2 * MAX_AFFIXES.get(item.get("rarity") or "", 3)
        if not (names or too_many or any(not _fits_single(tbl, tags, ln) for ln in members)):
            continue
        rating = _rating(ladder, picked, [ln.values for ln in members], item.get("item_level"))
        for ln in members:
            used.add(ln.index)
        out["lines"].append({"index": [ln.index for ln in members], "text": " / ".join(ln.text for ln in members),
                             "hybrid": True, **_flags(members), **rating})

    for ln in lines:
        if ln.index in used:
            continue
        cands = [m for m, _ in tbl.by_template.get(ln.tpl, []) if len(m.lines) == 1 and m.spawns_on(tags)]
        if ln.affix_name:
            cands = [m for m in cands if m.name == ln.affix_name] or cands
        if ln.affix_kind:
            cands = [m for m in cands if m.affix == ln.affix_kind] or cands
        groups = list(dict.fromkeys(m.group for m in cands))
        best = None
        for group in groups:
            ladder = tbl.ladder(group, tags, (ln.tpl,))
            picked, exact = _pick(ladder, [ln.values])
            if picked is not None and (best is None or (exact and not best[2])):
                best = (ladder, picked, exact)
            if best and best[2]:
                break
        if best is None:
            out["unrated"].append({"index": ln.index, "text": ln.text, **_flags([ln])})
            continue
        ladder, picked, exact = best
        entry = {"index": [ln.index], "text": ln.text, **_flags([ln]),
                 **_rating(ladder, picked, [ln.values], item.get("item_level"))}
        if not exact:
            entry["approximate"] = True
        if ln.affix_kind and ln.affix_kind != entry["affix"]:
            entry["affix"] = ln.affix_kind
        out["lines"].append(entry)

    out["lines"].sort(key=lambda e: e["index"][0])
    out["open"] = _open_affixes(item, out)
    return out


def _fits_single(tbl: ModTable, tags: frozenset[str], ln: _Line) -> bool:
    return any(len(m.lines) == 1 and m.spawns_on(tags) and _fits(ln.values, m.lines[0][1])
               for m, _ in tbl.by_template.get(ln.tpl, []))


def _flags(lines: list[_Line]) -> dict[str, Any]:
    tags = sorted({t for ln in lines for t in ln.tags if t in ("fractured", "desecrated", "crafted")})
    return {"marks": tags} if tags else {}


MAX_AFFIXES = {"MAGIC": 1, "RARE": 3}


def _open_affixes(item: dict[str, Any], rated: dict[str, Any]) -> dict[str, int] | None:
    limit = MAX_AFFIXES.get(item.get("rarity") or "")
    if limit is None or rated["unrated"]:
        return None  # an unknown line could be either kind
    taken = {"prefix": 0, "suffix": 0}
    for e in rated["lines"]:
        taken[e["affix"]] += 1
    return {k: max(0, limit - v) for k, v in taken.items()}
