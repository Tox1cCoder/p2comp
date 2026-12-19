"""Gear search, item comparison and runs, on a stand-in calculation (tests/fakepob.py).

The real Path of Building engine is covered by tests/test_evaluator.py when POB/ is present.
"""

import itertools
import os
import sqlite3
import threading
import time
from pathlib import Path

import pytest

import fakepob
from poe2c import character, compare, db, optimizer, stash

FIX = Path(__file__).resolve().parent / "fixtures" / "stash"
CLASS = {"Ruby Ring": "Rings", "Ringmail Gauntlets": "Gloves", "Cowled Helm": "Helmets", "Studded Boots": "Boots"}


def item(name: str, base: str, mods: list[str], rarity: str = "Rare", level: int = 1, dex: int = 0,
         props: list[str] | None = None) -> str:
    req = f"Requires: Level {level}" + (f", {dex} Dex" if dex else "")
    lines = [f"Item Class: {CLASS[base]}", f"Rarity: {rarity}", name, base, "--------"]
    if props:
        lines += props + ["--------"]
    lines += [req, "--------", "Item Level: 40", "--------", *mods]
    return "\n".join(lines)


@pytest.fixture
def env(conn, monkeypatch, tmp_path):
    session_cls = fakepob.install(monkeypatch, tmp_path)
    character.import_source(conn, str(FIX / "minimal_pob.xml"))
    scope = stash.get_scope(conn)

    def add(text: str, distinct: bool = False) -> int:
        r = stash.add_text(conn, text, scope_id=scope["id"])
        if distinct and r["status"] == "review":
            stash.resolve_review(conn, r["item_id"], "distinct")
        else:
            assert r["status"] == "added", r
        return r["item_id"]

    return conn, scope, add, session_cls


def run(conn, **request) -> dict:
    return optimizer.optimise_build(conn, request, lambda p: None, threading.Event())


def changes(result: dict, rank: int = 0) -> dict:
    return {c["slot"]: c["name"] for c in result["proposals"][rank]["changes"]}


# ---------------------------------------------------------------- search


def test_exhaustive_matches_brute_force(env):
    conn, scope, add, _ = env
    rings = {"Ring A": ([40], 0), "Ring B": ([35], 30), "Ring C": ([10], 20)}
    for name, (life, fire) in rings.items():
        add(item(name, "Ruby Ring", [f"+{life[0]} to maximum Life"] + ([f"+{fire}% to Fire Resistance"] if fire else [])))
    add(item("Grip One", "Ringmail Gauntlets", ["+15 to maximum Life"]))
    add(item("Grip Two", "Ringmail Gauntlets", ["+25 to maximum Life"], dex=80))
    add(item("Ring D", "Ruby Ring", ["+5 to maximum Life", "+35 to Dexterity"]))
    add(item("Late Dome", "Cowled Helm", ["+90 to maximum Life"], level=40))  # character is level 30

    out = run(conn, objective="survival", constraints={"min_resists": {"fire": 20}})
    assert out["status"] == "done" and out["claim"] == "optimal_in_space" and out["searched"]["complete"]
    assert any(x["name"] == "Late Dome" and x.get("later") for x in out["left_out"])

    # Independent brute force over the same items: (life, fire, dex, dex needed) per item.
    worn = {"Ring 1": ("Test Band", 30, 25, 0, 0)}
    stash_items = {"Ring A": (40, 0, 0, 0), "Ring B": (35, 30, 0, 0), "Ring C": (10, 20, 0, 0), "Ring D": (5, 0, 35, 0),
                   "Grip One": (15, 0, 0, 0), "Grip Two": (25, 0, 0, 80)}
    fits = {"Ring 1": ["Ring A", "Ring B", "Ring C", "Ring D"], "Ring 2": ["Ring A", "Ring B", "Ring C", "Ring D"],
            "Gloves": ["Grip One", "Grip Two"]}
    best = None
    for pick in itertools.product(*[[None] + fits[s] for s in fits]):
        chosen = {s: p for s, p in zip(fits, pick) if p}
        if len(set(chosen.values())) != len(chosen):
            continue
        gear = {s: (n, *stash_items[n]) for s, n in chosen.items()}
        full = {**{s: v for s, v in worn.items() if s not in gear}, **gear}
        life = 100 + sum(v[1] for v in full.values())
        fire = sum(v[2] for v in full.values())
        dex = fakepob.BASE_ATTR + sum(v[3] for v in full.values())
        if fire < 20 or any(v[4] > dex for v in full.values()) or not chosen:
            continue
        key = (life, -len(chosen))
        if best is None or key > best[0]:
            best = (key, chosen)
    assert out["proposals"][0]["diff"]["life"]["after"] == best[0][0]
    assert changes(out) == best[1]
    scores = [p["score"] for p in out["proposals"]]
    assert scores == sorted(scores, reverse=True)


