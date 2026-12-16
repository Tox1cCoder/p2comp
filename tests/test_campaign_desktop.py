"""The campaign page's bridge (the real desktop.Api) and parity with the MCP tools on the same data."""

import json
import threading
import time

import pytest

import campaign_fixtures as cf
from poe2c import campaign_log, desktop
from test_campaign_mcp import WHO, assign_all, call, import_log, observe


@pytest.fixture
def api(conn, monkeypatch):
    cf.install(monkeypatch)
    yield desktop.Api()
    campaign_log.FOLLOWER.stop()


def ok(out):
    """A bridge result: no error, and serialisable for pywebview."""
    assert not (isinstance(out, dict) and out.get("error")), out  # follow status carries "error": None
    json.dumps(out)
    return out


def state(api, scope_id, oid):
    return ok(api.campaign_objective(scope_id, oid))["state"]


def test_full_flow_through_the_bridge(api, tmp_path):
    first = ok(api.campaign_overview())
    assert first["overview"] is None and first["need_scope"] and first["scopes"] == []
    sid = ok(api.campaign_set_scope("Hero", "Test League"))["id"]
    assert api.campaign_log_import() == {"error": "choose Client.txt first"}
    log = cf.write_log(tmp_path / "Client.txt", cf.one_session("Hero"))
    ok(api.campaign_log_set_path(str(log)))
    imported = ok(api.campaign_log_import())
    assert imported["new_events"] > 0
    sessions = ok(api.campaign_log_sessions())["items"]
    assert [s["status"] for s in sessions] == ["unassigned"]
    assigned = ok(api.campaign_log_assign(sid, [s["session_id"] for s in sessions]))
    assert assigned["action_id"]
    assert ok(api.campaign_log_sessions({"status": "assigned"}))["total"] == 1
    assert state(api, sid, "a1.boss.count_geonor") == "detected"

    rec = ok(api.campaign_record(sid, [{"objective_id": "a1.quest.book", "kind": "completed"}]))
    assert rec["evidence_ids"]
    assert state(api, sid, "a1.quest.book") == "reward_pending"
    fix = ok(api.campaign_correct(sid, "a1.quest.book", "reward_claimed", reward_id="a1.reward.book"))
    assert state(api, sid, "a1.quest.book") == "reward_claimed"
    kinds = [a["kind"] for a in ok(api.campaign_actions(sid))]
    assert {"assign_session", "record", "correct"} <= set(kinds)
    ok(api.campaign_undo(sid, fix["action_id"]))
    assert state(api, sid, "a1.quest.book") == "reward_pending"
    detail = ok(api.campaign_objective(sid, "a1.quest.book"))
    assert any(e["revoked_at"] for e in detail["evidence"])

    act = ok(api.campaign_act(sid, 1, {"categories": ["side_quest"]}))
    assert {o["id"] for o in act["objectives"]} == {"a1.quest.book", "a1.quest.choice"}
    assert ok(api.campaign_missed(sid))["items"]
    assert any(r["reward_id"] == "a1.reward.book" for r in ok(api.campaign_rewards(sid))["items"])
    assert [b["outcome"] for b in ok(api.campaign_battles(sid))["items"]] == ["area_loaded_outcome_unknown"]
    assert [t["id"] for t in ok(api.campaign_troops(sid))["items"]] == ["conq.faridun_gates"]
    timeline = ok(api.campaign_timeline(sid, {"sources": ["log"]}))
    assert timeline["items"] and {t["source"] for t in timeline["items"]} == {"log"}
    ov = ok(api.campaign_overview(sid))
    assert ov["overview"]["scope"]["id"] == sid and ov["catalog"]["patch"] == "9.9"


