import base64
import hashlib
import os
import zlib

import pytest

from poe2c import builds, character, pobfile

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
			<Skill enabled="true" slot="Weapon 1" mainActiveSkill="1">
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
