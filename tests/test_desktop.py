import os
import re
import sys
import time

import pytest

from poe2c import character, desktop

from test_character import pob_xml, to_code


def test_page_inlines_css_and_js():
    html = desktop.page_html()
    assert "/*__CSS__*/" not in html and "/*__JS__*/" not in html
    assert "--accent" in html and "pywebviewready" in html
    # Everything is inline: no external scripts, styles or network sources.
    assert not re.search(r"<(script|link)[^>]+(src|href)=", html)
    assert "default-src 'none'" in html
    # Only the page's own <script> block may close a script tag.
    assert html.count("</script>") == 1


def test_page_never_spreads_lists_into_replace_children():
    # replaceChildren(...list) writes a null entry as the text "null" (seen in Kho đồ with no recent
    # changes); setChildren() drops empty entries like h() does.
    js = desktop.page_html()
    spreads = re.findall(r"\.(?:replaceChildren|append)\(\.\.\.(?!kids\.flat|campBody\(\)\.flat)", js)
    assert spreads == []


def test_inline_safe_escapes_closing_tags():
    assert desktop._inline_safe('x = "</script>"; y = "</style>"') == 'x = "<\\/script>"; y = "<\\/style>"'


def test_overview_without_data_reports_instead_of_raising(conn):
    out = desktop.Api().overview()
    assert out["builds"] == []
    assert "error" in out["character"]
    assert "compare" not in out


def test_overview_with_character(conn, tmp_path):
    character.configure(conn, "xarcstark", tmp_path / "missing")
    character.import_source(conn, to_code(pob_xml(level=11)))
    out = desktop.Api().overview(sync=False)
    assert out["character"]["level"] == 11
    assert out["settings"]["character"] == "xarcstark"


def test_errors_come_back_as_data(conn):
    api = desktop.Api()
    assert "error" in api.stage(10)  # no build imported
    assert "error" in api.set_character("  ")
    assert "error" in api.import_character("")
    assert "error" in api.import_character("not a pob code")


def test_prefs_round_trip(conn):
    api = desktop.Api()
    assert api.get_prefs() == {}
    assert api.set_prefs({"act_penalty": -10}) == {"ok": True}
    assert api.get_prefs() == {"act_penalty": -10}


def test_open_url_only_allows_web_links(monkeypatch):
    opened = []
    monkeypatch.setattr(desktop.webbrowser, "open", opened.append)
    api = desktop.Api()
    assert "error" in api.open_url("file:///C:/Windows/System32/calc.exe")
    assert "error" in api.open_url("javascript:alert(1)")
    assert api.open_url("https://mobalytics.gg/poe-2") == {"ok": True}
    assert opened == ["https://mobalytics.gg/poe-2"]


# ---------------------------------------------------------------- stash and optimiser (fake PoB engine)

import time
from pathlib import Path

import pytest

import fakepob
from poe2c import evaluator, optimizer, stash
from test_stash_mcp import call, ring

FIX = Path(__file__).resolve().parent / "fixtures" / "stash"


@pytest.fixture
def shop(conn, monkeypatch, tmp_path):
    session_cls = fakepob.install(monkeypatch, tmp_path)
    character.import_source(conn, str(FIX / "minimal_pob.xml"))
    scope = stash.get_scope(conn)
    api = desktop.Api()
    for text in (ring("Ring A", 40), ring("Ring B", 25), ring("Late Ring", 90, level=60)):
        assert api.stash_add(text, scope["id"])["status"] == "added"
    return api, scope["id"], session_cls


def desktop_request(**extra):
    """What the Tối ưu đồ screen sends (see optForm in app.js)."""
    req = {"objective": "survival", "calc": {"config": {}}, "locked_slots": [], "excluded_items": [],
           "constraints": {"min_life": None, "min_resists": {"fire": 20}}, "budget": 1500, "top": 5}
    return {**req, **extra}