def test_one_item_is_used_once(env):
    conn, _, add, _ = env
    add(item("Only Ring", "Ruby Ring", ["+80 to maximum Life"]))
    out = run(conn, objective="survival")
    for p in out["proposals"]:
        ids = [c["item_id"] for c in p["changes"]]
        assert len(ids) == len(set(ids))
    # Ring 2 is empty, so the best is to wear it there and keep Test Band.
    assert changes(out) == {"Ring 2": "Only Ring"}


def test_item_made_wearable_by_another(env):
    conn, _, add, _ = env
    add(item("Dex Ring", "Ruby Ring", ["+5 to maximum Life", "+35 to Dexterity"]))
    add(item("Heavy Grip", "Ringmail Gauntlets", ["+60 to maximum Life"], dex=80))
    out = run(conn, objective="survival")
    assert changes(out) == {"Ring 2": "Dex Ring", "Gloves": "Heavy Grip"}
    order = out["proposals"][0]["equip_order"]
    assert order["status"] == "ok" and [o["name"] for o in order["order"]] == ["Dex Ring", "Heavy Grip"]
    singles = [p for p in out["proposals"] if changes(out, out["proposals"].index(p)) == {"Gloves": "Heavy Grip"}]
    assert not singles  # alone it cannot be worn


def test_own_bonus_only_is_flagged(env):
    conn, _, add, _ = env
    add(item("Self Grip", "Ringmail Gauntlets", ["+60 to maximum Life", "+40 to Dexterity"], dex=80))
    out = run(conn, objective="survival")
    p = out["proposals"][0]
    assert changes(out) == {"Gloves": "Self Grip"}
    assert p["equip_order"]["status"] == "needs_check" and p["equip_order"]["stuck"] == ["Self Grip"]


def test_locked_slots_and_exclusions(env):
    conn, _, add, _ = env
    ring = add(item("Ring A", "Ruby Ring", ["+40 to maximum Life"]))
    grip = add(item("Grip One", "Ringmail Gauntlets", ["+15 to maximum Life"]))
    out = run(conn, objective="survival", locked_slots=["Ring 1", "Ring 2"])
    assert changes(out) == {"Gloves": "Grip One"}
    out = run(conn, objective="survival", excluded_items=[grip])
    assert all("Gloves" not in changes(out, i) for i in range(len(out["proposals"])))
    assert any(x["item_id"] == grip and x["reason"] == "excluded" for x in out["left_out"])
    out = run(conn, objective="survival", max_changes=1)
    assert all(len(p["changes"]) == 1 for p in out["proposals"])
    assert ring


def test_thresholds(env):
    conn, _, add, _ = env
    add(item("Ring A", "Ruby Ring", ["+40 to maximum Life"]))
    out = run(conn, objective="survival", constraints={"min_resists": {"fire": 20}})
    # Replacing Test Band (25% fire) would drop fire resistance to 0: only Ring 2 is allowed.
    assert all(changes(out, i) == {"Ring 2": "Ring A"} for i in range(len(out["proposals"])))
    out = run(conn, objective="survival", constraints={"min_resists": {"fire": 50}})
    assert out["proposals"] == [] and "misses the thresholds" in out["message"]
    assert out["baseline"]["shortfalls"][0]["what"] == "fire_res"
    out = run(conn, objective="survival", constraints={"min_life": 1000})
    assert out["proposals"] == [] and out["closest_below_thresholds"]


