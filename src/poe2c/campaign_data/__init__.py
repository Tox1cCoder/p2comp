"""Versioned catalog of the Path of Exile 2 campaign: loader, validator, coverage and id mapping.

The data lives in JSON files next to this module (``index.json`` lists one ``catalog-<patch>.json`` per
game patch). Files are read with importlib.resources so they also load from a PyInstaller bundle.
Unknown facts stay null in the data; ``coverage`` reports how complete each act and category is and
never turns incomplete data into a percentage. See docs/campaign-progress.md (Catalog API).
"""

from __future__ import annotations

import copy
import json
import re
from functools import lru_cache
from importlib import resources

from poe2c.campaign_contracts import CATEGORIES, CONFIDENCE, EVIDENCE_KINDS, REWARD_TYPES

COVERAGE_STATUSES = ("complete", "partial", "unknown")
# Categories that hold the content needed to finish an act. An act counts as complete only when the
# catalog marks all of them complete for that act.
MANDATORY_CATEGORIES = ("story_quest", "boss")

_CATALOG_KEYS = ("catalog_version", "patch", "sources", "acts", "areas", "objectives", "choice_groups",
                 "id_map", "coverage")
_OBJECTIVE_KEYS = ("id", "name", "category", "act", "mandatory", "patch_min", "patch_max", "area_ids",
                   "prerequisites", "rewards", "evidence", "sources", "verified", "confidence")
_REWARD_KEYS = ("id", "type", "permanent")
_AREA_KEYS = ("id", "name", "act")
_SOURCE_KEYS = ("id", "title", "url")


class CatalogError(ValueError):
    """The catalog is unknown, unreadable or fails validation."""


# ---------------------------------------------------------------- loading


def _read_json(name: str) -> dict:
    try:
        text = resources.files(__name__).joinpath(name).read_text(encoding="utf-8")
        return json.loads(text)
    except (OSError, ValueError) as exc:
        raise CatalogError(f"cannot read campaign catalog file {name}: {exc}") from exc


@lru_cache(maxsize=1)
def _index() -> dict:
    index = _read_json("index.json")
    if not index.get("catalogs") or index.get("current") not in {c["patch"] for c in index["catalogs"]}:
        raise CatalogError("campaign_data/index.json must list catalogs and name a current patch among them")
    return index


@lru_cache(maxsize=None)
def _load_validated(patch: str) -> dict:
    entry = next((c for c in _index()["catalogs"] if c["patch"] == patch), None)
    if entry is None:
        known = ", ".join(c["patch"] for c in _index()["catalogs"])
        raise CatalogError(f"no campaign catalog for patch {patch!r}; known patches: {known}")
    cat = _read_json(entry["file"])
    if cat.get("patch") != patch:
        raise CatalogError(f"{entry['file']} describes patch {cat.get('patch')!r}, index says {patch!r}")
    errors = validate(cat)
    if errors:
        shown = "; ".join(errors[:10])
        raise CatalogError(f"campaign catalog {patch} is invalid ({len(errors)} errors): {shown}")
    return cat


def load(patch: str | None = None) -> dict:
    """Return a validated copy of the catalog for ``patch`` (the current patch when None)."""
    return copy.deepcopy(_load_validated(patch or _index()["current"]))


def patches() -> list[dict]:
    """List the shipped catalogs: ``[{patch, catalog_version, label, current}]``."""
    current = _index()["current"]
    out = []
    for entry in _index()["catalogs"]:
        cat = _load_validated(entry["patch"])
        out.append({"patch": entry["patch"], "catalog_version": cat["catalog_version"],
                    "label": cat.get("patch_label") or entry["patch"], "current": entry["patch"] == current})
    return out


# ---------------------------------------------------------------- validation


def patch_key(patch: str) -> tuple:
    """Sortable key for game versions such as "0.4", "1.0" or "1.0.0b"."""
    parts = []
    for piece in patch.split("."):
        m = re.fullmatch(r"(\d+)([a-z]*)", piece.strip().lower())
        if not m:
            raise ValueError(f"not a patch version: {patch!r}")
        parts.append((int(m.group(1)), m.group(2)))
    return tuple(parts)


def _missing(item: dict, keys: tuple, what: str) -> list[str]:
    return [f"{what}: missing field {k!r}" for k in keys if k not in item]


def _check_required(cat: dict) -> list[str]:
    errors = _missing(cat, _CATALOG_KEYS, "catalog")
    for o in cat.get("objectives", []):
        errors += _missing(o, _OBJECTIVE_KEYS, f"objective {o.get('id', '?')}")
        for r in o.get("rewards", []):
            errors += _missing(r, _REWARD_KEYS, f"reward {r.get('id', '?')} of {o.get('id', '?')}")
    for a in cat.get("areas", []):
        errors += _missing(a, _AREA_KEYS, f"area {a.get('id', '?')}")
    for s in cat.get("sources", []):
        errors += _missing(s, _SOURCE_KEYS, f"source {s.get('id', '?')}")
    return errors


