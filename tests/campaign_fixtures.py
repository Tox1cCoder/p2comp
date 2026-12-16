"""Synthetic campaign data for service, desktop and MCP tests: a tiny catalog and Client.txt lines.

Nothing here comes from a real player log. `install(monkeypatch)` makes campaign_data.load() return
the tiny catalog, so tests do not depend on the shipped (and growing) catalog.
"""

from __future__ import annotations

import copy
from pathlib import Path

from poe2c import campaign_data

CATALOG = {
    "catalog_version": "test-1",
    "patch": "9.9",
    "patch_label": "Test patch",
    "sources": [{"id": "src.test", "title": "Test source", "url": "https://example.invalid/test", "kind": "official",
                 "verified": "2026-12-16"}],
    "acts": [{"act": 1, "name": "Act 1", "towns": ["G1_town"]}, {"act": 2, "name": "Act 2", "towns": ["G2_town"]}],
    "areas": [
        {"id": "G1_1", "name": "The Riverbank", "act": 1, "town": False, "aliases": []},
        {"id": "G1_town", "name": "Clearfell Encampment", "act": 1, "town": True, "aliases": []},
        {"id": "G1_5", "name": "Grelwood", "act": 1, "town": False, "aliases": []},
        {"id": "G1_15", "name": "Ogham Manor", "act": 1, "town": False, "aliases": []},
        {"id": "G2_town", "name": "The Ardura Caravan", "act": 2, "town": True, "aliases": []},
        {"id": "G2_3", "name": "Traitor's Passage", "act": 2, "town": False, "aliases": []},
        {"id": "Conquerors_FaridunGates", "name": "Faridun Gates", "act": 2, "town": False, "aliases": []},
    ],
    "objectives": [
        {"id": "a1.quest.reach_town", "name": "Reach the Encampment", "category": "story_quest", "act": 1,
         "mandatory": True, "area_ids": ["G1_1"], "location": "The Riverbank", "prerequisites": [],
         "rewards": [], "evidence": ["completed"], "sources": ["src.test"], "verified": "2026-12-16",
         "confidence": "high", "patch_min": "9.9", "patch_max": None, "aliases": [], "troop_unlocks": []},
        {"id": "a1.boss.count_geonor", "name": "Count Geonor", "category": "boss", "act": 1, "mandatory": True,
         "area_ids": ["G1_15"], "location": "Ogham Manor", "prerequisites": ["a1.quest.reach_town"],
         "rewards": [], "evidence": ["victory"], "sources": ["src.test"], "verified": "2026-12-16",
         "confidence": "high", "patch_min": "9.9", "patch_max": None, "aliases": [], "troop_unlocks": []},
        {"id": "a1.quest.book", "name": "The Lost Book", "category": "side_quest", "act": 1, "mandatory": False,
         "area_ids": ["G1_5"], "location": "Grelwood", "prerequisites": [],
         "rewards": [{"id": "a1.reward.book", "type": "passive_points", "amount": 2, "detail": "2 Passive Skill Points",
                      "permanent": True}],
         "evidence": ["reward_claimed"], "sources": ["src.test"], "verified": "2026-12-16", "confidence": "high",
         "patch_min": "9.9", "patch_max": None, "aliases": [], "troop_unlocks": []},
        {"id": "a1.quest.choice", "name": "The Choice", "category": "side_quest", "act": 1, "mandatory": False,
         "area_ids": ["G1_town"], "location": "Clearfell Encampment", "prerequisites": [],
         "rewards": [
             {"id": "a1.reward.fire_res", "type": "resistance", "amount": 10, "detail": "+10% to Fire Resistance",
              "permanent": True, "choice_group": "a1.choice.res"},
             {"id": "a1.reward.cold_res", "type": "resistance", "amount": 10, "detail": "+10% to Cold Resistance",
              "permanent": True, "choice_group": "a1.choice.res"}],
         "evidence": ["reward_claimed"], "sources": ["src.test"], "verified": "2026-12-16", "confidence": "medium",
         "patch_min": "9.9", "patch_max": None, "aliases": [], "troop_unlocks": []},
        {"id": "a2.boss.jamanra", "name": "Jamanra", "category": "boss", "act": 2, "mandatory": True,
         "area_ids": ["G2_3"], "location": "Traitor's Passage", "prerequisites": ["a1.boss.count_geonor"],
         "rewards": [{"id": "a2.reward.spirit", "type": "spirit", "amount": 30, "detail": "+30 to Spirit",
                      "permanent": True}],
         "evidence": ["victory"], "sources": ["src.test"], "verified": "2026-12-16", "confidence": "high",
         "patch_min": "9.9", "patch_max": None, "aliases": [], "troop_unlocks": []},
        {"id": "conq.faridun_gates", "name": "Faridun Gates", "category": "conquerors_mission", "act": 2,
         "mandatory": False, "area_ids": ["Conquerors_FaridunGates"], "location": "Faridun Gates",
         "prerequisites": [],
         "rewards": [{"id": "conq.reward.azak_shaman", "type": "troop_unlock", "amount": 1,
                      "detail": "Azak Shaman", "permanent": True}],
         "troop_unlocks": ["Azak Shaman"], "evidence": ["victory"], "sources": ["src.test"], "verified": "2026-12-16",
         "confidence": "low", "patch_min": "9.9", "patch_max": None, "aliases": []},
    ],
    "choice_groups": [{"id": "a1.choice.res", "members": ["a1.reward.fire_res", "a1.reward.cold_res"], "pick": 1,
                       "note": "one resistance"}],
    "id_map": {"a1.quest.old_book": "a1.quest.book"},
    "coverage": {"1": {"story_quest": "complete", "boss": "complete", "side_quest": "complete"},
                 "2": {"story_quest": "partial", "boss": "partial", "conquerors_mission": "partial"}},
}


