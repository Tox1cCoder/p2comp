import base64
import hashlib
import os
import zlib

import pytest

from poe2c import builds, character, desktop, optimizer, pobfile

from conftest import needs_sample


def pob_xml(name="xarcstark", level=35, ascendancy="Deadeye", config=""):
    char_hash = hashlib.sha1(name.encode()).hexdigest()
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<PathOfBuilding2>
	<Build level="{level}" targetVersion="0_1" className="Ranger" ascendClassName="{ascendancy}" mainSocketGroup="1" characterLevelAutoMode="false" viewMode="TREE">
		<PlayerStat stat="Life" value="812"/>
		<PlayerStat stat="FireResist" value="-53"/>
	</Build>
	<Config>{config}</Config>
	<Import lastLeague="Conquerors of Wraeclast" lastRealm="PC" lastCharacterHash="{char_hash}"/>
	<Items activeItemSet="1" weaponSet="1">
		<Item id="1">
Rarity: RARE
Storm Thirst
Recurve Bow
Item Level: 34
LevelReq: 30
Implicits: 0
{{crafted}}Adds 3 to 7 Cold Damage
{{range:0.5}}12% increased Attack Speed
Corrupted
		</Item>
		<Item id="2">
Rarity: MAGIC
Blessed Rope Cuffs of the Mongoose
Item Level: 5
Implicits: 0
+8 to Dexterity
		</Item>
		<ItemSet id="1" weaponSet="1">
			<Slot name="Weapon 1" itemId="1"/>
			<Slot name="Gloves" itemId="2"/>
			<Slot name="Helmet" itemId="0"/>
		</ItemSet>
	</Items>
	<Skills activeSkillSet="1">
		<SkillSet id="1">
			<Skill enabled="true" slot="Weapon 1" mainActiveSkill="1" set1="true" set2="false">
				<Gem gemId="Metadata/Items/Gem/SkillGemIceShot" nameSpec="Ice Shot" level="12" quality="0" enabled="true"/>
				<Gem gemId="Metadata/Items/Gems/SupportGemMartialTempo" nameSpec="Rapid Attacks I" level="1" quality="0" enabled="true"/>
			</Skill>
			<Skill enabled="true" slot="Weapon 1" source="Default Attack" mainActiveSkill="1">
				<Gem gemId="Metadata/Items/Gem/SkillGemPlayerDefaultBow" nameSpec="Bow Shot" level="4" quality="0" enabled="true"/>
			</Skill>
		</SkillSet>
	</Skills>
	<Tree activeSpec="1">
		<Spec treeVersion="1_0" classId="2" ascendClassId="1" nodes="16142,63888,99999">
			<WeaponSet1 nodes="63888"/>
		</Spec>
	</Tree>
	<Notes>my notes</Notes>