def finish(api, run_id, seconds=30):
    optimizer.wait(run_id, seconds)
    return api.run_get(run_id)


def test_stash_through_the_desktop_api(shop):
    api, scope_id, _ = shop
    over = api.stash_overview()
    assert "scope" in over, over
    assert over["scope"]["scope_id"] == scope_id and over["scope"]["counts"]["available"] == 3
    assert over["scan"]["running"] is False and over["engine"]["available"]
    rings = api.stash_list(scope_id, {"max_level": 30})
    assert sorted(i["name"] for i in rings["items"]) == ["Ring A", "Ring B"] and "raw" not in rings["items"][0]
    ring_a = next(i for i in rings["items"] if i["name"] == "Ring A")
    detail = api.stash_item(ring_a["id"])
    assert [e["name"] for e in detail["equipped"]] == ["Test Band"]  # what is worn in the ring slots
    archived = api.stash_set_status(ring_a["id"], "archived", "sold")
    assert archived["status"] == "archived"
    assert api.stash_list(scope_id)["total"] == 2
    assert api.stash_undo(scope_id)["undone"] == "archive"
    assert api.stash_list(scope_id)["total"] == 3
    ids = [i["id"] for i in api.stash_list(scope_id)["items"]]
    batch = api.stash_delete(scope_id, ids[:2])
    assert batch["deleted"] == 2 and api.stash_list(scope_id)["total"] == 1
    assert api.stash_undo_many(scope_id, batch["event_ids"])["undone"] == 2
    assert api.stash_list(scope_id)["total"] == 3
    api.stash_set_status(ids[0], "archived", "sold")  # archived by an older version of the app
    assert api.stash_delete_archived(scope_id)["deleted"] == 1
    assert api.stash_overview()["scope"]["counts"]["archived"] == 0
    # Problems come back as data for the page, not exceptions.
    assert "error" in api.stash_item(999999)
    assert "error" in api.stash_set_status(ring_a["id"], "archived", "lost in a fire")
    assert "error" in api.stash_add("just some chat text", scope_id)


def test_stash_groups_page_and_select_the_same_filtered_items(shop):
    api, scope_id, _ = shop
    ring_ids = [api.stash_add(ring(f"Sell Ring {i}", 10 + i), scope_id, "Sell")["item_id"] for i in range(15)]
    waystone = (FIX / "waystone_magic.txt").read_text(encoding="utf-8")
    map_id = api.stash_add(waystone, scope_id, "Sell")["item_id"]
    api.stash_set_status(ring_ids[0], "archived", "sold")

    filters = {"tab": "Sell"}
    listing = api.stash_groups(scope_id, filters)
    groups = {g["category"]: g for g in listing["groups"]}
    assert listing["total"] == 15
    assert set(groups) == {"jewellery", "waystone"}
    assert [i["id"] for i in groups["waystone"]["items"]] == [map_id]
    rings = groups["jewellery"]
    assert rings["total"] == 14 and [i["id"] for i in rings["items"]] == ring_ids[:2:-1]

    ring_filter = {**filters, "category": "jewellery"}
    rest = api.stash_list(scope_id, ring_filter, rings["next_cursor"])
    assert [i["id"] for i in rest["items"]] == ring_ids[2:0:-1]
    selected = api.stash_matching_ids(scope_id, ring_filter)
    assert sorted(selected) == ring_ids[1:]
    batch = api.stash_delete(scope_id, selected)
    assert batch["deleted"] == 14
    assert api.stash_groups(scope_id, filters)["groups"][0]["category"] == "waystone"
    assert api.stash_undo_many(scope_id, batch["event_ids"])["undone"] == 14
    assert api.stash_groups(scope_id, filters)["total"] == 15


