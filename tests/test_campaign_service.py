"""Cross-module acceptance of the campaign service: log import -> session assignment -> evidence -> views.

Uses the tiny synthetic catalog (campaign_fixtures) so results do not move with the shipped catalog.
"""

import pytest

import campaign_fixtures as cf
from poe2c import campaign, campaign_db, campaign_log, db


@pytest.fixture
def cat(monkeypatch):
    return cf.install(monkeypatch)


@pytest.fixture
def hero(conn, cat, tmp_path):
    scope = campaign.set_scope(conn, "Hero", "Test League")
    log = cf.write_log(tmp_path / "Client.txt", cf.one_session("Hero"))
    res = campaign_log.import_file(conn, log)
    assert "error" not in res, res
    sessions = campaign_log.list_sessions(conn)["items"]
    return conn, scope, log, sessions


def _state(conn, scope_id, oid):
    return campaign.evaluate(conn, scope_id).result["objectives"][oid]["state"]


# ---------------------------------------------------------------- schema

def test_clean_and_legacy_databases(tmp_path):
    legacy = tmp_path / "legacy.db"
    c = db.connect(legacy)  # core schema only, as before this feature
    with c:
        c.execute("INSERT INTO builds(title, content_hash, imported_at) VALUES('Old guide', 'h', 'now')")
    c.close()
    for _ in range(2):  # opening twice changes nothing
        c = db.connect(legacy)
        campaign_db.ensure(c)
        assert c.execute("SELECT count(*) FROM builds").fetchone()[0] == 1
        assert c.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
        assert db.get_meta(c, campaign_db.META_KEY) == str(campaign_db.VERSION)
        c.close()


def test_ensure_refuses_inside_a_transaction(tmp_path):
    c = db.connect(tmp_path / "x.db")
    c.execute("BEGIN")
    c.execute("INSERT INTO meta(key, value) VALUES('k', 'v')")
    with pytest.raises(RuntimeError):
        campaign_db.ensure(c)
    c.rollback()
    c.close()


# ---------------------------------------------------------------- scopes

def test_scope_needs_character_and_league(conn, cat):
    with pytest.raises(LookupError):
        campaign.get_scope(conn)
    with pytest.raises(campaign.CampaignError):
        campaign.set_scope(conn, " ", "League")
    with pytest.raises(campaign.CampaignError):
        campaign.set_scope(conn, "Hero", "League", patch="0.0-unknown")
    s = campaign.set_scope(conn, "Hero", "League")
    assert s["patch"] == "9.9" and s["catalog_version"] == "test-1"
    assert campaign.get_scope(conn)["id"] == s["id"]  # the latest scope when nothing is configured


# ---------------------------------------------------------------- log evidence

def test_unassigned_log_proves_nothing(hero):
    conn, scope, _, sessions = hero
    assert sessions and all(s["status"] == "unassigned" for s in sessions)
    ov = campaign.overview(conn, scope["id"])
    assert ov["freshness"]["evidence"]["log_events"] == 0
    assert _state(conn, scope["id"], "a1.boss.count_geonor") != "detected"


def test_area_only_never_completes_boss_or_reward(hero):
    conn, scope, _, sessions = hero
    campaign.assign_sessions(conn, scope["id"], [s["session_id"] for s in sessions])
    ev = campaign.evaluate(conn, scope["id"])
    boss = ev.result["objectives"]["a1.boss.count_geonor"]
    assert boss["state"] == "detected"
    assert all(p["state"] not in campaign.DONE_STATES for p in ev.result["objectives"].values())
    assert all(r["state"] != "claimed" for r in ev.result["rewards"]["items"])
    assert ev.facts["character_level"] == 2  # from the level-up line, never the area level (12)
    # the chat line imitating an area event is ignored
    assert not any(e.get("area_id") == "G2_3" for e in ev.evidence)