def test_meeting_thresholds_the_current_gear_misses(env):
    conn, _, add, _ = env
    add(item("Fire Ring", "Ruby Ring", ["+5 to maximum Life", "+40% to Fire Resistance"]))
    # Test Band (30 life, 25% fire) misses fire >= 30. With Ring 2 locked, Fire Ring must replace it:
    # less Life (a lower survival score), but the only set that meets the threshold.
    out = run(conn, objective="survival", locked_slots=["Ring 2"], constraints={"min_resists": {"fire": 30}})
    assert out["baseline"]["shortfalls"][0]["what"] == "fire_res"
    best = out["proposals"][0]
    assert changes(out) == {"Ring 1": "Fire Ring"} and best["score"] < 1
    assert best["meets_thresholds_current_misses"] and "lower objective" in best["note"]
    # Without the threshold it is not proposed: it is worse than the current gear.
    assert run(conn, objective="survival", locked_slots=["Ring 2"])["proposals"] == []
    # The same for single items.
    up = compare.find_upgrades(conn, {"objective": "survival", "slots": ["Ring 1"], "constraints": {"min_resists": {"fire": 30}}})
    assert [u["name"] for u in up["upgrades"]] == ["Fire Ring"] and up["upgrades"][0]["meets_thresholds_current_misses"]
    assert compare.find_upgrades(conn, {"objective": "survival", "slots": ["Ring 1"]})["upgrades"] == []


def test_unidentified_items_are_not_calculated(env):
    conn, scope, _, _ = env
    text = (FIX / "rare_unidentified.txt").read_text(encoding="utf-8")
    r = stash.add_text(conn, text, scope_id=scope["id"])
    assert r["status"] == "review"
    stash.set_status(conn, r["item_id"], "available")  # the player keeps it anyway
    out = run(conn, objective="survival")
    assert any(x["item_id"] == r["item_id"] and x["reason"].startswith("unidentified") for x in out["left_out"])
    cmp = compare.compare_item(conn, r["item_id"])
    assert all(s["simulation"]["status"] == "not_run" for s in cmp["slots"]) and cmp["slots"][0]["raw"]


def test_no_upgrade(env):
    conn, _, add, _ = env
    add(item("Life Ring", "Ruby Ring", ["+40 to maximum Life"]))
    out = run(conn, objective="dps")  # life does not change DPS here
    assert out["status"] == "done" and out["proposals"] == [] and "nothing tried" in out["message"]


def test_objective_without_dps(env):
    conn, _, add, session_cls = env
    session_cls.zero_dps = True
    add(item("Life Ring", "Ruby Ring", ["+40 to maximum Life"]))
    for objective in ("dps", "balanced"):
        out = run(conn, objective=objective)
        assert out["status"] == "objective_unavailable" and "proposals" not in out
    assert run(conn, objective="survival")["proposals"]
    with pytest.raises(ValueError):
        run(conn, objective="speed")


def test_limited_unique(env):
    conn, _, add, _ = env
    text = item("Lone Band", "Ruby Ring", ["+50 to maximum Life"], rarity="Unique", props=["Limited to: 1"])
    add(text)
    add(text, distinct=True)
    out = run(conn, objective="survival")
    for i in range(len(out["proposals"])):
        assert list(changes(out, i).values()).count("Lone Band") <= 1


def test_bounded_search_is_not_called_optimal(env):
    conn, _, add, _ = env
    for i in range(10):
        add(item(f"Ring {i}", "Ruby Ring", [f"+{10 + i} to maximum Life", f"+{i}% to Cold Resistance"]))
    for i in range(6):
        add(item(f"Grip {i}", "Ringmail Gauntlets", [f"+{5 + i} to maximum Life"]))
    out = run(conn, objective="survival", budget=60)
    s = out["searched"]
    assert s["mode"] == "bounded" and out["claim"] == "best_tried" and not s["complete"]
    # distinct sets: no ring twice, ring order once: 1 + 10 + 10 + C(10, 2) ring choices, 7 glove choices
    assert s["evaluated"] <= 60 and s["space_size"] == (1 + 10 + 10 + 45) * 7
    assert out["proposals"] and "not proven" in out["claim_text"]


