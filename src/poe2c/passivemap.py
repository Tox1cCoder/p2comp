"""Passive tree map: node positions from Path of Building's tree data, and the order in which to
allocate the guide's passives starting from what the character already has.

Positions follow PoB: a node sits on an orbit around its group's centre,
x = group.x + r * sin(angle), y = group.y - r * cos(angle).
Ascendancy nodes are left out of the map (they live on separate small trees).
"""

from __future__ import annotations

import math
import sqlite3
from collections import deque
from typing import Any

from . import db

# Compact kind codes shared with the UI (app.js KIND).
KIND_CODES = {"small": 0, "notable": 1, "keystone": 2, "jewel": 3, "class_start": 4, "attribute": 5,
              "ascendancy_start": 6}
BIG_KINDS = ("notable", "keystone", "jewel")


def build_layout(tree: dict[str, Any], kind_of) -> dict[str, Any] | None:
    """Positions, kinds, names and links of the main tree, or None if the data has no geometry."""
    groups = tree.get("groups")
    consts = tree.get("constants") or {}
    radii, angles = consts.get("orbitRadii"), consts.get("orbitAnglesByOrbit")
    if not groups or not radii or not angles:
        return None

    def group_at(g: Any) -> dict[str, Any] | None:
        if isinstance(groups, dict):
            return groups.get(g) or groups.get(str(g))
        return groups[g - 1] if isinstance(g, int) and 1 <= g <= len(groups) else None  # Lua lists are 1-based

    nodes, centres, kept = [], {}, set()
    for node in tree["nodes"].values():
        if not isinstance(node, dict) or node.get("ascendancyName") or "group" not in node:
            continue
        grp = group_at(node["group"])
        orbit, index = node.get("orbit", 0), node.get("orbitIndex", 0)
        try:
            r, a = radii[orbit], angles[orbit][index]
        except (IndexError, TypeError, KeyError):
            continue
        if grp is None:
            continue
        x, y = grp["x"] + r * math.sin(a), grp["y"] - r * math.cos(a)
        centres[node["group"]] = (round(grp["x"]), round(grp["y"]))
        stats = node.get("stats") or []
        nodes.append([node["skill"], round(x), round(y), KIND_CODES.get(kind_of(node), 0), node["group"], orbit,
                      round(a, 4), node.get("name") or "", "\n".join(stats) if isinstance(stats, list) else ""])
        kept.add(node["skill"])

    edges = set()
    for node in tree["nodes"].values():
        if not isinstance(node, dict) or node.get("skill") not in kept:
            continue
        for c in node.get("connections") or []:
            other = c.get("id") if isinstance(c, dict) else c
            if other in kept and other != node["skill"]:
                edges.add((min(node["skill"], other), max(node["skill"], other)))

    xs, ys = [n[1] for n in nodes], [n[2] for n in nodes]
    return {
        "nodes": nodes,  # [skill, x, y, kind, group, orbit, angle, name, stats]
        "edges": sorted(edges),
        "groups": {str(g): c for g, c in centres.items()},
        "radii": list(radii),
        "bounds": [min(xs), min(ys), max(xs), max(ys)] if nodes else [0, 0, 0, 0],
    }


def save_layout(conn: sqlite3.Connection, layout: dict[str, Any] | None) -> None:
    conn.execute("DELETE FROM tree_layout")
    if layout:
        conn.execute("INSERT INTO tree_layout(id, data) VALUES(1, ?)", (db.pack(layout),))


def layout(conn: sqlite3.Connection) -> dict[str, Any]:
    row = conn.execute("SELECT data FROM tree_layout WHERE id=1").fetchone()
    if row is None:
        raise LookupError("no passive tree map yet: update the game data (Settings, or `poe2c gamedata update`)")
    return db.unpack(row["data"])


def _can_follow(owners: dict[int, int], source: int, target: int) -> bool:
    # Shared nodes must remain connected when switching sets.
    return not owners.get(source) or owners[source] == owners.get(target)


def allocation_order(adjacent: dict[int, set[int]], have: set[int], targets: set[int],
                     big: set[int] = frozenset(), seeds: set[int] = frozenset(),
                     owners: dict[int, int] | None = None) -> list[int]:
    """Targets in an order that can be allocated one by one (each step touches an allocated node),
    grouped by branch: repeatedly walk the shortest path, through target nodes only, to the nearest
    remaining notable / keystone / jewel (`big`), then take the remaining small nodes.

    Targets that cannot be reached that way (the guide routes through nodes the character skipped)
    come last.
    """
    owners = owners or {}
    reached = set(have) | set(seeds)
    left = set(targets) - reached
    order: list[int] = []

    def take(path: list[int]) -> None:
        for n in path:
            if n in left:
                left.discard(n)
                reached.add(n)
                order.append(n)

    def nearest(goals: set[int]) -> list[int] | None:
        """Shortest path from the reached set to any goal, stepping only on remaining targets."""
        start = sorted(t for t in left if any(_can_follow(owners, n, t) for n in adjacent.get(t, set()) & reached))
        prev: dict[int, int | None] = {t: None for t in start}
        queue = deque(start)
        while queue:
            n = queue.popleft()
            if n in goals:
                path = [n]
                while prev[path[-1]] is not None:
                    path.append(prev[path[-1]])
                return path[::-1]
            for m in sorted(adjacent.get(n, ())):
                if m in left and m not in prev and _can_follow(owners, n, m):
                    prev[m] = n
                    queue.append(m)
        return None

    while left & big:
        path = nearest(left & big)
        if path is None:
            break
        take(path)
    while True:  # small nodes not on the way to any notable
        path = nearest(left)
        if path is None:
            break
        take(path)
    order += sorted(left)
    return order


