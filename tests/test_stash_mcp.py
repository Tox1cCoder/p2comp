"""The stash and optimiser MCP tools, called through an in-process MCP client (fake PoB engine)."""

import asyncio
import json
from pathlib import Path

import pytest
from mcp import Client

import fakepob
from poe2c import character, mcp_server, stash

FIX = Path(__file__).resolve().parent / "fixtures" / "stash"
NEW_TOOLS = {"list_stash", "get_stash_item", "evaluate_loot", "compare_item", "find_upgrades", "optimize_gear",
             "get_run", "cancel_run", "compare_builds", "appraise_item", "crafting_reference"}


def call(name: str, **args):
    async def go():
        async with Client(mcp_server.server) as c:
            r = await c.call_tool(name, args)
            assert not r.is_error, r.content
            if r.structured_content is not None:
                sc = r.structured_content
                return sc["result"] if set(sc) == {"result"} else sc
            return json.loads(r.content[0].text)
    return asyncio.run(go())


def ring(name: str, life: int, level: int = 1) -> str:
    return (f"Item Class: Rings\nRarity: Rare\n{name}\nRuby Ring\n--------\nRequires: Level {level}\n--------\n"
            f"Item Level: 40\n--------\n+{life} to maximum Life")


@pytest.fixture
def env(conn, monkeypatch, tmp_path):
    fakepob.install(monkeypatch, tmp_path)
    character.import_source(conn, str(FIX / "minimal_pob.xml"))
    scope = stash.get_scope(conn)
    for text in (ring("Ring A", 40), ring("Ring B", 25), ring("Late Ring", 90, level=60)):
        assert stash.add_text(conn, text, scope_id=scope["id"])["status"] == "added"
    assert stash.add_text(conn, (FIX / "quiver_rare.txt").read_text(encoding="utf-8"), scope_id=scope["id"])["status"] == "added"
    return conn, scope


def test_tools_are_listed():
    async def go():
        async with Client(mcp_server.server) as c:
            return {t.name: t for t in (await c.list_tools()).tools}
    tools = asyncio.run(go())
    assert NEW_TOOLS <= set(tools)
    for name in ("list_stash", "get_stash_item", "evaluate_loot", "compare_item", "get_run", "appraise_item",
                 "crafting_reference"):
        assert tools[name].annotations.read_only_hint, name


def test_list_and_get_stash(env):
    first = call("list_stash", limit=2)
    assert first["total"] == 4 and len(first["items"]) == 2 and first["next_cursor"]
    assert first["freshness"]["revision"] == 4 and "raw" not in first["items"][0]
    rest = call("list_stash", cursor=first["next_cursor"], limit=10)
    assert len(rest["items"]) == 2 and rest["next_cursor"] is None
    rings = call("list_stash", slot="Ring 1", max_level=30)
    assert sorted(i["name"] for i in rings["items"]) == ["Ring A", "Ring B"]
    item = call("get_stash_item", item_id=rings["items"][0]["id"])
    assert "raw" not in item and item["mods"]
    assert "market" in item  # tiers when PoB's data files are there, else why not
    assert "raw" in call("get_stash_item", item_id=rings["items"][0]["id"], include_raw=True)
    assert "error" in call("list_stash", league="No Such League")


def test_evaluate_loot_does_not_store(env):
    conn, scope = env
    before = stash.list_items(conn, scope["id"])["total"]
    out = call("evaluate_loot", text=ring("Looted", 70))
    assert out["stored_in_stash"] is False and out["wearable_now"]
    r2 = next(s for s in out["slots"] if s["slot"] == "Ring 2")
    assert r2["simulation"]["status"] == "verified" and r2["simulation"]["changes"]["life"]["change"] == 70
    assert r2["raw_modifiers"]["gained"] == ["+70 to maximum Life"]
    assert "verdict" in out["market"] or "error" in out["market"]
    later = call("evaluate_loot", text=ring("Later", 70, level=60))
    assert later["wearable_now"] is False and "keep for later" in later["note"]
    assert stash.list_items(conn, scope["id"])["total"] == before


def test_compare_item(env):
    conn, scope = env
    rid = stash.list_items(conn, scope["id"], {"q": "Ring A"})["items"][0]["id"]
    out = call("compare_item", item_id=rid, slot="Ring 2")
    assert [s["slot"] for s in out["slots"]] == ["Ring 2"] and out["stored_in_stash"]
    assert out["slots"][0]["simulation"]["source"] == "Path of Building calculation"


def test_find_upgrades_and_optimize(env):
    up = call("find_upgrades", objective="survival", wait_seconds=30)
    assert up["state"] == "done"
    res = up["result"]
    assert [u["name"] for u in res["upgrades"]][:1] == ["Ring A"]
    assert [x["name"] for x in res["left_out"]["for_later_levels"]] == ["Late Ring"]
    opt = call("optimize_gear", objective="survival", min_resists={"fire": 20}, wait_seconds=30)
    assert opt["state"] == "done" and opt["result"]["claim"] == "optimal_in_space"
    best = opt["result"]["proposals"][0]
    # Test Band (25% fire) must stay: both new rings cannot be worn while keeping fire >= 20.
    assert {c["slot"] for c in best["changes"]} == {"Ring 2"} and best["changes"][0]["name"] == "Ring A"
    again = call("get_run", run_id=opt["run_id"])
    assert again["result"]["proposals"][0]["changes"] == best["changes"]
    assert call("cancel_run", run_id=opt["run_id"])["state"] == "done"
    bad = call("optimize_gear", min_resists={"water": 10})
    assert "error" in bad
    assert "error" in call("get_run", run_id=999999)


def test_status_and_compare_builds(env, tmp_path):
    conn, _ = env
    status = call("get_status")
    assert status["stash"]["leagues"][0]["counts"]["available"] == 4
    assert status["engine"]["available"] and "runs" in status["optimizer"]
    other = (FIX / "minimal_pob.xml").read_text(encoding="utf-8").replace("Test Band", "Other Band")
    p = tmp_path / "other.xml"
    p.write_text(other, encoding="utf-8")
    second = character.import_source(conn, str(p))["snapshot_id"]
    first = min(r["id"] for r in call("get_character_history", all_characters=True))
    out = call("compare_builds", snapshot_ids=[first, second], character_snapshot_id=first, objective="survival",
               wait_seconds=40)
    assert out["state"] == "done"
    res = out["result"]
    assert res["comparable"] and len(res["builds"]) == 2
    assert res["builds"][1]["build_items_not_owned"][0]["name"] == "Other Band"
