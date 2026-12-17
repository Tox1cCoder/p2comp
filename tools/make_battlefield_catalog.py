"""Regenerate src/poe2c/campaign_data/battlefield-1.0.json from the PoE2DB rows read on 2026-12-17.

Rows were copied from https://poe2db.tw/us/Conquerors_of_Wraeclast_league (Troops and Missions sections).
Duplicate troop rows (same name, Power and text, different cost fields) are merged into one type.
Usage: uv run --no-sync python tools/make_battlefield_catalog.py src/poe2c/campaign_data/battlefield-1.0.json
"""
import json
import re
import sys
from pathlib import Path

# name, faction, power, roles, effect, atlas_cost, bastion_cost
T = [
    ("Azak Spearfighter", None, 7, "Human, Melee", "Deals 100% more Damage to Gargantuan", 175, None),
    ("Azak Throatcutter", None, 3, "Human, Melee", None, 75, None),
    ("Azak Mauler", None, 11, "Human, Gargantuan, Melee", None, 275, None),
    ("Azak Shaman", None, 7, "Human, Ranged", "Empowers Adjacent Melee Troops with Fire Damage", 175, None),
    ("Elephant Tortoise", None, 32, "Beast, Gargantuan, Melee", "Deals 100% more Damage to Lightweight", 800, None),
    ("Quadrilla", None, 10, "Beast, Melee", "Adjacent Enemy Troops cannot Block Damage", 250, None),
    ("Lost Men Brute", None, 6, "Human, Melee", "75% less Damage taken from Enemy Ranged Damage", 150, None),
    ("Lost Men Zealot", None, 7, "Human, Ranged", "Uses Unholy Magic, Empowers Adjacent Melee Troops with Lightning Damage, Deals 100% more Damage to Troops Vulnerable to Lightning. Deals 50% less Damage to Troops Resistant to Lightning", 175, None),
    ("Drudge Osseodon", None, 12, "Beast, Gargantuan, Melee", None, 300, None),
    ("Wardrum Kin", None, 9, "Lightweight, Melee", "Aligned Allied Troops are Inspired", 225, None),
    ("Shaman Kin", None, 5, "Lightweight, Ranged", "Deals 100% more Damage to Troops Vulnerable to Lightning. Deals 50% less Damage to Troops Resistant to Lightning", 125, None),
    ("Feral Kin", None, 2, "Lightweight, Melee", "Deals Damage twice", 50, None),
    ("Subdued Behemoth", None, 18, "Beast, Gargantuan, Melee", None, 450, None),
    ("Gargoyle Demon", None, 8, "Melee", "50% less Physical Damage Taken, 75% less Damage taken from Enemy Ranged Damage", 200, None),
    ("Spined Necromancer", None, 6, "Melee", "Uses Unholy Magic", 150, 78),
    ("Spined Necromancer", None, 6, "Melee", "Uses Unholy Magic", 150, None),
    ("Gemling Sniper", None, 9, "Human, Ranged", None, 225, None),
    ("Gemling Shieldbearer", None, 11, "Human, Melee", "75% less Damage taken from Enemy Ranged Damage", 275, None),
    ("Faithful Archer", None, 9, "Human, Ranged", "Deals 100% more Damage to Troops Vulnerable to Fire. Deals 50% less Damage to Troops Resistant to Fire", None, None),
    ("Righteous Axewielder", None, 9, "Human, Melee", "Deals 100% more Damage to Troops Vulnerable to Fire. Deals 50% less Damage to Troops Resistant to Fire", None, None),
    ("Twilight Order Priest", None, 7, "Human, Ranged", "Healing caster. Regenerates the life of adjacent allies.", None, None),
    ("Twilight Order Officer", None, 8, "Human, Melee", "Adjacent Allied Troops have Endurance", None, None),
    ("Twilight Order Soldier", None, 6, "Human, Melee", "75% less Damage taken from Enemy Ranged Damage", None, None),
    ("Ezomyte Soldier", "Ezomyte", 4, "Human, Melee", "75% less Damage taken from Enemy Ranged Damage", 100, 38),
    ("Ezomyte Champion", "Ezomyte", 8, "Human, Melee", "75% less Damage taken from Enemy Ranged Damage", None, 44),
    ("Ezomyte Sharpshooter", "Ezomyte", 4, "Human, Ranged", "Deals 100% more Damage to Troops Vulnerable to Fire. Deals 50% less Damage to Troops Resistant to Fire", 100, 41),
    ("Hedge Knight", "Ezomyte", 8, "Human, Melee", "Deals 100% more Damage to Undead", 200, 78),
    ("Royal Knight", "Ezomyte", 12, "Human, Melee", "Deals 100% more Damage to Undead, Takes no damage from Unholy Magic", None, 45),
    ("Ezomyte Longbowman", "Ezomyte", 9, "Human, Melee", "Deals 100% more Damage to Troops Vulnerable to Fire. Deals 50% less Damage to Troops Resistant to Fire, Targets distant Enemy Troops", None, 50),
    ("Cultist Archer", "Ezomyte", 7, "Human, Lightweight, Ranged", "Deals 100% more Damage to Beasts", 175, 67),
    ("Cultist Archer", "Ezomyte", 7, "Human, Lightweight, Ranged", "Deals 100% more Damage to Beasts", 175, None),
    ("Ezomyte Cleaver", "Ezomyte", 6, "Human, Melee", None, 150, 57),
    ("Adventurer", "Ezomyte", 9, "Human, Melee", "Adjacent Allied Troops have Endurance", None, 34),
    ("Iron Thaumaturgist", "Ezomyte", 8, "Human, Ranged", "Deals 100% more Damage to Troops Vulnerable to Fire. Deals 50% less Damage to Troops Resistant to Fire", 200, 83),
    ("Iron Pyromancer", "Ezomyte", 13, "Human, Ranged", "Deals 100% more Damage to Troops Vulnerable to Fire. Deals 50% less Damage to Troops Resistant to Fire", None, 46),
    ("Seraph of Blind Devotion", "Ezomyte", 40, "Melee", "Adjacent Allied Troops have Endurance", None, 389),
    ("Seraph of Blind Devotion", "Ezomyte", 40, "Melee", "Adjacent Allied Troops have Endurance", 1000, None),
    ("Skeleton Spriggan", "Ezomyte", 6, "Ranged", None, 150, 62),
    ("Druidic Spriggans", "Ezomyte", 9, "Ranged", None, None, 29),
    ("Cultist Witch", "Ezomyte", 6, "Human, Ranged", None, 150, 63),
    ("Cultist Soothsayer", "Ezomyte", 10, "Human, Ranged", "Allied Troops in front are Invigorated", None, 37),
    ("Faridun Spearwoman", "Maraketh", 5, "Human, Lightweight, Melee", "Deals 100% more Damage to Beasts", 125, 49),
    ("Faridun Javelineer", "Maraketh", 5, "Human, Melee", "Limited range but counts as Melee", 125, 54),
    ("Faridun Impaler", "Maraketh", 11, "Human, Melee", "Deals 100% more Damage to Troops Vulnerable to Lightning. Deals 50% less Damage to Troops Resistant to Lightning", None, 62),
    ("Faridun Heavy Infantry", "Maraketh", 7, "Human, Melee", "75% less Damage taken from Enemy Ranged Damage", None, 22),
    ("Faridun Swordsman", "Maraketh", 6, "Human, Melee", "Deals Damage twice", 150, 61),
    ("Faridun Butcher", "Maraketh", 13, "Human, Melee", "Deals 100% more Damage to Humans", None, 69),
    ("Faridun Corpse Strider", "Maraketh", 21, "Undead, Melee", "Deals 100% more Damage to Troops Vulnerable to Lightning. Deals 50% less Damage to Troops Resistant to Lightning, Limited range but counts as Melee", None, 167),
    ("Faridun Tormentor", "Maraketh", 7, "Undead, Ranged", "Dazes distant Enemy Troops, preventing them from taking actions, Uses Unholy Magic", 175, 70),
    ("Faridun Plaguebringer", "Maraketh", 11, "Undead, Ranged", "Dazes distant Enemy Troops, preventing them from taking actions, Uses Unholy Magic", None, 36),
    ("Serpent Clan", "Maraketh", 6, "Beast, Melee", "Dazes close Enemy Troops, preventing them from taking actions", 150, 57),
    ("Bewitching Serpent", "Maraketh", 11, "Beast, Melee", "Dazes close Enemy Troops, preventing them from taking actions", None, 53),
    ("Chained Chimera", "Maraketh", 31, "Beast, Gargantuan, Melee", "Deals 100% more Damage to Troops Vulnerable to Fire. Deals 50% less Damage to Troops Resistant to Fire, Deals Damage twice", 775, 310),
    ("Chained Chimera", "Maraketh", 31, "Beast, Gargantuan, Melee", "Deals 100% more Damage to Troops Vulnerable to Fire. Deals 50% less Damage to Troops Resistant to Fire, Deals Damage twice", 775, None),
    ("Tasalio Trawler", "Karui", 7, "Human, Melee", "Deals 100% more Damage to Troops Vulnerable to Cold. Deals 50% less Damage to Troops Resistant to Cold, Deals 100% more Damage to Beasts", 175, 69),
    ("Honoured Warmaster", "Karui", 13, "Melee", "Resistant to Lightning", None, None),
    ("Spearfisher", "Karui", 7, "Human, Melee", "Deals 100% more Damage to Beasts, Limited range but counts as Melee", 175, 71),
    ("Jade Spearwoman", "Karui", 15, "Melee", "Resistant to Lightning, Limited range but counts as Melee", None, None),
    ("Karui Warrior", "Karui", 6, "Human, Melee", None, 150, 60),
    ("Jade Warrior", "Karui", 11, "Melee", "Resistant to Lightning", None, None),
    ("Ancestral Hornbearer", "Karui", 7, "Human, Melee", "Aligned Allied Troops are Inspired", 175, 72),
    ("Ancestral Hornbearer", "Karui", 7, "Human, Melee", "Aligned Allied Troops are Inspired", 175, None),
    ("Ancestral Warrior", "Karui", 9, "Human, Melee", "Adjacent Enemy Troops cannot Block Damage", 225, 91),
    ("Blackbark Demolisher", "Karui", 16, "Melee", "Adjacent Enemy Troops cannot Block Damage, Deals 100% more Damage to Troops Vulnerable to Fire. Deals 50% less Damage to Troops Resistant to Fire", None, None),
    ("Ancestral Channeler", "Karui", 8, "Ranged", "90% less Physical Damage Taken, Deals 100% more Damage to Troops Vulnerable to Cold. Deals 50% less Damage to Troops Resistant to Cold", 200, 82),
    ("Ancestral Guide", "Karui", 14, "Ranged", "90% less Physical Damage Taken, Deals 100% more Damage to Troops Vulnerable to Cold. Deals 50% less Damage to Troops Resistant to Cold, Allied Troops in front are Intangible", None, None),
    ("Primal Spirit", "Karui", 10, "Beast, Melee", "Cannot be Dazed", 250, 99),
    ("Ngamahu Ravager", "Karui", 16, "Beast, Melee", "Cannot be Dazed, Deals 100% more Damage to Troops Vulnerable to Fire. Deals 50% less Damage to Troops Resistant to Fire", None, None),
    ("Ngamahu Devastator", "Karui", 26, "Beast, Melee", "Cannot be Dazed, Deals 100% more Damage to Troops Vulnerable to Fire. Deals 50% less Damage to Troops Resistant to Fire", None, None),
    ("Skulking Ghoul", None, 1, "Undead, Melee", "20% more Damage and Life for each other Vampiric army placement", 25, None),
    ("Winged Horror", "Sanguar", 4, "Undead, Ranged", "20% more Damage and Life for each other Vampiric army placement, Deals 100% more Damage to Troops Vulnerable to Lightning. Deals 50% less Damage to Troops Resistant to Lightning", 100, None),
    ("Blood Horde", "Sanguar", 7, "Undead, Melee", "20% more Damage and Life for each other Vampiric army placement", 175, None),
    ("Blood Army", "Sanguar", 14, "Undead, Melee", "20% more Damage and Life for each other Vampiric army placement", 350, None),
    ("Sanguar Chimera", "Sanguar", 36, "Undead, Melee", "20% more Damage and Life for each other Vampiric army placement, 100% more Damage and Life if there are no Adjacent Allied Troops", 900, None),
    ("Bloodbound Archer", "Sanguar", 13, "Undead, Ranged", "20% more Damage and Life for each other Vampiric army placement, Aligned Enemy Troops are Siphoned", 325, None),
    ("Execratus Poleaxe", "Sanguar", 7, "Undead, Melee", "20% more Damage and Life for each other Vampiric army placement, Not removed from army on death", 175, None),
    ("Bloodbound Axewielder", "Sanguar", 13, "Undead, Melee", "20% more Damage and Life for each other Vampiric army placement, Dies at the end of battle", 325, None),
    ("Bloodbound Priest", "Sanguar", 15, "Undead, Ranged", "20% more Damage and Life for each other Vampiric army placement", 375, None),
    ("Bloodbound Officer", "Sanguar", 10, "Undead, Melee", "20% more Damage and Life for each other Vampiric army placement, Adjacent Allied Troops have Endurance", 250, None),
    ("Bloodbound Retinue", "Sanguar", 15, "Undead, Melee", "20% more Damage and Life for each other Vampiric army placement, Adjacent Allied Troops have Endurance", 375, None),
    ("Bloodbound Soldier", "Sanguar", 6, "Undead, Melee", "20% more Damage and Life for each other Vampiric army placement, 75% less Damage taken from Enemy Ranged Damage", 150, None),
    ("Wyvern Bat", "Sanguar", 25, "Undead, Melee", "20% more Damage and Life for each other Vampiric army placement, Dazes close Enemy Troops, preventing them from taking actions", 625, None),
]