def test_same_data_and_ranking_through_both_interfaces(shop):
    api, scope_id, _ = shop
    page = api.stash_list(scope_id)
    via_mcp = call("list_stash", limit=100)
    assert [i["id"] for i in page["items"]] == [i["id"] for i in via_mcp["items"]]
    assert page["revision"] == via_mcp["freshness"]["revision"]

    started = api.run_start("optimize", desktop_request())
    done = finish(api, started["run_id"])
    assert done["state"] == "done"
    # The same search asked by an AI assistant is the same run: same ranking, not computed twice.
    mcp = call("optimize_gear", objective="survival", min_resists={"fire": 20.0}, wait_seconds=30)
    assert mcp["run_id"] == started["run_id"] and mcp["reused"]
    assert [p["changes"] for p in mcp["result"]["proposals"]] == [p["changes"] for p in done["result"]["proposals"]]

    up_desktop = finish(api, api.run_start("upgrades", {"objective": "survival", "calc": {"config": {}}, "top": 15})["run_id"])
    up_mcp = call("find_upgrades", objective="survival", wait_seconds=30)
    assert up_mcp["run_id"] == up_desktop["run_id"]
    assert [u["name"] for u in up_mcp["result"]["upgrades"]] == [u["name"] for u in up_desktop["result"]["upgrades"]]


def test_stash_change_during_a_run_marks_it_stale(shop):
    api, scope_id, session_cls = shop
    session_cls.delay = 0.05
    started = api.run_start("optimize", desktop_request(objective="balanced"))
    time.sleep(0.2)
    assert api.stash_add(ring("Bought Ring", 60), scope_id)["status"] == "added"
    view = finish(api, started["run_id"])
    assert view["state"] == "done" and view["stale"] == ["the stash changed since this run"]
    assert call("get_run", run_id=started["run_id"])["stale"] == ["the stash changed since this run"]
    # Asking again starts a fresh run that sees the new ring.
    again = api.run_start("optimize", desktop_request(objective="balanced"))
    assert again["run_id"] != started["run_id"] and not again.get("reused")
    optimizer.wait(again["run_id"], 30)


def test_cancel_from_the_other_interface_keeps_finished_results(shop):
    api, scope_id, session_cls = shop
    first = finish(api, api.run_start("optimize", desktop_request())["run_id"])
    assert first["state"] == "done"
    for i in range(8):  # enough combinations to still be running when the cancel arrives
        api.stash_add(ring(f"Spare Ring {i}", 10 + i), scope_id)
    session_cls.delay = 0.05
    slow = api.run_start("optimize", desktop_request(objective="balanced", budget=3000))
    time.sleep(0.2)
    assert call("cancel_run", run_id=slow["run_id"])["cancel_sent"]
    assert finish(api, slow["run_id"])["state"] == "cancelled"
    kept = call("get_run", run_id=first["run_id"])
    assert kept["state"] == "done" and kept["result"]["proposals"]
    # And the other way round: a run started by the assistant, cancelled on the screen.
    mcp = call("optimize_gear", objective="dps", budget=3000, wait_seconds=0)
    assert mcp["state"] == "running"
    assert api.run_cancel(mcp["run_id"])["cancel_sent"]
    assert finish(api, mcp["run_id"])["state"] == "cancelled"


def test_worker_dying_fails_the_run_truthfully(shop):
    api, _, session_cls = shop
    session_cls.die_after = fakepob.FakeSession.calls + 2
    view = finish(api, api.run_start("optimize", desktop_request())["run_id"])
    assert view["state"] == "failed" and "worker stopped" in view["error"] and "result" not in view
    session_cls.die_after = None
    retry = finish(api, api.run_start("optimize", desktop_request())["run_id"])
    assert retry["state"] == "done" and retry["result"]["proposals"]