def test_budget_exhausted_on_singles_is_not_exhaustive(env):
    conn, _, add, _ = env
    for i in range(10):
        add(item(f"Grip {i}", "Ringmail Gauntlets", [f"+{5 + i} to maximum Life"]))
    out = run(conn, objective="survival", budget=10)
    assert out["claim"] == "best_tried"
    assert not out["searched"]["complete"]
    assert out["searched"]["stop_reason"] == "budget"


def test_single_change_limit_in_large_search(env, monkeypatch):
    conn, _, add, _ = env
    monkeypatch.setattr(optimizer, "ENUMERATE_LIMIT", 2)
    add(item("Grip", "Ringmail Gauntlets", ["+50 to maximum Life"]))
    add(item("Dome", "Cowled Helm", ["+50 to maximum Life"]))
    out = run(conn, objective="survival", max_changes=1)
    assert out["proposals"] and all(len(p["changes"]) == 1 for p in out["proposals"])


def test_spirit_shortage_is_invalid(env):
    conn, _, add, session_cls = env
    session_cls.reserved_spirit = 30
    add(item("Spirit Ring", "Ruby Ring", ["+40 to Spirit"]))
    add(item("Life Ring", "Ruby Ring", ["+40 to maximum Life"]))
    # The baseline is already short of Spirit, so that is not blamed on any change.
    out = run(conn, objective="survival")
    assert out["proposals"]


# ---------------------------------------------------------------- single item and upgrades


def test_compare_item_verified_and_requirements(env):
    conn, _, add, _ = env
    rid = add(item("Ring A", "Ruby Ring", ["+40 to maximum Life"]))
    out = compare.compare_item(conn, item_id=rid)
    assert [s["slot"] for s in out["slots"]] == ["Ring 1", "Ring 2"]
    r1, r2 = (s["simulation"] for s in out["slots"])
    assert r1["status"] == "verified" and r1["metrics"]["life"]["change"] == 10 and r2["metrics"]["life"]["change"] == 40
    assert out["slots"][0]["raw"]["gained"] == [] and out["slots"][0]["raw"]["changed"]
    grip = item("Heavy Grip", "Ringmail Gauntlets", ["+60 to maximum Life"], dex=80)
    out = compare.compare_item(conn, text=grip)
    sim = out["slots"][0]["simulation"]
    assert sim["wearable"] is False and sim["attribute_failures"][0]["attribute"] == "dex"
    assert out["item"]["item_id"] is None


def test_compare_item_without_engine(conn, monkeypatch):
    from poe2c import evaluator
    monkeypatch.setattr(evaluator, "engine_status", lambda c: {"available": False, "reason": "no PoB", "engine_version": None})
    character.import_source(conn, str(FIX / "minimal_pob.xml"))
    out = compare.compare_item(conn, text=item("Ring A", "Ruby Ring", ["+40 to maximum Life"]))
    assert all(s["simulation"]["status"] == "unavailable" for s in out["slots"])
    assert out["slots"][1]["raw"]["gained"] == ["+40 to maximum Life"]


JEWEL = """Item Class: Jewels
Rarity: Rare
Dusk Bliss
Sapphire
--------
Item Level: 54
--------
10% increased Damage with Bows
12% increased Life Recovery from Flasks"""