# objective id (campaign catalog), act, supply, power, enemies
M = [
    ("a1.conquerors.forest_outpost", 1, 10, 42, [("Ezomyte Soldier", 16), ("Ezomyte Sharpshooter", 8)]),
    ("a1.conquerors.corrupted_hamlet", 1, 35, 80, [("Ezomyte Soldier", 10), ("Ezomyte Sharpshooter", 10), ("Ezomyte Cleaver", 13)]),
    ("a1.conquerors.threatened_village", 1, 55, 114, [("Ezomyte Soldier", 12), ("Ezomyte Sharpshooter", 18), ("Ezomyte Cleaver", 15), ("Iron Thaumaturgist", 3)]),
    ("a1.conquerors.crimson_cemetery", 1, 40, 81, [("Gargoyle Demon", 6), ("Skulking Ghoul", 80), ("Spined Necromancer", 9)]),
    ("a1.conquerors.ogham_prison", 1, 75, 220, [("Ezomyte Soldier", 28), ("Ezomyte Sharpshooter", 9), ("Skulking Ghoul", 107), ("Ezomyte Cleaver", 9), ("Iron Thaumaturgist", 13)]),
    ("a2.conquerors.bandit_caravan", 2, 100, 157, [("Faridun Butcher", 4), ("Faridun Javelineer", 28), ("Faridun Spearwoman", 14), ("Faridun Heavy Infantry", 12)]),
    ("a2.conquerors.sacred_temple", 2, 150, 306, [("Bewitching Serpent", 18), ("Faridun Tormentor", 22), ("Faridun Javelineer", 24), ("Faridun Swordsman", 10)]),
    ("a2.conquerors.arid_reservoir", 2, 200, 395, [("Faridun Corpse Strider", 8), ("Faridun Heavy Infantry", 45), ("Faridun Javelineer", 29), ("Faridun Butcher", 7)]),
    ("a2.conquerors.serpent_clan_stronghold", 2, 125, 288, [("Lost Men Brute", 11), ("Bewitching Serpent", 19), ("Serpent Clan", 39)]),
    ("a2.conquerors.fortified_gate", 2, 125, 261, [("Faridun Javelineer", 40), ("Faridun Tormentor", 12), ("Faridun Spearwoman", 25)]),
    ("a3.conquerors.azak_village", 3, 275, 402, [("Azak Throatcutter", 81), ("Azak Shaman", 28), ("Azak Mauler", 23), ("Azak Spearfighter", 20)]),
    ("a3.conquerors.imperilled_encampment", 3, 225, 340, [("Azak Spearfighter", 44), ("Azak Shaman", 32), ("Azak Throatcutter", 62)]),
    ("a3.conquerors.menacing_ritual_site", 3, 325, 412, [("Quadrilla", 41), ("Cultist Archer", 23), ("Skeleton Spriggan", 52), ("Cultist Witch", 18)]),
    ("a3.conquerors.foreboding_village", 3, 375, 549, [("Quadrilla", 21), ("Skeleton Spriggan", 71), ("Cultist Archer", 59), ("Cultist Witch", 26)]),
    ("a4.conquerors.kinfolk_bestiary", 4, 375, 769, [("Drudge Osseodon", 8), ("Wardrum Kin", 66), ("Subdued Behemoth", 11), ("Shaman Kin", 50), ("Elephant Tortoise", 8)]),
    ("a4.conquerors.lost_men_ritual_site", 4, 375, 725, [("Lost Men Brute", 45), ("Bewitching Serpent", 14), ("Lost Men Zealot", 48), ("Drudge Osseodon", 44)]),
    ("a4.conquerors.raider_village", 4, 475, 801, [("Blackbark Demolisher", 26), ("Karui Warrior", 63), ("Spearfisher", 74), ("Ancestral Channeler", 28), ("Primal Spirit", 16)]),
    ("a4.conquerors.embattled_tribe", 4, 375, 761, [("Tasalio Trawler", 23), ("Spearfisher", 46), ("Karui Warrior", 37), ("Ancestral Hornbearer", 13), ("Ancestral Warrior", 24), ("Primal Spirit", 23), ("Ancestral Channeler", 24)]),
    ("a5.conquerors.garrisoned_estate", 5, 600, 873, [("Gemling Shieldbearer", 89), ("Gemling Sniper", 76)]),
    ("a5.conquerors.twilight_watchtower", 5, 550, 932, [("Twilight Order Soldier", 74), ("Faithful Archer", 55), ("Twilight Order Officer", 67), ("Twilight Order Priest", 52)]),
    ("a5.conquerors.enslavement_quarry", 5, 500, 789, [("Faithful Archer", 78), ("Twilight Order Soldier", 70), ("Righteous Axewielder", 58)]),
    ("a5.conquerors.heretical_temple", 5, 650, 1231, [("Gemling Shieldbearer", 104), ("Gemling Sniper", 94)]),
]