def test_errors_come_back_as_dicts(api):
    sid = ok(api.campaign_set_scope("Hero", "Test League"))["id"]
    bad = [
        api.campaign_set_scope(" ", "Test League"),
        api.campaign_set_scope("Hero", "Test League", "0.0"),
        api.campaign_act(999, 1),
        api.campaign_act(sid, 7),
        api.campaign_objective(sid, "nope"),
        api.campaign_record(sid, [{"objective_id": "nope", "kind": "victory"}]),
        api.campaign_record(sid, [{"objective_id": "a1.quest.book", "kind": "won"}]),
        api.campaign_record(sid, []),
        api.campaign_correct(sid, "a1.quest.book", "maybe"),
        api.campaign_missed(sid, cursor="-1"),
        api.campaign_log_set_path(""),
        api.campaign_log_assign(sid, []),
        api.campaign_follow(True),  # no Client.txt chosen yet
    ]
    for out in bad:
        assert isinstance(out, dict) and out.get("error"), out
    assert ok(api.campaign_actions(sid)) == []


def test_follow_starts_and_stops_cleanly(api, tmp_path):
    ok(api.campaign_set_scope("Hero", "Test League"))
    log = cf.write_log(tmp_path / "Client.txt", cf.one_session("Hero"))
    ok(api.campaign_log_set_path(str(log)))
    started = ok(api.campaign_follow(True))
    assert started["running"]
    deadline = time.monotonic() + 10
    while campaign_log.FOLLOWER.status()["last_import_at"] is None and time.monotonic() < deadline:
        time.sleep(0.05)
    assert campaign_log.FOLLOWER.status()["last_import_at"], "the follower never imported"
    stopped = ok(api.campaign_follow(False))
    assert stopped["running"] is False
    assert not any(t.name == "poe2c-campaign-log" and t.is_alive() for t in threading.enumerate())
    assert ok(api.campaign_log_sessions())["total"] == 1


# ---------------------------------------------------------------- parity with MCP


def _recs(items):
    return [(r["objective_id"], r["kind"], r["reason_code"], r.get("confirmed_gap")) for r in items]


def test_desktop_and_mcp_agree(api, conn, tmp_path):
    scope, _ = import_log(conn, tmp_path)
    assign_all(conn, scope)
    observe(conn, scope)
    sid = scope["id"]

    desk = ok(api.campaign_overview(sid))["overview"]
    mcp = call("get_campaign_progress", **WHO)
    assert desk["scope"]["id"] == mcp["scope"]["id"] == sid
    for key in ("current", "coverage", "acts", "rewards", "unknown_ids", "character_level"):
        assert desk[key] == mcp[key], key
    assert _recs(desk["next_actions"]) == _recs(mcp["next_actions"])
    assert _recs(desk["missing_rewards"]) == _recs(mcp["missing_rewards"])
    assert [(o["id"], o["state"]) for o in desk["review"]] == [(o["id"], o["state"]) for o in mcp["review"]]

    d_missed = ok(api.campaign_missed(sid, limit=100))
    m_missed = call("find_missed_content", **WHO, limit=100)
    assert d_missed["total"] == m_missed["total"] > 0
    assert _recs(d_missed["items"]) == _recs(m_missed["items"])
    assert [i["state"] for i in d_missed["items"]] == [i["state"] for i in m_missed["items"]]

    d_rewards = ok(api.campaign_rewards(sid, limit=100))
    m_rewards = call("get_missing_rewards", **WHO, limit=100)
    assert d_rewards["totals"] == m_rewards["totals"] and d_rewards["total"] == m_rewards["total"]
    def rows(items):
        return [(r["reward_id"], r["objective_id"], r["state"], r["confirmed_gap"]) for r in items]
    assert rows(d_rewards["items"]) == rows(m_rewards["items"])

    d_act = ok(api.campaign_act(sid, 1))
    m_act = call("get_act_progress", act=1, **WHO, limit=100)
    assert d_act["act"] == m_act["act"]
    assert [(o["id"], o["state"]) for o in d_act["objectives"]] == [(o["id"], o["state"]) for o in m_act["items"]]