def test_battle_history_area_load_is_outcome_unknown(hero):
    conn, scope, _, sessions = hero
    campaign.assign_sessions(conn, scope["id"], [s["session_id"] for s in sessions])
    hist = campaign.battle_history(conn, scope["id"])
    assert [i["outcome"] for i in hist["items"]] == ["area_loaded_outcome_unknown"]
    campaign.record(conn, scope["id"], [{"objective_id": "conq.faridun_gates", "kind": "defeat"}], source="screenshot")
    campaign.record(conn, scope["id"], [{"objective_id": "conq.faridun_gates", "kind": "victory"}], source="screenshot")
    campaign.record(conn, scope["id"], [{"objective_id": "conq.faridun_gates", "kind": "defeat"}], source="manual")
    hist = campaign.battle_history(conn, scope["id"])
    assert sorted(i["outcome"] for i in hist["items"]) == ["area_loaded_outcome_unknown", "defeat", "defeat", "victory"]
    att = hist["missions"]["conq.faridun_gates"]
    assert att["victories"] == 1 and att["defeats"] == 2
    # a later defeat does not erase the victory; the troop reward still needs a claim
    assert _state(conn, scope["id"], "conq.faridun_gates") in ("reward_pending", "completed")


def test_two_characters_stay_apart(conn, cat, tmp_path):
    a = campaign.set_scope(conn, "Hero", "League A")
    b = campaign.set_scope(conn, "Alt", "League B")
    lines = cf.one_session("Hero", "2026/12/14 20:00:00") + cf.one_session("Alt", "2026/12/15 10:00:00")
    campaign_log.import_file(conn, cf.write_log(tmp_path / "Client.txt", lines))
    s1, s2 = sorted(campaign_log.list_sessions(conn)["items"], key=lambda s: s["started_local"])
    campaign.assign_sessions(conn, a["id"], [s1["session_id"]])
    campaign.assign_sessions(conn, b["id"], [s2["session_id"]])
    assert campaign.evaluate(conn, a["id"]).facts["character_level"] == 2
    ev_b = campaign.evaluate(conn, b["id"])
    assert ev_b.facts["character_level"] == 2 and ev_b.facts["other_characters"] == []
    campaign.record(conn, a["id"], [{"objective_id": "a1.boss.count_geonor", "kind": "victory"}])
    assert _state(conn, a["id"], "a1.boss.count_geonor") == "completed"
    assert _state(conn, b["id"], "a1.boss.count_geonor") == "detected"


def test_reimport_and_undo_assignment(hero):
    conn, scope, log, sessions = hero
    again = campaign_log.import_file(conn, log)
    assert again["new_events"] == 0
    out = campaign.assign_sessions(conn, scope["id"], [s["session_id"] for s in sessions])
    assert _state(conn, scope["id"], "a1.boss.count_geonor") == "detected"
    campaign.undo(conn, scope["id"], out["action_id"])
    assert all(s["status"] == "unassigned" for s in campaign_log.list_sessions(conn)["items"])
    assert _state(conn, scope["id"], "a1.boss.count_geonor") != "detected"


# ---------------------------------------------------------------- observations, corrections, undo

def test_record_rejects_unknown_ids(conn, cat):
    s = campaign.set_scope(conn, "Hero", "League")
    for bad in ({"objective_id": "nope", "kind": "victory"}, {"objective_id": "a1.quest.book", "kind": "won"},
                {"reward_id": "nope", "kind": "reward_claimed"}):
        with pytest.raises(campaign.CampaignError):
            campaign.record(conn, s["id"], [bad])
    assert campaign.actions(conn, s["id"]) == []


def test_old_ids_are_mapped_after_a_catalog_change(conn, cat):
    s = campaign.set_scope(conn, "Hero", "League")
    out = campaign.record(conn, s["id"], [{"objective_id": "a1.quest.old_book", "kind": "completed"}])
    assert out["evidence_ids"]
    assert _state(conn, s["id"], "a1.quest.book") == "reward_pending"


def test_unknown_ids_in_stored_evidence_are_reported_not_counted(conn, cat):
    s = campaign.set_scope(conn, "Hero", "League")
    from poe2c import campaign_progress
    campaign_progress.record(conn, s["id"], [{"objective_id": "a9.removed", "kind": "completed"}], source="manual")
    ov = campaign.overview(conn, s["id"])
    assert "a9.removed" in ov["unknown_ids"]