def catalog() -> dict:
    return copy.deepcopy(CATALOG)


def install(monkeypatch, cat: dict | None = None) -> dict:
    """campaign_data.load() returns the tiny catalog (any patch name maps to it)."""
    data = cat or catalog()

    def load(patch=None):
        if patch not in (None, "", data["patch"]):
            raise campaign_data.CatalogError(f"unknown patch {patch}")
        return copy.deepcopy(data)

    monkeypatch.setattr(campaign_data, "load", load)
    monkeypatch.setattr(campaign_data, "patches", lambda: [{"patch": data["patch"], "label": data["patch_label"],
                                                            "catalog_version": data["catalog_version"],
                                                            "current": True}])
    return data


# ---------------------------------------------------------------- Client.txt lines

def _prefix(time: str, tick: int) -> str:
    return f"{time} {tick} cff94598 [INFO Client 4242]"


def opening(time: str) -> str:
    return f"{time} ***** LOG FILE OPENING *****"


def area(time: str, tick: int, area_id: str, level: int = 10, seed: int = 123456) -> str:
    return f'{time} {tick} cff94598 [DEBUG Client 4242] Generating level {level} area "{area_id}" with seed {seed}'


def entered(time: str, tick: int, name: str) -> str:
    return f"{_prefix(time, tick)} : You have entered {name}."


def level_up(time: str, tick: int, name: str, cls: str, level: int) -> str:
    return f"{_prefix(time, tick)} : {name} ({cls}) is now level {level}"


def chat(time: str, tick: int, text: str) -> str:
    return f"{_prefix(time, tick)} #Spammer: {text}"


def write_log(path: Path, lines: list[str], newline: str = "\r\n") -> Path:
    path.write_bytes(newline.join(lines).encode("utf-8") + newline.encode())
    return path


def one_session(name: str = "Hero", start: str = "2026/12/14 20:00:00") -> list[str]:
    """A play session: town, the Riverbank, Ogham Manor (area only), a Conquerors battle, a level-up."""
    day, clock = start.split(" ")
    hh = clock[:2]
    return [
        opening(start),
        area(f"{day} {hh}:00:05", 1000, "G1_town", 1),
        area(f"{day} {hh}:01:00", 2000, "G1_1", 1),
        entered(f"{day} {hh}:01:01", 2100, "The Riverbank"),
        level_up(f"{day} {hh}:05:00", 3000, name, "Ranger", 2),
        area(f"{day} {hh}:20:00", 4000, "G1_15", 12),
        area(f"{day} {hh}:40:00", 5000, "Conquerors_FaridunGates", 20),
        chat(f"{day} {hh}:41:00", 5100, 'Generating level 99 area "G2_3" with seed 1'),
    ]
