"""Path of Building's own calculation, run headless from a temporary copy of the local install.

Skipped when POB/ (a PoB PoE2 install, not committed) is missing or not on Windows. The copy leaves
out the player's settings (Settings.xml), saved builds and textures.
"""

import hashlib
import os
import shutil
import time
from pathlib import Path

import pytest

from poe2c import character, compare, db, evaluator

POB = Path(__file__).resolve().parents[1] / "POB"
FIX = Path(__file__).resolve().parent / "fixtures" / "stash"
pytestmark = pytest.mark.skipif(os.name != "nt" or not evaluator._is_pob_dir(POB),
                                reason="needs a local Path of Building (PoE2) install in POB/ on Windows")
SKIP_TOP = {"Builds", "Settings.xml", "Update", "Update.exe", "Path of Building-PoE2.exe", "imgui.ini"}
SKIP_EXT = (".png", ".jpg", ".webp", ".zst", ".dds")


@pytest.fixture(scope="module")
def pob_copy(tmp_path_factory) -> Path:
    dst = tmp_path_factory.mktemp("pob") / "POB"

    def ignore(folder: str, names: list[str]) -> set[str]:
        skip = {n for n in names if n.lower().endswith(SKIP_EXT)}
        if Path(folder) == POB:
            skip |= SKIP_TOP & set(names)
        return skip

    shutil.copytree(POB, dst, ignore=ignore)
    return dst


def tree_digest(root: Path) -> str:
    h = hashlib.sha256()
    for p in sorted(root.rglob("*")):
        if p.is_file():
            h.update(str(p.relative_to(root)).encode())
            h.update(p.read_bytes() if p.suffix in (".lua", ".xml", ".json", ".txt") else str(p.stat().st_size).encode())
    return h.hexdigest()


@pytest.fixture(scope="module")
def worker(pob_copy):
    before = tree_digest(pob_copy)
    w = evaluator.Worker(pob_copy)
    w.start()
    yield w
    w.close()
    assert tree_digest(pob_copy) == before, "the PoB folder must never be written to"


XML = (FIX / "minimal_pob.xml").read_text(encoding="utf-8")
QUIVER = (FIX / "quiver_rare.txt").read_text(encoding="utf-8")


def test_worker_reports_version_and_loads(worker, pob_copy):
    assert worker.ready["ok"] and evaluator.pob_version(pob_copy).get("number")
    s = evaluator.Session(worker, XML, evaluator.CalcConfig())
    base = s.evaluate([[]])[0]
    assert base["ok"] and base["metrics"]["life"] and base["metrics"]["life"] > 0
    assert s.info["level"] == 30


def test_replacement_is_undone(worker):
    s = evaluator.Session(worker, XML, evaluator.CalcConfig())
    a, b, a2 = s.evaluate([[], [{"slot": "Weapon 2", "text": QUIVER}], []])
    assert a["ok"] and b["ok"] and a2["ok"]
    assert a["metrics"] == a2["metrics"]
    assert b["metrics"] != a["metrics"]


def test_problems_are_reported(worker):
    s = evaluator.Session(worker, XML, evaluator.CalcConfig())
    ring = (FIX / "ring_advanced.txt").read_text(encoding="utf-8")
    body = (FIX / "body_rare.txt").read_text(encoding="utf-8")
    late = body.replace("Requires: Level 22", "Requires: Level 65")
    base, wrong_slot, unparsed, empty, worn, too_high = s.evaluate([
        [], [{"slot": "Helmet", "text": ring}], [{"slot": "Helmet", "text": "not an item"}],
        [{"slot": "Weapon 2", "empty": True}], [{"slot": "Body Armour", "text": body}],
        [{"slot": "Body Armour", "text": late}]])
    assert not wrong_slot["ok"] and [p["reason"] for p in wrong_slot["problems"]] == ["not_valid_for_slot"]
    assert not unparsed["ok"] and [p["reason"] for p in unparsed["problems"]] == ["item_not_parsed"]
    assert empty["ok"] and empty["metrics"]["dps"] < base["metrics"]["dps"]  # the quiver adds damage
    # Build-wide requirements as PoB counts them (the body armour needs 20 Str; the character has less).
    assert worn["ok"] and any(u["attribute"] == "Str" for u in worn["unmet"]) and not worn["problems"]
    assert too_high["ok"] and [p["reason"] for p in too_high["problems"]] == ["level_too_low"]
    req = compare.requirements_of(s.parse_items([body])[0])
    assert req["level"] == 22 and req["str"] >= 17 and req["dex"] >= 17


def test_main_skill_choice(worker):
    s = evaluator.Session(worker, XML, evaluator.CalcConfig())
    groups = evaluator.describe_setup(s.info, s.cfg)["socket_groups"]
    assert groups and groups[0]["skills"]
    with pytest.raises(evaluator.EngineError):
        evaluator.Session(worker, XML, evaluator.CalcConfig(socket_group=99))
    worker.loaded_key = None  # the failed choice must not be reused


def test_cache_and_engine_version(worker, pob_copy, conn):
    s = evaluator.Session(worker, XML, evaluator.CalcConfig(), conn)
    first = s.evaluate([[{"slot": "Weapon 2", "text": QUIVER}]])[0]
    again = s.evaluate([[{"slot": "Weapon 2", "text": QUIVER}]])[0]
    assert "cached" not in first and again["cached"] and again["metrics"] == first["metrics"]
    other = pob_copy.parent / "other"
    other.mkdir(exist_ok=True)
    (other / "manifest.xml").write_text((pob_copy / "manifest.xml").read_text(encoding="utf-8").replace(
        evaluator.pob_version(pob_copy)["number"], "9.9.9"), encoding="utf-8")
    assert evaluator.engine_version(other) != evaluator.engine_version(pob_copy)