def test_calc_setup_starts_the_engine_once_per_save_and_options(shop, conn, monkeypatch):
    api, _, _ = shop
    monkeypatch.setattr(desktop, "_SETUP_CACHE", {})
    taken = []
    fake_acquire = evaluator.acquire

    def counting(pob_dir):
        taken.append(pob_dir)
        return fake_acquire(pob_dir)

    monkeypatch.setattr(evaluator, "acquire", counting)
    first = api.calc_setup()
    assert first["available"] and first["metrics"]
    assert api.calc_setup() == first and len(taken) == 1  # re-render after a window focus
    api.calc_setup({"config": {"resistancePenalty": 0}})
    assert len(taken) == 2
    character.import_source(conn, to_code(pob_xml(level=40)))  # a new PoB save
    api.calc_setup()
    assert len(taken) == 3


def test_without_path_of_building(conn, monkeypatch):
    monkeypatch.setattr(evaluator, "find_pob_dir", lambda conn: None)
    character.import_source(conn, str(FIX / "minimal_pob.xml"))
    api = desktop.Api()
    scope_id = api.stash_overview()["scope"]["scope_id"]
    added = api.stash_add(ring("Ring A", 40), scope_id)
    assert added["status"] == "added"
    assert api.engine_status()["available"] is False
    assert api.calc_setup()["available"] is False
    out = api.compare_item(added["item_id"], slot="Ring 2")
    sim = out["slots"][0]["simulation"]
    assert sim["status"] == "unavailable" and "changes" not in sim
    assert out["slots"][0]["raw"]["gained"] == ["+40 to maximum Life"]
    view = finish(api, api.run_start("optimize", desktop_request())["run_id"])
    assert view["state"] == "done" and view["result"]["status"] == "engine_unavailable"
    assert not view["result"].get("proposals")
    status = call("get_status")
    assert status["engine"]["available"] is False and status["stash"]["leagues"]
    assert status["pob_patch"]["state"] == "no_pob"
    assert api.settings()["pob_patch"]["state"] == "no_pob"
    assert api.overview(sync=False)["pob_patch"]["state"] == "no_pob"


def test_engine_check_is_shown_only_for_the_engine_it_checked(conn):
    report = {"engine_version": "pob-0.25.0-master+adapter-aaa", "timing_ms": {"median": 4.8},
              "checks": {"reference_main_pass": {"stats": 117, "pass": True}, "cancel": {"pass": True}}}
    rec = evaluator.record_verification(conn, report)
    assert rec["stats_matched"] == 117 and rec["checks"] == 2
    assert evaluator.verification(conn, "pob-0.25.0-master+adapter-aaa") == rec
    assert evaluator.verification(conn, "pob-0.26.0-master+adapter-aaa") is None  # PoB updated since
    assert evaluator.verification(conn, None) is None


@pytest.mark.skipif(sys.platform != "win32", reason="named mutexes are a Windows feature")
def test_second_launch_brings_the_open_window_forward(monkeypatch):
    name = f"Local\\poe2c-test-{os.getpid()}-{time.monotonic_ns()}"
    monkeypatch.setattr(desktop, "_instance_handle", None)
    assert desktop.claim_single_instance(name, find=lambda: None, focus=lambda h: None, wait=0) is True
    first = desktop._instance_handle
    focused = []
    # The mutex is held: a second launch focuses the window it finds and does not open another.
    assert desktop.claim_single_instance(name, find=lambda: 4242, focus=focused.append, wait=0) is False
    assert focused == [4242] and desktop._instance_handle == first
    # Held but no window yet (first one still starting): open anyway once the wait is over.
    assert desktop.claim_single_instance(name, find=lambda: None, focus=focused.append, wait=0) is True
    assert focused == [4242]



def test_every_bridge_call_of_the_main_screens_exists_on_the_api():
    from importlib import resources
    js = (resources.files("poe2c") / "ui" / "app.js").read_text(encoding="utf-8")
    names = set(re.findall(r'api\("(\w+)"', js))
    assert {"stash_delete", "stash_undo_many", "stash_delete_archived"} <= names
    assert sorted(n for n in names if not callable(getattr(desktop.Api, n, None))) == []