def test_reward_flow_with_correction_and_undo(conn, cat):
    s = campaign.set_scope(conn, "Hero", "League")
    campaign.record(conn, s["id"], [{"objective_id": "a1.quest.book", "kind": "completed"}])
    assert _state(conn, s["id"], "a1.quest.book") == "reward_pending"
    rewards = campaign.missing_rewards(conn, s["id"])
    assert any(i["reward_id"] == "a1.reward.book" and i["state"] == "pending" for i in rewards["items"])
    fix = campaign.correct(conn, s["id"], "a1.quest.book", "reward_claimed", reward_id="a1.reward.book")
    assert _state(conn, s["id"], "a1.quest.book") == "reward_claimed"
    campaign.undo(conn, s["id"], fix["action_id"])
    assert _state(conn, s["id"], "a1.quest.book") == "reward_pending"
    detail = campaign.objective_detail(conn, s["id"], "a1.quest.book")
    assert any(e["revoked_at"] for e in detail["evidence"]) and any(not e["revoked_at"] for e in detail["evidence"])


def test_choice_rewards_are_not_double_counted(conn, cat):
    s = campaign.set_scope(conn, "Hero", "League")
    campaign.record(conn, s["id"], [{"objective_id": "a1.quest.choice", "kind": "reward_claimed",
                                     "reward_id": "a1.reward.cold_res"}])
    res = campaign.evaluate(conn, s["id"]).result
    items = {i["reward_id"]: i["state"] for i in res["rewards"]["items"]}
    assert items["a1.reward.cold_res"] == "claimed" and items["a1.reward.fire_res"] == "not_applicable"
    assert res["rewards"]["totals"]["resistance"]["claimed"] == 1


def test_confirmed_gap_versus_check(conn, cat):
    s = campaign.set_scope(conn, "Hero", "League")
    campaign.set_current_act(conn, s["id"], 2)
    missed = campaign.missed_content(conn, s["id"])
    book = [i for i in missed["items"] if i["objective_id"] == "a1.quest.book"]
    assert book and book[0]["kind"] == "check_reward" and not book[0]["confirmed_gap"]
    campaign.correct(conn, s["id"], "a1.quest.book", "not_completed")
    missed = campaign.missed_content(conn, s["id"])
    book = [i for i in missed["items"] if i["objective_id"] == "a1.quest.book"]
    assert book[0]["kind"] == "missing_reward" and book[0]["confirmed_gap"]
    assert _state(conn, s["id"], "a1.quest.book") == "confirmed_missing"


def test_incomplete_coverage_has_no_percentage(conn, cat):
    s = campaign.set_scope(conn, "Hero", "League")
    ov = campaign.overview(conn, s["id"])
    acts = {a["act"]: a for a in ov["acts"]}
    assert acts[1]["denominator"]["mode"] == "percent"
    assert acts[2]["denominator"]["mode"] == "counts"
    assert not ov["coverage"].get("complete")


def test_paging(conn, cat):
    s = campaign.set_scope(conn, "Hero", "League")
    first = campaign.objectives_by_category(conn, s["id"], ["boss", "story_quest", "side_quest"], limit=2)
    assert len(first["items"]) == 2 and first["next_cursor"] == "2"
    rest = campaign.objectives_by_category(conn, s["id"], ["boss", "story_quest", "side_quest"],
                                           cursor=first["next_cursor"], limit=10)
    assert rest["next_cursor"] is None and first["total"] == rest["total"] == 5
    for bad in ("-1", "abc"):
        with pytest.raises(campaign.CampaignError, match="next_cursor"):
            campaign.page([1, 2], bad, 5)


def test_unknown_filter_values_are_errors(conn, cat):
    s = campaign.set_scope(conn, "Hero", "League")
    with pytest.raises(campaign.CampaignError, match="category"):
        campaign.act_view(conn, s["id"], 1, {"categories": ["bosss"]})
    with pytest.raises(campaign.CampaignError, match="category"):
        campaign.missed_content(conn, s["id"], categories=["nope"])
    with pytest.raises(campaign.CampaignError, match="state"):
        campaign.objectives_by_category(conn, s["id"], ["boss"], states=["done"])
    with pytest.raises(campaign.CampaignError, match="source"):
        campaign.timeline(conn, s["id"], sources=["web"])
    with pytest.raises(campaign.CampaignError, match="reward type"):
        campaign.missing_rewards(conn, s["id"], reward_type="gold")