</PathOfBuilding2>
"""


def to_code(xml: str) -> str:
    return base64.b64encode(zlib.compress(xml.encode())).decode().replace("+", "-").replace("/", "_")


def test_parse_xml():
    snap = pobfile.parse(pob_xml())
    assert (snap["level"], snap["class"], snap["ascendancy"]) == (35, "Ranger", "Deadeye")
    assert snap["stats"] == {"Life": 812.0, "FireResist": -53.0}
    assert snap["import"]["lastLeague"] == "Conquerors of Wraeclast"
    assert snap["tree"]["nodes"] == [16142, 63888, 99999]
    assert snap["tree"]["weapon_sets"] == {"1": [63888]}
    group, default_attack = snap["skills"]
    assert [g["id"] for g in group["gems"]] == ["SkillGemIceShot", "SupportGemMartialTempo"]
    assert default_attack["source"] == "Default Attack"
    # PoB (SkillsTab:LoadSkill): a missing setN means usable there; set3 follows set1/set2 when absent.
    assert group["weapon_sets"] == [1]
    assert default_attack["weapon_sets"] == [1, 2, 3]
    assert snap["active_weapon_set"] == 1
    bow, gloves = snap["items"]  # the empty Helmet slot is skipped
    assert (bow["label"], bow["rarity"], bow["name"], bow["base"]) == ("Main hand (set I)", "RARE", "Storm Thirst", "Recurve Bow")
    assert bow["properties"]["Item Level"] == "34"
    assert bow["explicits"] == [{"text": "Adds 3 to 7 Cold Damage", "tags": ["crafted"]}, "12% increased Attack Speed"]
    assert bow["flags"] == ["Corrupted"]
    assert (gloves["name"], gloves["base"]) == ("Blessed Rope Cuffs of the Mongoose", None)
    assert snap["notes"] == "my notes"
    assert snap["config"] == {"resistance_penalty": -60, "resistance_penalty_is_default": True}
    act2 = pobfile.parse(pob_xml(config='<Input name="resistancePenalty" number="-10"/>'))
    assert act2["config"] == {"resistance_penalty": -10, "resistance_penalty_is_default": False}


def test_parse_code_and_rejections():
    assert pobfile.parse(to_code(pob_xml()))["level"] == 35
    with pytest.raises(pobfile.PobError):
        pobfile.parse("not a code!!")
    with pytest.raises(pobfile.PobError):
        pobfile.parse('<!DOCTYPE x [<!ENTITY a "b">]><PathOfBuilding2/>')
    with pytest.raises(pobfile.PobError):
        pobfile.parse("<PathOfBuilding/>")  # PoE1 build


def test_refresh_picks_up_new_saves_of_the_character_only(conn, tmp_path):
    folder = tmp_path / "Builds"
    (folder / "sub").mkdir(parents=True)
    mine = folder / "sub" / "deadeye.xml"
    mine.write_text(pob_xml(), encoding="utf-8")
    (folder / "other.xml").write_text(pob_xml(name="someone_else"), encoding="utf-8")

    assert character.refresh(conn)["status"] == "not_configured"
    character.configure(conn, "xarcstark", folder)
    assert character.refresh(conn)["new_snapshots"] == 1
    assert character.refresh(conn)["new_snapshots"] == 0  # nothing saved since

    mine.write_text(pob_xml(level=36), encoding="utf-8")
    st = mine.stat()
    os.utime(mine, (st.st_atime, st.st_mtime + 5))
    assert character.refresh(conn)["new_snapshots"] == 1
    assert [h["level"] for h in character.history(conn)] == [36, 35]


class FirstLookupMisses:
    """A connection whose first snapshot lookup comes back empty: another process imported the same
    save between that lookup and the insert."""

    def __init__(self, conn):
        self.conn, self.missed = conn, False

    def execute(self, sql, *args):
        if sql.startswith("SELECT id FROM character_snapshots") and not self.missed:
            self.missed = True
            return self.conn.execute("SELECT 1 WHERE 0")
        return self.conn.execute(sql, *args)

    def __enter__(self):
        return self.conn.__enter__()

    def __exit__(self, *exc):
        return self.conn.__exit__(*exc)


def test_same_save_imported_concurrently_is_unchanged_not_an_error(conn):
    first = character.import_source(conn, to_code(pob_xml()))
    again = character.import_source(FirstLookupMisses(conn), to_code(pob_xml()))
    assert again == {"status": "unchanged", "snapshot_id": first["snapshot_id"]}


def test_character_view(conn, tmp_path):
    character.configure(conn, "xarcstark", tmp_path / "missing")
    assert character.import_source(conn, to_code(pob_xml()))["status"] == "imported"
    assert character.import_source(conn, to_code(pob_xml()))["status"] == "unchanged"
    view = character.character_view(conn)
    assert view["character"] == "xarcstark" and view["level"] == 35
    assert view["skills"][0]["gems"][0]["name"] == "Ice Shot"
    assert view["skills"][0]["gems"][1] == {"name": "Rapid Attacks I", "level": 1, "quality": 0, "support": True}
    assert [n["name"] for n in view["passives"]["notables"]] == ["Deep Freeze"]
    assert view["passives"]["small_nodes"] == {"Attribute": 1, "#99999": 1}
    assert view["key_stats"]["Life"] == 812.0
    assert view["key_stats"]["resistance_penalty"]["before_penalty"] == {"Fire": 7.0}
    assert view["skills"][1]["granted_by"] == "Default Attack"
    assert view["sync"]["status"] == "no_pob_folder"
    assert view["skills"][0]["weapon_sets"] == [1]
    assert "weapon_sets" not in view["skills"][1]  # usable in every set
    assert view["active_weapon_set"] == 1


def test_spirit_uses_saved_calculation_weapon_set(conn):
    xml = pob_xml().replace('mainSocketGroup="1"', 'mainSocketGroup="1" statsWeaponSet="2"').replace(
        "</Build>", '<PlayerStat stat="Spirit" value="40"/><PlayerStat stat="SpiritUnreserved" value="-50"/></Build>')
    character.import_source(conn, to_code(xml), "Hero")
    view = character.character_view(conn, "Hero", sync=False)

    assert view["active_weapon_set"] == 1
    assert view["stats_weapon_set"] == 2
    assert view["key_stats"]["Spirit"] == 40
    assert view["key_stats"]["SpiritReserved"] == 90
    assert view["key_stats"]["SpiritUnreserved"] == -50


def test_stock_pob_resolves_saved_stats_from_main_skill_even_when_sharing(conn):
    xml = pob_xml(name="Hero").replace('<ItemSet id="1" weaponSet="1">', '<ItemSet id="1" weaponSet="2">')
    sid = character.import_source(conn, to_code(xml), "Hero")["snapshot_id"]
    character.set_sharing(conn, sid, ["Weapon 1"], ["SkillGemIceShot"])
    view = character.character_view(conn, "Hero", sync=False)

    assert view["active_weapon_set"] == 2
    assert view["stats_weapon_set"] == 1
    assert "weapon_sets" not in view["skills"][0]  # the private copy now lets Ice Shot use both sets


def test_passive_points_count_weapon_sets_like_pob(conn):
    """Normal points = shared nodes + the most used weapon set (PoB Build.lua EstimatePlayerProgress)."""
    res = builds.Resolver(conn)
    tree = {"nodes": [1, 2, 3, 10, 11, 20, 21, 22, 30],
            "weapon_sets": {"1": [10, 11], "2": [20, 21, 22, 30]}}
    guide = [{"id": f"#{n}"} for n in (1, 2, 3, 4)] + [{"id": "#10", "weapon_set": 1}, {"id": "#11", "weapon_set": 1},
                                                       {"id": "#12", "weapon_set": 1}, {"id": "#20", "weapon_set": 2},
                                                       {"id": "#30", "weapon_set": 1}]
    p = character._compare_passives(res, guide, tree, has_ascendancy=True)
    assert p["your_points"] == 3 + 4
    assert p["guide_stage_points"] == 4 + 4
    assert p["weapon_set_points"] == {"1": {"yours": 2, "guide": 4}, "2": {"yours": 4, "guide": 1}}
    assert p["weapon_set_mismatch"] == [{"name": "#30", "yours": 2, "guide": 1}]


def test_passive_points_without_weapon_sets(conn):
    res = builds.Resolver(conn)
    p = character._compare_passives(res, [{"id": "#1"}], {"nodes": [1, 2]}, has_ascendancy=True)
    assert (p["your_points"], p["guide_stage_points"]) == (2, 1)
    assert p["weapon_set_points"] == {}
    assert p["weapon_set_mismatch"] == []


@needs_sample
def test_compare_to_guide(conn, tmp_path, sample_zip):
    character.configure(conn, "xarcstark", tmp_path / "missing")
    builds.import_path(conn, sample_zip)
    character.import_source(conn, to_code(pob_xml()))
    cmp = character.compare(conn)
    assert cmp["stage"]["levels"] == "31-41" and cmp["compared_at_level"] == 35

    ice = next(s for s in cmp["skills"]["guide_skills"] if s["skill"] == "Ice Shot")
    assert ice["status"] == "supports_differ"
    assert ice["supports_other_tier"] == [{"guide": "Rapid Attacks II", "have": "Rapid Attacks I"}]
    assert "supports_not_in_guide" not in ice
    assert ice["weapon_sets"] == [1]  # PoB marked the group unusable in set II
    assert cmp["active_weapon_set"] == 1
    assert any(s["status"] == "missing" for s in cmp["skills"]["guide_skills"])
    assert cmp["skills"]["your_skills_not_in_guide"] == []  # the default attack is not counted

    passives = cmp["passives"]
    assert passives["your_points"] == 3
    assert passives["allocated_not_in_guide"]["small_nodes"] == {"#99999": 1}
    assert "ascendancy_not_unlocked" not in passives

    weapon = next(g for g in cmp["gear"] if g["slot"] == "Main hand (set I)")
    assert weapon["slot_key"] == "Weapon 1"
    assert weapon["equipped"]["name"] == "Storm Thirst"
    assert all(g["equipped"] is None for g in cmp["gear"] if g["slot"] not in ("Main hand (set I)", "Gloves"))
    # Suggestions whose level window has not started yet are left out (this guide's helmet starts at 65).
    assert all(g["slot"] != "Helmet" for g in cmp["gear"])


@needs_sample
def test_compare_before_ascendancy(conn, tmp_path, sample_zip):
    """Guide ascendancy picks are reported separately while the character has none."""
    character.configure(conn, "xarcstark", tmp_path / "missing")
    builds.import_path(conn, sample_zip)
    character.import_source(conn, to_code(pob_xml(level=11, ascendancy="None")))
    p = character.compare(conn)["passives"]
    assert p["missing_from_guide"]["ascendancy"] == []
    assert "ascendancy_not_unlocked" in p


def test_old_json_snapshots_still_load(conn, tmp_path):
    from poe2c import db
    snap = pobfile.parse(pob_xml())
    with conn:
        conn.execute("INSERT INTO character_snapshots(character, level, saved_at, imported_at, source, content_hash, data)"
                     " VALUES('xarcstark', 35, '2026-01-01', '2026-01-01', 'old', 'h', ?)", (db.pack(snap),))
    character.configure(conn, "xarcstark", tmp_path / "missing")
    assert character.character_view(conn, sync=False)["level"] == 35


def test_no_snapshot(conn):
    with pytest.raises(LookupError):
        character.character_view(conn, sync=False)


def test_sharing_is_opt_in_and_survives_refresh_without_touching_source(conn, tmp_path):
    api = desktop.Api()
    character.configure(conn, "xarcstark", tmp_path)
    path = tmp_path / "hero.xml"
    path.write_text(pob_xml(), encoding="utf8")
    view = character.character_view(conn)
    before = optimizer._fingerprint(conn, {})
    assert view["sharing"]["choices"] == {"SkillGemIceShot": "Ice Shot"}
    assert view["sharing"]["applied"] == []
    sid = view["snapshot_id"]
    assert "error" in api.set_sharing(sid, ["Helmet"], [])
    assert "error" in api.set_sharing(sid, ["Weapon 1"], ["SkillGemPlayerDefaultBow"])
    api.set_sharing(sid, ["Weapon 1"], ["SkillGemIceShot"])
    assert optimizer._fingerprint(conn, {}) != before
    adjusted = pobfile.parse_xml(pobfile.decode_code(api.shared_pob_code(sid)["code"]))
    assert adjusted["skills"][0]["weapon_sets"] == [1, 2]
    assert character.load_snapshot(character.get_snapshot_row(conn, sid)) == pobfile.parse_xml(pob_xml())
    assert path.read_text(encoding="utf8") == pob_xml()

    path.write_text(pob_xml(level=36).replace("Storm Thirst", "New item"), encoding="utf8")
    os.utime(path, (path.stat().st_atime, path.stat().st_mtime + 10))
    view = character.character_view(conn)
    assert view["sharing"]["applied"] == ["Weapon 1"]
    assert next(i for i in view["items"] if i["slot"] == "Weapon 1 Swap")["name"] == "New item"
    assert "weapon_sets" not in view["skills"][0]
    assert len(character.history(conn)) == 2
    api.set_sharing(view["snapshot_id"], [], [])
    assert character.character_view(conn)["skills"][0]["weapon_sets"] == [1]
    assert "error" in api.shared_pob_code(sid)


def test_sharing_respects_character_league_and_existing_slots(conn):
    def add(xml, who="Hero"):
        return character.import_source(conn, to_code(xml), who)["snapshot_id"]

    sid = add(pob_xml(name="Hero"))
    character.set_sharing(conn, sid, ["Weapon 1"], ["SkillGemIceShot"])
    add(pob_xml(name="Other"), "Other")
    assert not character.character_view(conn, "Other", sync=False)["sharing"]["slots"]
    add(pob_xml(name="Hero").replace("Conquerors of Wraeclast", "Standard"))
    assert not character.character_view(conn, "Hero", sync=False)["sharing"]["slots"]
    add(pob_xml(name="Hero").replace('name="Gloves"', 'name="Weapon 1 Swap"'))
    view = character.character_view(conn, "Hero", sync=False)
    assert view["sharing"]["slots"] == ["Weapon 1"] and not view["sharing"]["applied"]
    assert view["skills"][0]["weapon_sets"] == [1]
    assert len(view["items"]) == 2 and not view["items"][1].get("shared_from")

def test_skills_granted_by_items_and_linked_skill_gems_count(conn):
    """The Flame of Hope grants Blazing Vortex: PoB saves it with a source, and the guide's skill is not missing."""
    res = builds.Resolver(conn)
    ice, rapid, other = "SkillGemIceShot", "SupportGemMartialTempoTwo", "SkillGemOther"

    def group(*gems, source=None, level=1):
        return {"source": source, "enabled": True, "weapon_sets": [2],
                "gems": [{"id": g, "name": g, "level": level, "enabled": True} for g in gems]}

    def guide(skill, *supports):
        return [{"id": skill, "supports": list(supports), "from": None, "to": None}]

    bow = group(ice, rapid, source="Item:4:The Flame of Hope, Tribal Bow", level=19)
    [s] = character._compare_skills(res, guide(ice, rapid), [bow], 80)["guide_skills"]
    assert (s["status"], s["gem_level"], s["granted_by"], s["weapon_sets"]) == ("ok", 19, "The Flame of Hope", [2])
    # The player's own gem comes first, and an item's unused skill is not reported as an extra choice.
    out = character._compare_skills(res, guide(ice, rapid), [bow, group(ice, rapid, level=12)], 80)
    assert out["guide_skills"][0]["gem_level"] == 12 and "granted_by" not in out["guide_skills"][0]
    assert out["your_skills_not_in_guide"] == []
    [s] = character._compare_skills(res, guide(ice), [group(ice, source="Tree:5817")], 80)["guide_skills"]
    assert s["granted_by"] == "passive tree"
    [s] = character._compare_skills(res, guide(ice), [group(ice, source="Default Attack")], 80)["guide_skills"]
    assert s["status"] == "missing"
    # A skill gem linked into another skill is one of its links.
    [s] = character._compare_skills(res, guide(other, ice, rapid), [group(other, ice, rapid)], 80)["guide_skills"]
    assert s["status"] == "ok"