def _duplicates(ids: list[str], what: str) -> list[str]:
    seen, errors = set(), []
    for i in ids:
        if i in seen:
            errors.append(f"duplicate {what} id {i!r}")
        seen.add(i)
    return errors


def _rewards(cat: dict) -> list[dict]:
    return [r for o in cat.get("objectives", []) for r in o.get("rewards", [])]


def _check_unique(cat: dict) -> list[str]:
    objective_ids = [o.get("id") for o in cat.get("objectives", [])]
    reward_ids = [r.get("id") for r in _rewards(cat)]
    errors = _duplicates(objective_ids, "objective") + _duplicates(reward_ids, "reward")
    errors += _duplicates([a.get("id") for a in cat.get("areas", [])], "area")
    errors += _duplicates([s.get("id") for s in cat.get("sources", [])], "source")
    errors += _duplicates([g.get("id") for g in cat.get("choice_groups", [])], "choice group")
    errors += [f"id {i!r} is used by both an objective and a reward"
               for i in sorted(set(objective_ids) & set(reward_ids))]
    return errors


def _check_vocab(cat: dict) -> list[str]:
    errors = []
    for o in cat.get("objectives", []):
        oid = o.get("id")
        if o.get("category") not in CATEGORIES:
            errors.append(f"objective {oid}: unknown category {o.get('category')!r}")
        if o.get("confidence") not in CONFIDENCE:
            errors.append(f"objective {oid}: unknown confidence {o.get('confidence')!r}")
        errors += [f"objective {oid}: unknown evidence kind {k!r}"
                   for k in o.get("evidence", []) if k not in EVIDENCE_KINDS]
        errors += [f"reward {r.get('id')}: unknown reward type {r.get('type')!r}"
                   for r in o.get("rewards", []) if r.get("type") not in REWARD_TYPES]
    return errors


def _check_references(cat: dict) -> list[str]:
    objective_ids = {o.get("id") for o in cat.get("objectives", [])}
    source_ids = {s.get("id") for s in cat.get("sources", [])}
    area_ids = {a.get("id") for a in cat.get("areas", [])} | set(cat.get("unmapped_area_ids", []))
    group_ids = {g.get("id") for g in cat.get("choice_groups", [])}
    errors = []
    for o in cat.get("objectives", []):
        oid = o.get("id")
        errors += [f"objective {oid}: unknown prerequisite {p!r}"
                   for p in o.get("prerequisites", []) if p not in objective_ids]
        errors += [f"objective {oid}: unknown source {s!r}" for s in o.get("sources", []) if s not in source_ids]
        errors += [f"objective {oid}: unknown area {a!r}" for a in o.get("area_ids", []) if a not in area_ids]
        groups = [o.get("choice_group")] + [r.get("choice_group") for r in o.get("rewards", [])]
        errors += [f"objective {oid}: unknown choice group {g!r}" for g in groups if g and g not in group_ids]
    return errors


def _find_cycle(graph: dict[str, list[str]]) -> list[str] | None:
    """Return one cycle (list of nodes) in a directed graph, or None."""
    state: dict[str, int] = {}  # 1 = on the current path, 2 = finished
    for start in graph:
        if state.get(start):
            continue
        path, stack = [], [(start, iter(graph.get(start, ())))]
        state[start] = 1
        path.append(start)
        while stack:
            node, children = stack[-1]
            child = next(children, None)
            if child is None:
                state[node] = 2
                path.pop()
                stack.pop()
            elif state.get(child) == 1:
                return path[path.index(child):] + [child]
            elif not state.get(child):
                state[child] = 1
                path.append(child)
                stack.append((child, iter(graph.get(child, ()))))
    return None


def _check_cycles(cat: dict) -> list[str]:
    graph = {o.get("id"): list(o.get("prerequisites", [])) for o in cat.get("objectives", [])}
    cycle = _find_cycle(graph)
    return [f"prerequisite cycle: {' -> '.join(cycle)}"] if cycle else []


def _check_choice_groups(cat: dict) -> list[str]:
    known = {o.get("id") for o in cat.get("objectives", [])} | {r.get("id") for r in _rewards(cat)}
    errors = []
    for g in cat.get("choice_groups", []):
        members = g.get("members") or []
        if len(set(members)) < 2:
            errors.append(f"choice group {g.get('id')!r} needs at least 2 members")
        errors += [f"choice group {g.get('id')!r}: unknown member {m!r}" for m in members if m not in known]
    return errors


