import pytest

from poe2c import campaign, character


KING = "a1.reward.gembloom_skull"
IGNAGDUK = "a3.reward.gemrot_skull"
BLIGHTED = "a5.reward.gemcrust_skull"
LIFE = "a5.reward.mysterious_vial"
SLOT = "a2.reward.clan_relic_charm_slot"
CHARGES = "a2.reward.kabala_clan_relic"
DURATION = "a2.reward.sun_clan_relic"


def _save(conn, config, *, league="Test League", hash_name="Hero", saved_at="2026-12-17T10:00:00+00:00"):
    xml = (f'<PathOfBuilding2><Build level="55"/><Import lastLeague="{league}" '
           f'lastCharacterHash="{character.name_hash(hash_name)}"/>{config}</PathOfBuilding2>')
    sid = character.import_source(conn, xml, "Hero")["snapshot_id"]
    with conn:
        conn.execute("UPDATE character_snapshots SET saved_at=? WHERE id=?", (saved_at, sid))
    return sid


def test_sync_pob_rewards_uses_active_config_and_preserves_campaign_evidence(conn):
    scope = campaign.set_scope(conn, "Hero", "Test League")["id"]
    sid = _save(conn, '''<Config activeConfigSet="2">
      <ConfigSet id="1"><Input name="questInterlude 3Kriar VillageLythara" boolean="false"/></ConfigSet>
      <ConfigSet id="2">
        <Input name="questInterlude 3Kriar VillageLythara" boolean="true"/>
        <Input name="questAct 3Azak BogIgnagduk" boolean="false"/>
        <Input name="questAct 2Valley of the TitansMedallion" string="30% increased Charm Charges Gained&#10;&#9;+1 Charm Slot"/>
      </ConfigSet>
    </Config>''')
    _save(conn, "<Config><ConfigSet id='1'/></Config>", league="Standard", saved_at="2026-12-17T11:00:00+00:00")
    _save(conn, "<Config><ConfigSet id='1'/></Config>", hash_name="Other", saved_at="2026-12-17T12:00:00+00:00")

    before = campaign.missing_rewards(conn, scope)
    assert before["pob"]["snapshot_id"] == sid
    rows = {r["reward_id"]: r for r in before["pob"]["quest_rewards"]}
    assert rows[KING]["enabled"] is True and rows[KING]["explicit"] is False
    assert rows[BLIGHTED]["objective_id"] == "a5.quest.the_blighted" and rows[BLIGHTED]["enabled"] is True
    assert rows[IGNAGDUK]["enabled"] is False
    assert rows[CHARGES]["enabled"] is True and rows[SLOT]["enabled"] is True and rows[DURATION]["enabled"] is False
    assert before["totals"]["spirit"]["amount_claimed"] == 0

    with pytest.raises(campaign.CampaignError, match="chưa bật"):
        campaign.import_pob_rewards(conn, scope, sid, [BLIGHTED, IGNAGDUK])
    assert campaign.actions(conn, scope) == []
    imported = campaign.import_pob_rewards(conn, scope, sid, [BLIGHTED, SLOT, CHARGES, BLIGHTED])
    assert imported["added"] == 3
    assert campaign.import_pob_rewards(conn, scope, sid, [BLIGHTED])["added"] == 0
    after = campaign.missing_rewards(conn, scope)
    assert after["totals"]["spirit"]["amount_claimed"] == 40
    assert after["totals"]["charm_slot"]["amount_claimed"] == 1
    spirit = campaign.objective_detail(conn, scope, "a5.quest.the_blighted")
    assert spirit["reward_state"] == "claimed" and spirit["evidence"][0]["source"] == "pob"

    campaign.undo(conn, scope, imported["action_id"])
    assert campaign.missing_rewards(conn, scope)["totals"]["spirit"]["amount_claimed"] == 0


def test_newer_matching_save_prevents_import_from_old_review(conn):
    scope = campaign.set_scope(conn, "Hero", "Test League")["id"]
    sid = _save(conn, '<Config><Input name="questInterlude 2Khari CrossingMolten Shrine" boolean="true"/></Config>')
    rows = {r["reward_id"]: r for r in campaign.overview(conn, scope)["pob"]["quest_rewards"]}
    assert rows[LIFE]["objective_id"] == "a5.quest.restoring_the_supply" and rows[LIFE]["enabled"] is True
    _save(conn, "", saved_at="2026-12-17T12:00:00+00:00")
    assert campaign.overview(conn, scope)["pob"]["quest_rewards"] == []
    with pytest.raises(campaign.CampaignError, match="Save PoB đã thay đổi"):
        campaign.import_pob_rewards(conn, scope, sid, [LIFE])