EXCLUDED = ["a1.conquerors.forged_in_blood", "a2.conquerors.what_lies_sealed", "a3.conquerors.blood_among_the_filth",
            "a4.conquerors.blood_behind_bars", "a5.conquerors.blood_beneath_the_tombs"]


def key(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


def main(out: Path) -> None:
    troops: dict[str, dict] = {}
    for name, faction, power, roles, effect, atlas, bastion in T:
        k = key(name)
        row = troops.get(k)
        if row is None:
            troops[k] = {"key": k, "name": name, "faction": faction, "unit_power": power,
                         "roles": [r.strip() for r in roles.split(",")], "effect": effect,
                         "atlas_cost": atlas, "bastion_cost": bastion, "poe2db_rows": 1,
                         "variants": [{"key": "", "label": "Standard"}]}
            continue
        assert (row["unit_power"], row["effect"]) == (power, effect), name
        row["poe2db_rows"] += 1
        row["atlas_cost"] = row["atlas_cost"] if row["atlas_cost"] is not None else atlas
        row["bastion_cost"] = row["bastion_cost"] if row["bastion_cost"] is not None else bastion
    battles = []
    for oid, act, supply, power, enemies in M:
        for n, _ in enemies:
            assert key(n) in troops, n
        battles.append({"objective_id": oid, "act": act, "catalog_supply": supply, "catalog_power": power,
                        "enemies": [{"troop_key": key(n), "count": c} for n, c in enemies]})
    data = {
        "battlefield_version": "2026.12.17-1",
        "patch": "1.0",
        "checked": "2026-12-17",
        "sources": [
            {"id": "poe2db-conquerors", "title": "PoE2DB: Conquerors of Wraeclast league (Troops, Missions)",
             "url": "https://poe2db.tw/us/Conquerors_of_Wraeclast_league", "verified": "2026-12-17",
             "covers": "troop names, factions, roles, per-unit Power, costs; mission Supply, Power and enemy lineup"},
            {"id": "metaroad-battles", "title": "MetaRoad: Conquerors of Wraeclast league guide (battles by act)",
             "url": "https://metaroad.gg/poe2/walkthroughs/poe2-conquerors-of-wraeclast-league-guide",
             "verified": None, "covers": "22 battles in Acts 1-5 (5/5/4/4/4)",
             "note": "cited by docs/campaign-battlefield-plan.md; not fetched again for this file"},
            {"id": "9sky-battles", "title": "Ninth Sky Games: Conquerors of Wraeclast army battles guide",
             "url": "https://ninthskygames.com/en/poe2/guides/conquerors-of-wraeclast-army-battles-guide",
             "verified": None, "covers": "notes a gap between 22 named battles and 23 in its intro",
             "note": "cited by docs/campaign-battlefield-plan.md; not fetched again for this file"},
        ],
        "notes": [
            "catalog_supply and catalog_power keep the PoE2DB mission labels Supply and Power. The page does not "
            "define them: they are references, never the Attack threshold or the enemy Power of a battle.",
            "unit_power is the PoE2DB per-unit Power. A player's tooltip (quantity x unit Power) wins over it.",
            "Duplicate PoE2DB troop rows with the same name, Power and text but different cost fields are one type "
            "here (poe2db_rows > 1). PoE2DB lists no tiers: every type has one variant key ''.",
            "A troop listed here, unlocked, or seen in an enemy lineup is not proof that the player owns it.",
            "Act 6 battles are not verified; the picker offers 'Other battle' in every act.",
        ],
        "excluded_objectives": EXCLUDED,
        "excluded_reason": "Blood Basin quests of Varric: no army battle. They stay in campaign progress.",
        "battles": battles,
        "troops": sorted(troops.values(), key=lambda t: t["name"]),
    }
    out.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(len(troops), "troops,", len(battles), "battles")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
