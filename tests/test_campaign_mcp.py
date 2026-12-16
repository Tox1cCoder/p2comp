"""The campaign MCP tools, called through an in-process MCP client on the tiny synthetic catalog."""

import asyncio
import json

import pytest
from mcp import Client

import campaign_fixtures as cf
from poe2c import campaign, campaign_log, mcp_server

TOOLS = {"get_campaign_progress", "get_act_progress", "find_missed_content", "get_missing_rewards",
         "get_boss_progress", "get_quest_progress", "get_battle_history", "get_missing_troop_unlocks",
         "get_progress_timeline", "recommend_next_actions"}
WHO = {"character": "Hero", "league": "Test League"}
OVERVIEW_KEYS = {"scope", "catalog", "current", "coverage", "acts", "rewards", "missing_rewards", "next_actions",
                 "review", "unknown_ids", "character_level", "pob", "freshness"}
CAMPAIGN_TABLES = ("campaign_scopes", "campaign_actions", "campaign_evidence", "campaign_log_files",
                   "campaign_log_sessions", "campaign_log_events", "meta")
RAW_TEXT = ("seed", "Spammer", "123456", "Generating", "INFO Client", "DEBUG Client")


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


def import_log(conn, tmp_path):
    """Hero's scope and one imported (not yet assigned) play session."""
    scope = campaign.set_scope(conn, "Hero", "Test League")
    log = cf.write_log(tmp_path / "Client.txt", cf.one_session("Hero"))
    res = campaign_log.import_file(conn, log)
    assert "error" not in res and res["new_events"] > 0, res
    return scope, log


def assign_all(conn, scope):
    ids = [s["session_id"] for s in campaign_log.list_sessions(conn)["items"]]
    assert ids
    campaign.assign_sessions(conn, scope["id"], ids)


def observe(conn, scope):
    """The player's observations on top of the log: a quest done, a battle won, a correction, act 2."""
    campaign.record(conn, scope["id"], [{"objective_id": "a1.quest.book", "kind": "completed"}])
    campaign.record(conn, scope["id"], [{"objective_id": "conq.faridun_gates", "kind": "victory"}],
                    source="screenshot")
    campaign.correct(conn, scope["id"], "a1.quest.reach_town", "completed")
    campaign.set_current_act(conn, scope["id"], 2)


@pytest.fixture
def imported(conn, monkeypatch, tmp_path):
    cf.install(monkeypatch)
    scope, _ = import_log(conn, tmp_path)
    return conn, scope


@pytest.fixture
def logged(imported):
    conn, scope = imported
    assign_all(conn, scope)
    return conn, scope


@pytest.fixture
def seeded(logged):
    conn, scope = logged
    observe(conn, scope)
    return conn, scope


def ids(result):
    return [i.get("id") or i.get("objective_id") for i in result["items"]]


def snapshot(conn):
    return {t: [tuple(r) for r in conn.execute(f"SELECT * FROM {t} ORDER BY 1")] for t in CAMPAIGN_TABLES}


# ---------------------------------------------------------------- listing


def test_tools_are_listed_and_read_only():
    async def go():
        async with Client(mcp_server.server) as c:
            return {t.name: t for t in (await c.list_tools()).tools}
    tools = asyncio.run(go())
    assert TOOLS <= set(tools)
    for name in TOOLS:
        t = tools[name]
        assert t.annotations.read_only_hint and t.annotations.open_world_hint is False, name
        assert "Args:" in t.description, name
        assert {"character", "league", "patch"} <= set(t.input_schema["properties"]), name


# ---------------------------------------------------------------- evidence rules through MCP


def test_area_only_evidence_is_never_reported_done(logged):
    done = campaign.DONE_STATES
    bosses = call("get_boss_progress", **WHO)
    states = {i["id"]: i["state"] for i in bosses["items"]}
    assert states["a1.boss.count_geonor"] == "detected"
    assert not done & set(states.values())
    quests = call("get_quest_progress", **WHO)
    assert not done & {i["state"] for i in quests["items"]}
    progress = call("get_campaign_progress", **WHO)
    for act in progress["acts"]:
        assert not any(act["counts"].get(s) for s in done), act
    assert all(not t.get("claimed") for t in (progress["rewards"] or {}).values())
    assert progress["character_level"] == 2  # level-up line, not the area level
    rewards = call("get_missing_rewards", **WHO)
    assert all(r["state"] == "unknown" and not r["confirmed_gap"] for r in rewards["items"])
    battles = call("get_battle_history", **WHO)
    assert [b["outcome"] for b in battles["items"]] == ["area_loaded_outcome_unknown"]
    timeline = call("get_progress_timeline", **WHO, limit=100)
    assert {i["kind"] for i in timeline["items"]} <= {"area_seen", "character_level"}
    assert all(i["id"].startswith("log:") for i in timeline["items"])