def plan(conn: sqlite3.Connection, stage: int | None = None, build: str | int | None = None,
         character: str | None = None, sync: bool = False) -> dict[str, Any]:
    """What the map shows: allocated nodes, the guide stage's nodes and the order to take them in."""
    # Imported here: gamedata imports this module, and builds / character import gamedata.
    from . import builds
    from . import character as charmod
    from .builds import Resolver

    lay = layout(conn)
    main = {n[0]: n for n in lay["nodes"]}
    adjacent: dict[int, set[int]] = {}
    for a, b in lay["edges"]:
        adjacent.setdefault(a, set()).add(b)
        adjacent.setdefault(b, set()).add(a)

    yours: dict[int, int] = {}
    char_info: dict[str, Any] | None = None
    try:
        if sync:
            charmod.refresh(conn)
        row = charmod._latest(conn, character)
        snap = charmod.load_snapshot(row)
        yours = {n: ws for n, ws in charmod._node_sets(snap.get("tree") or {}).items() if n in main}
        char_info = {"character": row["character"], "level": snap.get("level"), "saved_at": row["saved_at"]}
    except LookupError:
        pass

    b = builds.find_build(conn, build)
    stages = conn.execute("SELECT idx, name, level_min, level_max, data FROM build_stages WHERE build_id=? ORDER BY idx",
                          (b["id"],)).fetchall()
    if stage is None:
        chosen, _ = builds._stage_for_level(conn, b["id"], (char_info or {}).get("level") or 1)
        stage = chosen["idx"]
    st = next((s for s in stages if s["idx"] == stage), None)
    if st is None:
        raise LookupError(f"the guide has no stage {stage}")

    res = Resolver(conn)
    planned: dict[int, int] = {}
    unresolved = []
    for p in db.unpack(st["data"])["passives"]:
        row = res.passives.get(p["id"])
        if row is None:
            unresolved.append(p["id"])
        elif row["skill"] in main:
            planned[row["skill"]] = int(p.get("weapon_set") or 0)

    have_main, guide = set(yours), set(planned)
    owners = planned | yours
    starts = {n for n in owners if main[n][3] == KIND_CODES["class_start"]}
    seeds = (have_main & starts) or starts
    targets = guide - have_main - starts
    big = {n for n in targets if main[n][3] in (KIND_CODES["notable"], KIND_CODES["keystone"], KIND_CODES["jewel"])}
    order = allocation_order(adjacent, have_main, targets, big, seeds=seeds, owners=owners)
    reached = have_main | seeds
    reachable_now = [n for n in order if any(_can_follow(owners, a, n) for a in adjacent.get(n, set()) & reached)]

    # Keep each run within one set, even where the path switches at a small node.
    steps = []
    start = 1
    for i, n in enumerate(order, 1):
        if n not in big and i < len(order) and planned[n] == planned[order[i]]:
            continue
        node = main[n]
        steps.append({"to": node[7] if n in big else None, "kind": node[3], "skill": n,
                      "weapon_set": planned[n], "points": i - start + 1, "from_step": start, "to_step": i,
                      "stats": node[8].splitlines()})
        start = i + 1

    def points(nodes: dict[int, int]) -> dict[str, Any]:
        return charmod._point_totals(ws for n, ws in nodes.items() if n not in starts)

    spent = points(yours)
    return {
        "build": {"id": b["id"], "title": b["title"]},
        "stages": [{"idx": s["idx"], "name": s["name"], "levels": f"{s['level_min']}-{s['level_max']}"} for s in stages],
        "stage": {"idx": st["idx"], "name": st["name"], "levels": f"{st['level_min']}-{st['level_max']}"},
        "character": char_info,
        "allocated": sorted(have_main),
        "guide": sorted(guide),
        "owners": {"yours": yours, "guide": planned},
        "points": {"yours": spent, "guide": points(planned)},
        "points_to_take": points(owners)["normal"] - spent["normal"],
        "mismatch": sorted(n for n in (have_main & guide) - starts if yours[n] != planned[n]),
        "order": order,
        "next": reachable_now,
        "extra": sorted(have_main - guide - starts),
        "steps": steps,
        "unresolved_ids": unresolved,
    }
