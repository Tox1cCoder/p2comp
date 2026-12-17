"""MCP tools and the desktop bridge share the battlefield service: same ids, reasons and quantities."""

import asyncio
import json

from mcp import Client

from poe2c import army, battlefield, desktop, mcp_server
from test_battlefield import FOREST, conditions, required_case
from test_campaign_mcp import call

TOOLS = {"get_army", "get_battlefield", "recommend_army_changes"}
WHO = {"character": "Hero", "league": "Test League"}


def ok(out):
    assert not (isinstance(out, dict) and out.get("error")), out
    json.dumps(out)
    return out


def _plan_key(res):
    plan = res["plan"]
    return {k: [(c["stack_id"], c["quantity"], c["power"], c["reason"]) for c in plan[k]]
            for k in ("keep", "bring_in", "send_back")} | {"after": plan["power_after"], "status": res["status"],
                                                           "needs": res["needs"], "blockers": res["blockers"]}


def test_tools_are_listed_read_only():
    async def go():
        async with Client(mcp_server.server) as c:
            return {t.name: t for t in (await c.list_tools()).tools}
    tools = asyncio.run(go())
    assert TOOLS <= set(tools)
    for name in TOOLS:
        assert tools[name].annotations.read_only_hint is True, name
        assert tools[name].description


def test_mcp_and_desktop_give_the_same_recommendation(conn):
    sid, a = required_case(conn)
    prep = battlefield.save_prep(conn, sid, conditions(a["roster"]["id"]))
    stored = conn.execute("SELECT count(*) FROM battle_recommendations").fetchone()[0]
    by_mcp = ok(call("recommend_army_changes", **WHO, objective_id=FOREST))
    assert conn.execute("SELECT count(*) FROM battle_recommendations").fetchone()[0] == stored  # MCP never saves
    by_ui = ok(desktop.Api().battle_recommend(prep["id"], None, "t1"))
    assert by_ui["id"] and conn.execute("SELECT count(*) FROM battle_recommendations").fetchone()[0] == stored + 1
    assert _plan_key(by_mcp) == _plan_key(by_ui)
    assert by_mcp["basis"] == by_ui["basis"]
    assert [c["stack_id"] for c in by_mcp["plan"]["bring_in"]] == ["C"]


def test_mcp_reads_army_and_battlefield(conn):
    sid, a = required_case(conn)
    prep = battlefield.save_prep(conn, sid, conditions(a["roster"]["id"]))
    got = ok(call("get_army", **WHO))
    assert got == json.loads(json.dumps(army.get_army(conn, sid)))
    listing = ok(call("get_battlefield", **WHO, act=2))
    assert [x["act"] for x in listing["acts"]] == [2] and len(listing["acts"][0]["battles"]) == 5
    one = ok(call("get_battlefield", **WHO, objective_id=FOREST))
    assert one["preparation"]["id"] == prep["id"] and one["battle"]["catalog_power"] == 42
    same = ok(desktop.Api().battle_view(sid, FOREST))
    assert one["preparation"] == same["preparation"] and one["battle"] == same["battle"]


def test_mcp_errors_are_data(conn):
    required_case(conn)
    assert "error" in call("recommend_army_changes", **WHO)
    assert "no preparation" in call("recommend_army_changes", **WHO, objective_id=FOREST)["error"]
    assert "error" in call("get_army", character="Nobody", league="Nowhere")


def test_desktop_bridge_flow(conn):
    api = desktop.Api()
    sid = ok(api.campaign_set_scope("Hero", "Test League"))["id"]
    ov = ok(api.battle_overview(sid))
    assert ov["battles"]["scope"]["id"] == sid and len(ov["troops"]) == 77 and ov["army"]["roster"] is None
    saved = ok(api.battle_save_army(sid, {"capacity": 2, "reserve_complete": True, "stacks": [
        {"stack_id": "A", "compartment": "army", "troop_key": "azak_shaman", "quantity": 19, "unit_power": 7,
         "stack_power": 133, "power_source": "tooltip"}]}))
    assert saved["totals"]["army"]["power_verified"] == 133
    conflict = api.battle_save_army(sid, {"roster_id": saved["roster"]["id"], "base_revision": 0, "stacks": []})
    assert conflict["kind"] == "RevisionConflict"
    tip = ok(api.battle_tooltip(sid, {"name": "Azak Shaman", "quantity": 19, "unit_power": 7, "stack_power": 138}))
    assert tip["check"]["ok"] is False and tip["matches"][0]["stack_id"] == "A"
    prep = ok(api.battle_save_prep(sid, {"objective_id": FOREST, "required_power": 100,
                                         "roster_id": saved["roster"]["id"]}))
    res = ok(api.battle_recommend(prep["id"], None, None))
    assert res["status"] == "draft" and res["plan"]["changes"] == 0
    assert ok(api.battle_cancel("unknown")) == {"cancelled": False}
    assert api.battle_view(sid, None, None, None)["error"]
    assert api.battle_save_prep(sid, {"objective_id": "nope"})["error"]
    assert api.battle_overview("not a number")["error"]


def test_cancel_reaches_a_running_job():
    event = battlefield.start_job("job1")
    assert battlefield.cancel_job("job1") and event.is_set()
    battlefield.end_job("job1")
    assert battlefield.cancel_job("job1") is False