# ---------------------------------------------------------------- happy paths


def test_campaign_progress_overview(seeded):
    out = call("get_campaign_progress", **WHO)
    assert OVERVIEW_KEYS <= set(out)
    assert out["scope"]["character"] == "Hero" and out["catalog"]["patch"] == "9.9"
    assert all("denominator" in a for a in out["acts"])
    fresh = out["freshness"]
    assert fresh["evidence"]["log_events"] > 0 and fresh["evidence"]["observations"] >= 3
    assert fresh["coverage_complete"] is False
    assert all("reason_code" in r for r in out["next_actions"])
    # the default scope (nothing given) is the latest tracked one
    assert call("get_campaign_progress")["scope"]["id"] == out["scope"]["id"]
    # reading against a named patch changes nothing in the scope
    assert call("get_campaign_progress", **WHO, patch="9.9")["catalog"]["patch"] == "9.9"


def test_act_quest_and_boss_views(seeded):
    act1 = call("get_act_progress", act=1, **WHO)
    assert act1["act"]["act"] == 1 and act1["total"] == 4 and "freshness" in act1
    assert set(ids(act1)) == {"a1.quest.reach_town", "a1.boss.count_geonor", "a1.quest.book", "a1.quest.choice"}
    pending = call("get_act_progress", act=1, states=["reward_pending"], **WHO)
    assert ids(pending) == ["a1.quest.book"]
    side = call("get_act_progress", act=1, categories=["side_quest"], mandatory=False, **WHO)
    assert set(ids(side)) == {"a1.quest.book", "a1.quest.choice"}
    quests = {i["id"]: i for i in call("get_quest_progress", **WHO)["items"]}
    assert quests["a1.quest.book"]["state"] == "reward_pending"
    assert quests["a1.quest.reach_town"]["state"] == "completed"
    assert {i["category"] for i in quests.values()} <= {"story_quest", "side_quest"}
    bosses = call("get_boss_progress", categories=["boss"], **WHO)
    assert set(ids(bosses)) == {"a1.boss.count_geonor", "a2.boss.jamanra"}
    assert ids(call("get_boss_progress", act=2, **WHO)) == ["a2.boss.jamanra"]


def test_missed_content_and_rewards(seeded):
    missed = call("find_missed_content", **WHO, limit=100)
    assert "freshness" in missed and missed["items"]
    for item in missed["items"]:
        assert isinstance(item["confirmed_gap"], bool) and item["reason_code"] and item["reason"]
    book = [i for i in missed["items"] if i["objective_id"] == "a1.quest.book"]
    assert book and book[0]["kind"] == "claim_reward" and book[0]["state"] == "reward_pending"
    no_checks = call("find_missed_content", **WHO, include_checks=False, limit=100)
    assert all(i["kind"] != "check_reward" for i in no_checks["items"])
    assert all(i["act"] == 1 for i in call("find_missed_content", **WHO, act=1)["items"])
    rewards = call("get_missing_rewards", **WHO, limit=100)
    by_id = {r["reward_id"]: r for r in rewards["items"]}
    assert by_id["a1.reward.book"]["state"] == "pending" and not by_id["a1.reward.book"]["confirmed_gap"]
    assert rewards["totals"]["passive_points"]["pending"] == 1 and "freshness" in rewards
    spirit = call("get_missing_rewards", **WHO, reward_type="spirit")
    assert [r["reward_id"] for r in spirit["items"]] == ["a2.reward.spirit"]


def test_battles_troops_timeline_and_recommendations(seeded):
    battles = call("get_battle_history", **WHO)
    assert sorted(b["outcome"] for b in battles["items"]) == ["area_loaded_outcome_unknown", "victory"]
    assert battles["missions"]["conq.faridun_gates"]["victories"] == 1
    assert all(b["evidence_id"] for b in battles["items"])
    assert not any("formation" in k or "army" in k for b in battles["items"] for k in b)
    troops = call("get_missing_troop_unlocks", **WHO)
    assert ids(troops) == ["conq.faridun_gates"] and troops["items"][0]["troop_unlocks"] == ["Azak Shaman"]
    manual = call("get_progress_timeline", **WHO, sources=["manual"], limit=100)
    assert manual["items"] and {i["source"] for i in manual["items"]} == {"manual"}
    wins = call("get_progress_timeline", **WHO, kinds=["victory"])
    assert [(i["objective_id"], i["source"]) for i in wins["items"]] == [("conq.faridun_gates", "screenshot")]
    assert all(i["act"] == 2 for i in call("get_progress_timeline", **WHO, act=2, limit=100)["items"])
    recs = call("recommend_next_actions", **WHO, limit=3)
    assert 0 < len(recs["items"]) <= 3 and "freshness" in recs
    assert all(r["reason_code"] and r["kind"] for r in recs["items"])