def _save_with_jewel_sockets(conn, tmp_path, nodes: str) -> None:
    """The fixture save with `nodes` allocated; 26725 holds its jewel, 7960 and 50000 are sockets too."""
    for skill in (26725, 7960, 50000):
        conn.execute("INSERT INTO passives(string_id, skill, name, kind, ascendancy, stats) VALUES(?,?,?,?,?,?)",
                     (f"jewel_slot{skill}", skill, "Jewel Socket", "jewel", None, ""))
    conn.commit()
    save = tmp_path / "jewels.xml"
    save.write_text((FIX / "minimal_pob.xml").read_text(encoding="utf-8").replace('nodes="1,2,3"', f'nodes="{nodes}"'),
                    encoding="utf-8")
    character.import_source(conn, str(save))


def test_jewel_is_compared_in_allocated_sockets(conn, monkeypatch, tmp_path):
    from poe2c import evaluator
    monkeypatch.setattr(evaluator, "engine_status", lambda c: {"available": False, "reason": "no PoB", "engine_version": None})
    _save_with_jewel_sockets(conn, tmp_path, "1,2,3,26725,7960")
    out = compare.compare_item(conn, text=JEWEL)
    assert [s["slot"] for s in out["slots"]] == ["Jewel 7960", "Jewel 26725"]  # 50000 is not allocated
    empty, worn = out["slots"]
    assert empty["equipped"] is None and empty["raw"]["gained"] == ["10% increased Damage with Bows",
                                                                     "12% increased Life Recovery from Flasks"]
    assert worn["equipped"]["name"] == "Sapphire Jewel of the Test"
    assert worn["raw"]["lost"] == ["+10% to Cold Resistance"]


def test_jewel_without_a_socket_says_why(conn, tmp_path):
    from poe2c import mcp_server
    _save_with_jewel_sockets(conn, tmp_path, "1,2,3")
    out = mcp_server.evaluate_loot(JEWEL)
    assert "jewel socket" in out["error"]


def test_find_upgrades(env):
    conn, _, add, _ = env
    add(item("Ring A", "Ruby Ring", ["+40 to maximum Life"]))
    add(item("Heavy Grip", "Ringmail Gauntlets", ["+60 to maximum Life"], dex=80))
    out = compare.find_upgrades(conn, {"objective": "survival"})
    assert out["status"] == "done" and [(u["name"], u["slot"]) for u in out["upgrades"]] == [("Ring A", "Ring 2"), ("Ring A", "Ring 1")]
    assert out["invalid"][0]["name"] == "Heavy Grip"


# ---------------------------------------------------------------- build comparison


def test_compare_builds(env, tmp_path):
    conn, _, add, _ = env
    first = character.get_snapshot_row(conn)["id"]
    other = (FIX / "minimal_pob.xml").read_text(encoding="utf-8")
    other = other.replace('nameSpec="Ice Shot"', 'nameSpec="Lightning Arrow"').replace(
        "SkillGemIceShot", "SkillGemLightningArrow").replace('nodes="1,2,3"', 'nodes="1,2,16142"').replace(
        "Test Band", "Other Band")
    p = tmp_path / "other.xml"
    p.write_text(other, encoding="utf-8")
    second = character.import_source(conn, str(p))["snapshot_id"]
    add(item("Ring A", "Ruby Ring", ["+40 to maximum Life"]))
    out = optimizer.compare_builds(conn, {"snapshot_ids": [first, second], "character_snapshot_id": first,
                                          "objective": "survival"}, lambda p: None, threading.Event())
    assert out["comparable"] and len(out["ranking"]) == 2
    b1, b2 = out["builds"]
    assert b1["gear_used"] == "its own PoB save" and b2["gear_used"].startswith("the gear the character wears")
    assert [i["name"] for i in b2["build_items_not_owned"]] == ["Other Band"]
    assert b2["missing_gems"] and b2["passives"]["notables_to_allocate"] == ["Deep Freeze"]
    # Same gear and stash for both: the same best life.
    assert b1["best_metrics"]["life"] == b2["best_metrics"]["life"]

    infeasible = optimizer.compare_builds(
        conn, {"snapshot_ids": [first, second], "character_snapshot_id": first,
               "objective": "survival", "constraints": {"min_life": 1000}},
        lambda p: None, threading.Event())
    assert not infeasible["comparable"] and infeasible["ranking"] is None
    assert "threshold" in infeasible["not_comparable_because"][0]

    leveled = other.replace('level="30"', 'level="40"')
    p.write_text(leveled, encoding="utf-8")
    third = character.import_source(conn, str(p))["snapshot_id"]
    out = optimizer.compare_builds(conn, {"snapshot_ids": [first, third], "character_snapshot_id": first},
                                   lambda p: None, threading.Event())
    assert not out["comparable"] and out["ranking"] is None and "levels" in out["not_comparable_because"][0]
    with pytest.raises(ValueError):
        optimizer.compare_builds(conn, {"snapshot_ids": [first]}, lambda p: None, threading.Event())