def test_timeout_kills_and_cancel(pob_copy):
    w = evaluator.Worker(pob_copy)
    w.start()
    private = w.user_dir
    assert private is not None and private.is_dir()
    s = evaluator.Session(w, XML, evaluator.CalcConfig())
    with pytest.raises(evaluator.EngineTimeout):
        w.request({"cmd": "evaluate", "sets": [[{"slot": "Weapon 2", "text": QUIVER}]] * 400}, timeout=0.05)
    assert not w.alive
    assert not private.exists()  # a killed worker leaves no folder behind
    w2 = evaluator.Worker(pob_copy)
    with w2:
        import threading
        ev = threading.Event()
        ev.set()
        with pytest.raises(evaluator.EngineCancelled):
            evaluator.Session(w2, XML, evaluator.CalcConfig()).evaluate([[{"slot": "Weapon 2", "text": QUIVER}]], cancel=ev)
        assert evaluator.Session(w2, XML, evaluator.CalcConfig()).evaluate([[]])[0]["ok"]
    assert s


def test_dead_worker_is_reported_and_replaced(pob_copy):
    with evaluator.acquire(pob_copy) as w:
        s = evaluator.Session(w, XML, evaluator.CalcConfig())
        assert s.evaluate([[]])[0]["ok"]
    dead = evaluator.POOL.take(pob_copy)
    private = dead.user_dir
    dead.proc.kill()  # as if the worker crashed between two requests
    dead.proc.wait(timeout=10)
    with pytest.raises(evaluator.EngineUnavailable):
        evaluator.Session(dead, XML, evaluator.CalcConfig()).evaluate([[]])
    assert not private.exists()
    evaluator.POOL.give_back(dead)  # a dead worker is not kept
    with evaluator.acquire(pob_copy) as fresh:
        assert fresh is not dead and fresh.alive
        assert evaluator.Session(fresh, XML, evaluator.CalcConfig()).evaluate([[]])[0]["ok"]
    evaluator.POOL.close_all()


def test_compare_item_end_to_end(conn, pob_copy):
    db.set_meta(conn, "pob_engine_dir", str(pob_copy))
    character.import_source(conn, str(FIX / "minimal_pob.xml"))
    t0 = time.monotonic()
    out = compare.compare_item(conn, text=QUIVER)
    sim = out["slots"][0]["simulation"]
    assert out["engine"]["available"] and sim["status"] == "verified" and sim["source"] == "Path of Building calculation"
    assert sim["metrics"]["dps"]["before"] is not None
    assert out["setup"]["skill"]
    assert time.monotonic() - t0 < 120
    evaluator.POOL.close_all()


def test_configuration_and_session_switch(worker):
    s0 = evaluator.Session(worker, XML, evaluator.CalcConfig())
    s1 = evaluator.Session(worker, XML, evaluator.CalcConfig(config={"resistancePenalty": 0}))
    assert evaluator.describe_setup(s0.info, s0.cfg)["resistance_penalty"] == -60
    assert evaluator.describe_setup(s1.info, s1.cfg)["resistance_penalty"] == 0
    # The worker holds s1's setup now; s0 must reload its own before calculating.
    r0 = s0.evaluate([[]])[0]["metrics"]["fire_res"]
    r1 = s1.evaluate([[]])[0]["metrics"]["fire_res"]
    assert r1 - r0 == 60


def test_optimise_with_real_engine(conn, pob_copy):
    import threading
    from poe2c import optimizer, stash
    db.set_meta(conn, "pob_engine_dir", str(pob_copy))
    character.import_source(conn, str(FIX / "minimal_pob.xml"))
    scope = stash.get_scope(conn)
    for name in ("quiver_rare.txt", "quiver_magic.txt", "ring_advanced.txt", "gloves_unique.txt", "body_rare.txt"):
        r = stash.add_text(conn, (FIX / name).read_text(encoding="utf-8"), scope_id=scope["id"])
        assert r["status"] == "added", (name, r)
    out = optimizer.optimise_build(conn, {"objective": "dps"}, lambda p: None, threading.Event())
    assert out["status"] == "done" and out["searched"]["errors"] == 0
    assert out["claim"] == "optimal_in_space" and out["searched"]["mode"] == "exhaustive"
    best = out["proposals"][0]
    assert best["diff"]["dps"]["after"] > best["diff"]["dps"]["before"]
    assert {c["slot"] for c in best["changes"]} >= {"Weapon 2"}
    evaluator.POOL.close_all()


def test_shared_sets_use_same_item_in_engine_and_replacements(conn, worker):
    xml = XML.replace('name="Weapon 1 Swap" itemId="4"', 'name="Weapon 1 Swap" itemId="0"')
    xml = xml.replace('weaponSet="1"', 'weaponSet="2"').replace('<Skill enabled=', '<Skill set2="false" enabled=')
    sid = character.import_source(conn, xml, "Test")["snapshot_id"]
    character.set_sharing(conn, sid, ["Weapon 1", "Weapon 2"], ["SkillGemIceShot"])
    ctx = compare.Context(conn, sid)
    assert ctx.by_slot["Weapon 2 Swap"] is ctx.by_slot["Weapon 2"]
    assert len(ctx.worn_for(["Weapon 2 Swap"])) == len(ctx.equipped) == 3
    session = ctx.session(worker)
    equipped = {i["slot"]: i["item_id"] for i in session.info["equipped"]}
    for slot in ["Weapon 1", "Weapon 2"]:
        assert equipped[slot] == equipped[slot + " Swap"]
    both = session.evaluate([[{"slot": s, "text": QUIVER}] for s in ("Weapon 2", "Weapon 2 Swap")])
    assert all(r["ok"] for r in both)
    assert both[0]["metrics"] == both[1]["metrics"]