def test_pagination_round_trip(seeded):
    full = call("get_progress_timeline", **WHO, limit=100)
    assert full["total"] > 2 and full["next_cursor"] is None
    seen, cursor = [], None
    while True:
        page = call("get_progress_timeline", **WHO, limit=2, **({"cursor": cursor} if cursor else {}))
        assert len(page["items"]) <= 2 and page["total"] == full["total"]
        seen += [i["id"] for i in page["items"]]
        cursor = page["next_cursor"]
        if cursor is None:
            break
    assert seen == [i["id"] for i in full["items"]]
    first = call("get_act_progress", act=1, **WHO, limit=3)
    rest = call("get_act_progress", act=1, **WHO, limit=3, cursor=first["next_cursor"])
    assert first["next_cursor"] == "3" and rest["next_cursor"] is None
    assert len(set(ids(first)) | set(ids(rest))) == 4


# ---------------------------------------------------------------- errors


@pytest.mark.parametrize("tool, args, says", [
    ("get_campaign_progress", {"character": "Nobody", "league": "Test League"}, "Nobody"),
    ("get_campaign_progress", {"character": "Hero", "league": "Other League"}, "Other League"),
    ("get_campaign_progress", {**WHO, "patch": "0.0"}, "0.0"),
    ("get_act_progress", {**WHO, "act": 7}, "7"),
    ("get_act_progress", {**WHO, "act": 1, "states": ["done"]}, "reward_pending"),
    ("find_missed_content", {**WHO, "categories": ["dragons"]}, "story_quest"),
    ("get_boss_progress", {**WHO, "categories": ["side_quest"]}, "optional_encounter"),
    ("get_quest_progress", {**WHO, "cursor": "abc"}, "cursor"),
    ("get_quest_progress", {**WHO, "cursor": "-1"}, "cursor"),
    ("get_missing_rewards", {**WHO, "reward_type": "gold"}, "passive_points"),
    ("get_progress_timeline", {**WHO, "kinds": ["won"]}, "victory"),
    ("get_progress_timeline", {**WHO, "sources": ["chat"]}, "screenshot"),
    ("recommend_next_actions", {"character": "Nobody", "league": "Test League"}, "Nobody"),
])
def test_errors_come_back_as_data(seeded, tool, args, says):
    out = call(tool, **args)
    assert set(out) == {"error"} and says in out["error"], out


# ---------------------------------------------------------------- status, legacy, no raw text, no writes


def test_status_has_campaign_with_unassigned_sessions(imported):
    st = call("get_status")["campaign"]
    assert st["catalog"]["patch"] == "9.9" and st["catalog"]["catalog_version"] == "test-1"
    assert [s["character"] for s in st["scopes"]] == ["Hero"]
    assert st["log"]["sessions"]["unassigned"] == 1 and st["log"]["events"] > 0
    assert st["log"]["follow"]["running"] is False


def test_legacy_database_without_campaign_tables(conn, monkeypatch):
    cf.install(monkeypatch)
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert not any(t.startswith("campaign_") for t in tables)
    st = call("get_status")
    assert st["campaign"]["scopes"] == [] and st["campaign"]["log"]["sessions"]["unassigned"] == 0
    assert "builds" in st and "stash" in st
    out = call("get_campaign_progress")
    assert set(out) == {"error"} and "character" in out["error"]
    for tool in TOOLS - {"get_act_progress"}:
        assert "error" in call(tool), tool
    assert "error" in call("get_act_progress", act=1)


def test_tools_do_not_write_and_never_return_raw_text(seeded):
    conn, _ = seeded
    with conn:  # an old timestamp, so any write that touches the scope shows even within the same second
        conn.execute("UPDATE campaign_scopes SET updated_at='2000-01-01T00:00:00+00:00'")
    before = snapshot(conn)
    outputs = [call("get_status")]
    for tool in sorted(TOOLS - {"get_act_progress"}):
        outputs.append(call(tool, **WHO))
        outputs.append(call(tool))
    outputs += [call("get_act_progress", act=a, **WHO) for a in (1, 2)]
    outputs += [call("get_progress_timeline", **WHO, limit=100), call("find_missed_content", **WHO, limit=100)]
    outputs.append(call("get_campaign_progress", **WHO, patch="9.9"))
    assert not any("error" in o for o in outputs)
    assert snapshot(conn) == before
    dump = json.dumps(outputs)
    for raw in RAW_TEXT:
        assert raw not in dump, raw