# ---------------------------------------------------------------- runs


def test_run_lifecycle_reuse_and_stale(env):
    conn, scope, add, _ = env
    add(item("Ring A", "Ruby Ring", ["+40 to maximum Life"]))
    started = optimizer.start_run("optimize", {"objective": "survival"})
    optimizer.wait(started["run_id"], 30)
    done = optimizer.get_run(conn, started["run_id"])
    assert done["state"] == "done" and done["result"]["proposals"] and "stale" not in done
    again = optimizer.start_run("optimize", {"objective": "survival"})
    assert again["reused"] and again["run_id"] == started["run_id"]
    add(item("Ring B", "Ruby Ring", ["+45 to maximum Life"]))
    assert optimizer.get_run(conn, started["run_id"])["stale"] == ["the stash changed since this run"]
    fresh = optimizer.start_run("optimize", {"objective": "survival"})
    assert fresh["run_id"] != started["run_id"]
    optimizer.wait(fresh["run_id"], 30)
    assert optimizer.get_run(conn, fresh["run_id"])["state"] == "done"
    assert optimizer.status(conn)["runs"]["done"] == 2


def test_run_cancel(env):
    conn, _, add, session_cls = env
    session_cls.delay = 0.03
    for i in range(8):
        add(item(f"Ring {i}", "Ruby Ring", [f"+{10 + i} to maximum Life"]))
    started = optimizer.start_run("optimize", {"objective": "survival", "budget": 2000})
    time.sleep(0.3)
    sent = optimizer.cancel_run(conn, started["run_id"])
    assert sent["cancel_sent"]
    optimizer.wait(started["run_id"], 30)
    assert optimizer.get_run(conn, started["run_id"])["state"] == "cancelled"


def test_failed_and_interrupted_runs(env):
    conn, *_ = env
    bad = optimizer.start_run("optimize", {"objective": "speed"})
    optimizer.wait(bad["run_id"], 30)
    view = optimizer.get_run(conn, bad["run_id"])
    assert view["state"] == "failed" and "unknown objective" in view["error"]
    now = optimizer._now()
    with conn:
        for pid in (os.getpid(), 2 ** 22 + 7):
            conn.execute("INSERT INTO optimization_runs(kind, config_hash, state, owner_pid, heartbeat_at, created_at, request) "
                         "VALUES('optimize','x','running',?,?,?,?)", (pid, now, now, db.pack({})))
    assert optimizer.mark_interrupted(conn) == 2
    assert {r["state"] for r in optimizer.list_runs(conn)} == {"failed", "interrupted"}
    with pytest.raises(ValueError):
        optimizer.start_run("teleport", {})


def test_run_whose_thread_cannot_open_the_database_is_not_left_running(env, monkeypatch):
    conn, *_ = env
    real_connect = optimizer.db.connect

    def connect_but_not_in_run_threads(*args, **kwargs):
        if threading.current_thread().name.startswith("poe2c-run-"):
            raise sqlite3.OperationalError("database is locked")
        return real_connect(*args, **kwargs)

    monkeypatch.setattr(optimizer.db, "connect", connect_but_not_in_run_threads)
    started = optimizer.start_run("optimize", {"objective": "survival"}, reuse=False)
    optimizer.wait(started["run_id"], 30)
    assert optimizer.get_run(conn, started["run_id"])["state"] == "interrupted"