def test_a_skill_gem_inside_a_meta_gem_is_not_the_skill_itself(conn):
    """Projected Mirage (with Ice Shot in it) listed above the real Ice Shot must not be read as Ice Shot."""
    conn.execute("INSERT INTO gems(gem_key, name, gem_type, tags, is_support, family) "
                 "VALUES('SkillGemMirage','Projected Mirage','Buff','Persistent, Trigger, Meta',0,NULL)")
    res = builds.Resolver(conn)
    ice, mirage, rapid = "SkillGemIceShot", "SkillGemMirage", "SupportGemMartialTempoTwo"

    def group(*gems, source=None, level=1):
        return {"source": source, "enabled": True, "weapon_sets": [1, 2],
                "gems": [{"id": g, "name": g, "level": level, "enabled": True} for g in gems]}

    def guide(skill, *supports):
        return {"id": skill, "supports": list(supports), "from": None, "to": None}

    wanted = [guide(ice, rapid), guide(mirage, ice)]
    inside, real = group(mirage, ice, level=5), group(ice, rapid, level=12)
    for groups in ([inside, real], [real, inside]):
        out = character._compare_skills(res, wanted, groups, 80)
        assert [(s["status"], s["gem_level"]) for s in out["guide_skills"]] == [("ok", 12), ("ok", 5)]
        assert out["your_skills_not_in_guide"] == []
    # Without a gem of its own the skill is missing, also when the tree grants the mirage.
    for groups in ([inside], [group(mirage, ice, source="Tree:5817")]):
        ice_shot, held = character._compare_skills(res, wanted, groups, 80)["guide_skills"]
        assert (ice_shot["status"], held["status"]) == ("missing", "ok")
    # An unused mirage is reported once, without the gem inside it.
    assert character._compare_skills(res, [guide(ice, rapid)], [inside, real], 80)["your_skills_not_in_guide"] == [
        "Projected Mirage"]