def _check_id_map(cat: dict) -> list[str]:
    id_map = cat.get("id_map", {})
    current = {o.get("id") for o in cat.get("objectives", [])} | {r.get("id") for r in _rewards(cat)}
    errors = [f"id_map key {old!r} is still a current id" for old in id_map if old in current]
    errors += [f"id_map {old!r} -> unknown id {new!r}" for old, new in id_map.items()
               if new not in current and new not in id_map]
    cycle = _find_cycle({old: [new] for old, new in id_map.items()})
    if cycle:
        errors.append(f"id_map cycle: {' -> '.join(cycle)}")
    return errors


def _check_patches(cat: dict) -> list[str]:
    errors = []
    for o in cat.get("objectives", []):
        lo, hi = o.get("patch_min"), o.get("patch_max")
        try:
            if lo and hi and patch_key(lo) > patch_key(hi):
                errors.append(f"objective {o.get('id')}: patch_min {lo} is after patch_max {hi}")
        except ValueError as exc:
            errors.append(f"objective {o.get('id')}: {exc}")
    return errors


def _check_coverage(cat: dict) -> list[str]:
    acts = {str(a.get("act")) for a in cat.get("acts", [])}
    errors = []
    for act, by_category in cat.get("coverage", {}).items():
        if act not in acts:
            errors.append(f"coverage: unknown act {act!r}")
        for category, status in by_category.items():
            if category not in CATEGORIES:
                errors.append(f"coverage act {act}: unknown category {category!r}")
            if status not in COVERAGE_STATUSES:
                errors.append(f"coverage act {act} {category}: unknown status {status!r}")
    return errors


def _check_pob_rewards(cat: dict) -> list[str]:
    bindings = cat.get("pob_rewards", {})
    if not isinstance(bindings, dict):
        return ["pob_rewards must be an object"]
    permanent = {r.get("id") for r in _rewards(cat) if r.get("permanent")}
    errors = []
    for key, binding in bindings.items():
        variants = list(binding.values()) if isinstance(binding, dict) else [binding]
        if not key.startswith("quest") or not variants or any(
                not isinstance(ids, list) or not ids or any(not isinstance(rid, str) or rid not in permanent for rid in ids)
                for ids in variants):
            errors.append(f"pob_rewards {key!r}: expected permanent reward IDs for this input")
    return errors


def validate(cat: dict) -> list[str]:
    """Return every problem found in a catalog dict; an empty list means it is valid."""
    if not isinstance(cat, dict):
        return ["catalog must be a JSON object"]
    errors = _check_required(cat)
    for check in (_check_unique, _check_vocab, _check_references, _check_cycles, _check_choice_groups,
                  _check_id_map, _check_patches, _check_coverage, _check_pob_rewards):
        errors += check(cat)
    return errors


# ---------------------------------------------------------------- coverage and id mapping


def _category_summary(objectives: list[dict], status: str) -> dict:
    mandatory = {"yes": 0, "no": 0, "unknown": 0}
    for o in objectives:
        key = "unknown" if o.get("mandatory") is None else ("yes" if o["mandatory"] else "no")
        mandatory[key] += 1
    return {"status": status, "objectives": len(objectives), "mandatory": mandatory}


def coverage(cat: dict) -> dict:
    """Per act and category: the catalog's own status plus real objective counts.

    ``complete`` is True only when every act has all MANDATORY_CATEGORIES marked complete. No
    percentages are computed: with incomplete data a ratio would mislead.
    """
    declared = cat.get("coverage", {})
    acts_out, gaps = [], []
    for act in cat.get("acts", []):
        n = act["act"]
        statuses = declared.get(str(n), {})
        categories = {}
        for category in CATEGORIES:
            items = [o for o in cat.get("objectives", []) if o.get("act") == n and o.get("category") == category]
            status = statuses.get(category, "unknown")
            categories[category] = _category_summary(items, status)
            if status != "complete":
                gaps.append({"act": n, "category": category, "status": status})
        act_complete = all(categories[c]["status"] == "complete" for c in MANDATORY_CATEGORIES)
        acts_out.append({"act": n, "name": act.get("name"), "complete": act_complete, "categories": categories})
    outside = [o for o in cat.get("objectives", []) if o.get("act") is None]
    return {
        "patch": cat.get("patch"),
        "catalog_version": cat.get("catalog_version"),
        "mandatory_categories": list(MANDATORY_CATEGORIES),
        "complete": bool(acts_out) and all(a["complete"] for a in acts_out),
        "acts": acts_out,
        "outside_acts": len(outside),
        "gaps": gaps,
    }


def map_id(cat: dict, old_id: str) -> str | None:
    """Follow id_map from an old objective/reward id to the current id; None if it leads nowhere."""
    current = {o.get("id") for o in cat.get("objectives", [])} | {r.get("id") for r in _rewards(cat)}
    id_map = cat.get("id_map", {})
    seen = set()
    node = old_id
    while node not in current:
        if node in seen or node not in id_map:
            return None
        seen.add(node)
        node = id_map[node]
    return node