def test_status_lists_scopes_without_raw_text(hero):
    conn, scope, _, sessions = hero
    campaign.assign_sessions(conn, scope["id"], [s["session_id"] for s in sessions])
    st = campaign.status(conn)
    assert st["catalog"]["patch"] == "9.9" and st["scopes"][0]["character"] == "Hero"
    dump = repr(st) + repr(campaign.timeline(conn, scope["id"], limit=200))
    assert "seed" not in dump and "Spammer" not in dump and "123456" not in dump


def test_real_catalog_loads_through_the_service(conn):
    info = campaign.catalog_info(None)
    assert info["objectives"] > 0 and info["patch"]
    s = campaign.set_scope(conn, "Hero", "League")
    ov = campaign.overview(conn, s["id"])
    assert ov["catalog"]["patch"] == info["patch"]
    assert isinstance(ov["next_actions"], list)


# ---------------------------------------------------------------- review regressions

def test_other_characters_area_events_are_not_used(hero):
    conn, scope, log, sessions = hero
    campaign.assign_sessions(conn, scope["id"], [s["session_id"] for s in sessions])
    day = "2026" + "/12/14"
    with open(log, "ab") as f:  # Carol plays on the same PC a few minutes later
        f.write((cf.level_up(f"{day} 20:45:00", 6000, "Carol", "Witch", 40) + "\r\n"
                 + cf.area(f"{day} 20:46:00", 6100, "G2_3", 65) + "\r\n").encode())
    campaign_log.import_file(conn, log)
    ev = campaign.evaluate(conn, scope["id"])
    assert not any(e.get("area_id") == "G2_3" for e in ev.evidence)
    assert (ev.result.get("current") or {}).get("area_id") != "G2_3"


def test_log_local_time_orders_against_utc_observations(conn, cat, tmp_path):
    s = campaign.set_scope(conn, "Hero", "League")
    day = "2026" + "/12/16"
    log = cf.write_log(tmp_path / "Client.txt", [cf.opening(f"{day} 17:00:00"),
                                                 cf.area(f"{day} 17:00:05", 10, "G2_town", 30)])
    campaign_log.import_file(conn, log, utc_offset_min=420)  # 17:00 at UTC+7 is 10:00Z
    campaign.assign_sessions(conn, s["id"], [x["session_id"] for x in campaign_log.list_sessions(conn)["items"]])
    campaign.record(conn, s["id"], [{"area_id": "G1_town", "kind": "area_seen",
                                     "observed_at": "2026-12-16T12:00:00+00:00"}])
    tl = campaign.timeline(conn, s["id"])["items"]
    assert [i["area_id"] for i in tl[:2]] == ["G1_town", "G2_town"]


def test_undo_of_an_overridden_assignment_is_refused(hero):
    conn, a, _, sessions = hero
    b = campaign.set_scope(conn, "Alt", "Test League")
    ids = [s["session_id"] for s in sessions]
    first = campaign.assign_sessions(conn, a["id"], ids)
    campaign.assign_sessions(conn, b["id"], ids)
    with pytest.raises(campaign.CampaignError, match="changed again"):
        campaign.undo(conn, a["id"], first["action_id"])
    assert all(s["scope_id"] == b["id"] for s in campaign_log.list_sessions(conn)["items"])
    with pytest.raises(campaign.CampaignError, match="not assigned"):
        campaign.unassign_sessions(conn, a["id"], ids)


def test_reward_must_belong_to_the_objective(conn, cat):
    s = campaign.set_scope(conn, "Hero", "League")
    with pytest.raises(campaign.CampaignError, match="belongs to"):
        campaign.correct(conn, s["id"], "a2.boss.jamanra", "reward_claimed", reward_id="a1.reward.book")


def test_newer_campaign_schema_is_not_downgraded(tmp_path):
    c = db.connect(tmp_path / "x.db")
    with c:
        db.set_meta(c, campaign_db.META_KEY, str(campaign_db.VERSION + 1))
    campaign_db.ensure(c)
    assert db.get_meta(c, campaign_db.META_KEY) == str(campaign_db.VERSION + 1)
    c.close()


def test_desktop_bridge_turns_bad_arguments_into_errors(conn):
    from poe2c import desktop
    api = desktop.Api()
    for out in (api.campaign_act(None, 1), api.campaign_set_patch(None, "1.0"), api.campaign_act(1, "x"),
                api.campaign_battles(None)):
        assert "error" in out
