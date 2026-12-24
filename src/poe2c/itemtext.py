"""Item text from Path of Exile 2 (Ctrl+C / Ctrl+Alt+C in game) and from Path of Building saves.

Both readers return the same plain dict (see `parse`), keep the original text, and never guess:
- a magic item's base is only filled in when the base type list (game data) contains it;
- lines the reader does not understand are kept in `unknown_lines`;
- item level (the level the item dropped at) and the level required to wear it are separate.

Only English game text is supported. Other client languages are reported as unsupported.
"""

from __future__ import annotations

import hashlib
import re
import sqlite3
from typing import Any

PARSER_VERSION = 1
MAX_TEXT = 64 * 1024
SEPARATOR = re.compile(r"^-{4,}$")

# "Item Class:" names (game clipboard) -> item type, using Path of Building names for gear.
ITEM_CLASSES = {
    "Bows": "Bow", "Crossbows": "Crossbow", "Quivers": "Quiver", "Wands": "Wand", "Staves": "Staff",
    "Quarterstaves": "Staff", "Warstaves": "Staff", "Sceptres": "Sceptre", "Spears": "Spear", "Flails": "Flail",
    "Daggers": "Dagger", "Claws": "Claw", "Talismans": "Talisman", "Traps": "TrapTool",
    "One Hand Maces": "One Hand Mace", "Two Hand Maces": "Two Hand Mace",
    "One Hand Swords": "One Hand Sword", "Two Hand Swords": "Two Hand Sword",
    "One Hand Axes": "One Hand Axe", "Two Hand Axes": "Two Hand Axe",
    "Shields": "Shield", "Bucklers": "Shield", "Foci": "Focus",
    "Helmets": "Helmet", "Body Armours": "Body Armour", "Gloves": "Gloves", "Boots": "Boots",
    "Rings": "Ring", "Amulets": "Amulet", "Belts": "Belt",
    "Life Flasks": "Flask", "Mana Flasks": "Flask", "Charms": "Charm", "Jewels": "Jewel",
    "Waystones": "Waystone", "Relics": "Relic", "Tablet": "Tablet", "Tablets": "Tablet",
}
# Stored in the stash, but never worn: no slot, no gear tiers, no part in comparisons.
NOT_WORN = {"Waystone", "Relic", "Tablet"}
TWO_HANDED = {"Bow", "Crossbow", "Staff", "Two Hand Mace", "Two Hand Sword", "Two Hand Axe", "Talisman"}
OFF_HAND = {"Quiver", "Shield", "Focus"}
ARMOUR = {"Helmet", "Body Armour", "Gloves", "Boots", "Belt", "Amulet"}

# Equipment slots (Path of Building slot names) each item type can go in.
def slots_for_type(item_type: str | None, sub_type: str | None = None) -> list[str]:
    if not item_type:
        return []
    if item_type in ARMOUR:
        return [item_type]
    if item_type == "Ring":
        return ["Ring 1", "Ring 2"]
    if item_type in OFF_HAND:
        return ["Weapon 2", "Weapon 2 Swap"]
    if item_type == "Flask":
        return ["Flask 2"] if sub_type == "Mana" else ["Flask 1"]
    if item_type == "Charm":
        return ["Charm 1", "Charm 2", "Charm 3"]
    if item_type in NOT_WORN | {"Jewel", "Transcendent Limb"}:
        return []
    return ["Weapon 1", "Weapon 1 Swap"]  # every weapon; one-handed ones may also go in the off hand


def category(item_type: str | None) -> str | None:
    if not item_type:
        return None
    if item_type in ("Ring", "Amulet", "Belt"):
        return "jewellery"
    if item_type in ("Helmet", "Body Armour", "Gloves", "Boots"):
        return "armour"
    if item_type in OFF_HAND:
        return "offhand"
    if item_type in ("Flask", "Charm"):
        return "flask"
    if item_type == "Jewel":
        return "jewel"
    if item_type in NOT_WORN:
        return item_type.lower()
    if item_type == "Transcendent Limb":
        return "other"
    return "weapon"


EQUIPMENT_RARITIES = {"NORMAL", "MAGIC", "RARE", "UNIQUE"}
FLAGS = {"Corrupted", "Unidentified", "Mirrored", "Sanctified", "Twice Corrupted", "Unmodifiable", "Split"}
MOD_SUFFIX = re.compile(r"\s+\((implicit|rune|enchant|crafted|fractured|desecrated|augmented|mutated)\)$")
ADV_HEADER = re.compile(r"^\{\s*(?P<body>.*?)\s*\}$")
ADV_RANGE = re.compile(r"(?<![\w.])(-?\d+(?:\.\d+)?)\((-?\d+(?:\.\d+)?)[-–](-?\d+(?:\.\d+)?)\)")
PROPERTY = re.compile(r"^(?P<key>[A-Z][A-Za-z' ]{1,40}): (?P<value>.+)$")
REQUIRES = re.compile(r"^Requires:?\s*(?P<rest>.*)$")
REQ_PART = re.compile(r"^(?:Level\s+(?P<level>\d+)|(?P<val>\d+)\s+(?P<attr>Str|Dex|Int|Strength|Dexterity|Intelligence))$")
PROPERTY_TAGS = re.compile(r"\s+\((?:augmented|unmet)\)")
FLASK_PROPERTY = re.compile(r"^(Recovers |Consumes |Currently has |Lasts |Used when |Cannot be Used)")
USAGE_HINT = re.compile(r"^(Right click|Place into|Can only hold charges|Travel to|Use the |"
                        r"Can be used in a (?:personal )?Map Device|Place this item on the Relic Altar)")
USES_REMAINING = re.compile(r"^(\d+) uses? remaining$")
# PoB's base list has no relics or tablets. Their base is the word before the type ("Vase Relic").
NOT_WORN_BASE = {"Relic": re.compile(r"\b\w+ Relic\b"), "Tablet": re.compile(r"\b\w+ (?:Precursor )?Tablet\b")}
# A line in the item's own language would have "Rarity:" in English only on English clients.
NON_ENGLISH_HINT = re.compile(r"^(Rareté|Seltenheit|Raridade|Редкость|Rareza|稀有度|희귀도|ความหายาก|Rarità|レアリティ)\s*:", re.M)

ATTR_KEYS = {"Str": "str", "Strength": "str", "Dex": "dex", "Dexterity": "dex", "Int": "int", "Intelligence": "int"}
_KNOWN_PROPERTIES = {
    "Quality", "Physical Damage", "Elemental Damage", "Fire Damage", "Cold Damage", "Lightning Damage", "Chaos Damage",
    "Critical Hit Chance", "Attacks per Second", "Reload Time", "Armour", "Evasion Rating", "Energy Shield", "Ward",
    "Runic Ward", "Block chance", "Chance to Block", "Spirit", "Charm Slots", "Limited to", "Radius", "Stack Size",
    "Level", "Experience", "Grants Skill",
    "Monster Level", "Revives Available", "Item Rarity", "Waystone Drop Chance",
}


class ItemTextError(ValueError):
    pass


def normalize_text(text: str) -> str:
    """Line endings and surrounding blanks only: the text is otherwise kept exactly."""
    text = (text or "").replace("﻿", "").replace("\r\n", "\n").replace("\r", "\n")
    return "\n".join(line.rstrip() for line in text.strip().split("\n"))


def _sections(text: str) -> list[list[str]]:
    out: list[list[str]] = [[]]
    for line in text.split("\n"):
        line = line.strip()
        if SEPARATOR.match(line):
            out.append([])
        elif line:
            out[-1].append(line)
    return [s for s in out if s]


def _int(v: str | None) -> int | None:
    try:
        return int(v) if v is not None else None
    except ValueError:
        return None


def _parse_requirements(rest: str, req: dict[str, Any]) -> None:
    rest = rest.replace("(unmet)", "").replace("(augmented)", "")
    for part in (p.strip() for p in rest.split(",")):
        part = re.sub(r"\s+", " ", part)
        m = REQ_PART.match(part)
        if not m:
            continue
        if m.group("level"):
            req["level"] = int(m.group("level"))
        else:
            req[ATTR_KEYS[m.group("attr")]] = int(m.group("val"))


def _mod_entry(line: str, kind: str, meta: dict[str, Any] | None) -> dict[str, Any]:
    text = line
    tags: list[str] = []
    while (m := MOD_SUFFIX.search(text)):
        tags.insert(0, m.group(1))
        text = text[:m.start()]
    ranges = [(float(a), float(b)) for _, a, b in ADV_RANGE.findall(text)]
    text = ADV_RANGE.sub(r"\1", text)
    if "implicit" in tags:
        kind = "implicit"
    elif "rune" in tags:
        kind = "rune"
    elif "enchant" in tags:
        kind = "enchant"
    entry: dict[str, Any] = {"text": text, "kind": kind}
    extra = [t for t in tags if t not in ("implicit", "rune", "enchant")]
    if extra:
        entry["tags"] = extra
    if meta:
        entry.update({k: v for k, v in meta.items() if v is not None})
    if ranges:
        entry["ranges"] = ranges
    return entry


def _adv_meta(body: str) -> dict[str, Any]:
    """`Prefix Modifier "Tempered" (Tier: 5) — Damage, Physical` -> affix, name, tier, tags."""
    meta: dict[str, Any] = {}
    m = re.match(r"^(?P<kind>[A-Za-z ]+?) Modifier(?: \"(?P<name>[^\"]*)\")?(?: \((?:Tier|Rank): (?P<tier>\d+)\))?(?:\s*[—-]\s*(?P<tags>.*))?$", body)
    if m:
        meta["affix"] = m.group("kind").strip().lower()
        meta["affix_name"] = m.group("name")
        meta["tier"] = _int(m.group("tier"))
        if m.group("tags"):
            meta["mod_tags"] = [t.strip() for t in m.group("tags").split(",") if t.strip()]
    return meta


def _empty(raw: str, source: str) -> dict[str, Any]:
    return {
        "source": source, "parser_version": PARSER_VERSION, "raw": raw,
        "item_class": None, "type": None, "sub_type": None, "category": None, "slots": [],
        "rarity": None, "name": None, "base": None, "base_known": False,
        "item_level": None, "requirements": {}, "quality": None, "properties": {},
        "sockets": [], "mods": [], "granted_skills": [], "flags": [], "unknown_lines": [],
        "notes": [], "external_id": None, "warnings": [],
    }


def _finish(item: dict[str, Any], bases: BaseTypes | None) -> dict[str, Any]:
    if item["base"] and bases is not None:
        row = bases.get(item["base"])
        if row:
            item["base_known"] = True
            item["type"] = item["type"] or row["type"]
            item["sub_type"] = row["sub_type"]
    elif item["rarity"] == "MAGIC" and item["name"] and bases is not None:
        row = bases.find_in(item["name"])
        if row:  # the base type's name appears inside the magic name: evidence, not a guess
            item["base"], item["base_known"] = row["name"], True
            item["type"] = item["type"] or row["type"]
            item["sub_type"] = row["sub_type"]
    if item["base"] is None and item["name"] and item["type"] in NOT_WORN_BASE:
        m = NOT_WORN_BASE[item["type"]].search(item["name"])
        item["base"] = m.group(0) if m else None
    if item["type"] is None and item["base"] is None and item["rarity"] == "MAGIC":
        item["warnings"].append("base_unknown")
    if item["type"] == "Flask" and item["sub_type"] is None and item["item_class"]:
        item["sub_type"] = "Mana" if item["item_class"].startswith("Mana") else "Life"
    item["slots"] = slots_for_type(item["type"], item["sub_type"])
    item["category"] = category(item["type"])
    q = item["properties"].get("Quality")
    if q:
        m = re.search(r"([+-]?\d+)", q)
        item["quality"] = int(m.group(1)) if m else None
    item["implicits"] = [m["text"] for m in item["mods"] if m["kind"] == "implicit"]
    item["explicits"] = [m["text"] for m in item["mods"] if m["kind"] == "explicit"]
    item["runes"] = [m["text"] for m in item["mods"] if m["kind"] == "rune"]
    item["enchants"] = [m["text"] for m in item["mods"] if m["kind"] == "enchant"]
    item["corrupted"] = "Corrupted" in item["flags"] or "Twice Corrupted" in item["flags"]
    item["unidentified"] = "Unidentified" in item["flags"]
    item["is_equipment"] = item["rarity"] in EQUIPMENT_RARITIES and bool(item["slots"])
    item["fingerprint"] = fingerprint(item)
    return item


# ---------------------------------------------------------------- game clipboard


def looks_like_item(text: str) -> bool:
    """Cheap structural check before anything is kept: game item text or PoB item text."""
    if not text or len(text) > MAX_TEXT:
        return False
    head = normalize_text(text)[:400]
    lines = head.split("\n")
    first = [ln.strip() for ln in lines[:3]]
    if not any(ln.startswith("Rarity:") for ln in first):
        return False
    return "\n--------\n" in head + "\n" or any(ln.startswith("Implicits:") for ln in normalize_text(text).split("\n"))


def parse_game(text: str, bases: BaseTypes | None = None) -> dict[str, Any]:
    raw = normalize_text(text)
    if len(raw) > MAX_TEXT:
        raise ItemTextError("item text is too long")
    if NON_ENGLISH_HINT.search(raw):
        raise ItemTextError("only English game text is supported")
    item = _empty(raw, "game")
    sections = _sections(raw)
    if not sections:
        raise ItemTextError("empty text")

    head = sections[0]
    i = 0
    if head and head[0].startswith("Item Class:"):
        item["item_class"] = head[0].split(":", 1)[1].strip()
        item["type"] = ITEM_CLASSES.get(item["item_class"])
        i = 1
    if i >= len(head) or not head[i].startswith("Rarity:"):
        raise ItemTextError("not an item: no Rarity line")
    item["rarity"] = head[i].split(":", 1)[1].strip().upper()
    names = head[i + 1:]
    unidentified = any(ln in ("Unidentified",) for s in sections for ln in s)
    if item["rarity"] in ("RARE", "UNIQUE") and len(names) >= 2:
        item["name"], item["base"] = names[0], names[1]
        item["unknown_lines"] += names[2:]
    elif names:
        if item["rarity"] == "MAGIC":
            item["name"] = names[0]
        else:  # normal items, and unidentified rares/uniques, show only the base
            item["base"] = names[0]
            item["name"] = names[0] if item["rarity"] == "NORMAL" else None
        item["unknown_lines"] += names[1:]
    if item["rarity"] not in EQUIPMENT_RARITIES | {"CURRENCY", "GEM", "QUEST", "DIVINATION CARD"}:
        item["warnings"].append("unknown_rarity")

    seen_mods = False
    adv_meta: dict[str, Any] | None = None
    for s_idx, sec in enumerate(sections[1:], start=1):
        # Single-line sections with a known meaning.
        if len(sec) == 1 and sec[0] in FLAGS:
            item["flags"].append(sec[0])
            continue
        if all(ln in FLAGS for ln in sec):
            item["flags"] += sec
            continue
        if sec[0].startswith("Note:"):
            item["notes"] += sec
            continue
        if sec[0].startswith("Requires") or sec[0] == "Requirements:":
            for ln in sec:
                m = REQUIRES.match(ln)
                if m and ln != "Requirements:":
                    _parse_requirements(m.group("rest"), item["requirements"])
                elif ln != "Requirements:":
                    k, sep, v = ln.partition(": ")  # older block form: "Level: 16", "Dex: 38"
                    if sep and k == "Level":
                        item["requirements"]["level"] = _int(re.sub(r"\D", "", v))
                    elif sep and k in ATTR_KEYS:
                        item["requirements"][ATTR_KEYS[k]] = _int(re.sub(r"\D", "", v))
                    else:
                        item["unknown_lines"].append(ln)
            continue
        if sec[0].startswith("Item Level:"):
            item["item_level"] = _int(sec[0].split(":", 1)[1].strip())
            item["unknown_lines"] += sec[1:]
            continue
        if sec[0].startswith("Sockets:"):
            item["sockets"] = sec[0].split(":", 1)[1].split()
            item["unknown_lines"] += sec[1:]
            continue
        if all(ln.startswith("Grants Skill:") for ln in sec):
            item["granted_skills"] += [ln.split(":", 1)[1].strip() for ln in sec]
            continue
        # Property block (right after the header, "Key: value" lines).
        if not seen_mods and all(PROPERTY.match(ln) for ln in sec) and any(PROPERTY.match(ln).group("key") in _KNOWN_PROPERTIES for ln in sec):
            for ln in sec:
                m = PROPERTY.match(ln)
                item["properties"][m.group("key")] = PROPERTY_TAGS.sub("", m.group("value")).strip()
            continue
        if not seen_mods and all(FLASK_PROPERTY.match(ln) for ln in sec):
            item["properties"]["Flask"] = list(sec)
            continue
        if USAGE_HINT.match(sec[0]):
            continue  # how-to-use text the game adds to some items
        # A section of only parenthesised lines is reminder text.
        if all(ln.startswith("(") and ln.endswith(")") for ln in sec):
            continue
        # Mod sections. Uniques end with flavour text after their mods; other items do not have any.
        tagged = [ln for ln in sec if MOD_SUFFIX.search(ln) or ADV_HEADER.match(ln)]
        is_plain = not tagged
        explicit_done = any(m["kind"] == "explicit" for m in item["mods"])
        if is_plain and explicit_done:
            if item["rarity"] == "UNIQUE":
                item.setdefault("flavour", []).extend(sec)
            else:
                item["unknown_lines"] += sec
            continue
        seen_mods = True
        for ln in sec:
            am = ADV_HEADER.match(ln)
            if am:
                adv_meta = _adv_meta(am.group("body"))
                continue
            if ln.startswith("(") and ln.endswith(")"):
                continue  # reminder text in advanced copy
            if ln.startswith("Grants Skill:"):
                item["granted_skills"].append(ln.split(":", 1)[1].strip())
                continue
            uses = USES_REMAINING.match(MOD_SUFFIX.sub("", ln)) if item["type"] == "Tablet" else None
            if uses:  # counts down with every map: a property, so the tablet keeps its fingerprint
                item["properties"]["Uses Remaining"] = uses.group(1)
                continue
            kind = "explicit"
            if adv_meta and adv_meta.get("affix") in ("implicit",):
                kind = "implicit"
            item["mods"].append(_mod_entry(ln, kind, adv_meta if adv_meta else None))
    if unidentified and item["rarity"] in ("RARE", "UNIQUE") and not item["name"]:
        item["warnings"].append("unidentified")
    return _finish(item, bases)


# ---------------------------------------------------------------- Path of Building item text

_POB_TAG = re.compile(r"^\{([^}]*)\}")
_POB_HEADER_KEYS = {"Unique ID", "Item Level", "LevelReq", "Quality", "Sockets", "Rune", "Implicits", "Radius",
                    "Limited to", "League", "Source", "Variant", "Selected Variant", "Has Alt Variant",
                    "Selected Alt Variant", "Catalyst", "CatalystQuality", "Talisman Tier", "Crafted",
                    "Prefix", "Suffix", "Has Variants", "Requires"}


def parse_pob(text: str, bases: BaseTypes | None = None) -> dict[str, Any]:
    """An `<Item>` text from a Path of Building save (PoB's own format, see Classes/Item.lua BuildRaw)."""
    raw = normalize_text(text)
    item = _empty(raw, "pob")
    lines = [ln.strip() for ln in raw.split("\n") if ln.strip()]
    i = 0
    if lines and lines[0].startswith("Rarity:"):
        item["rarity"] = lines[0].split(":", 1)[1].strip().upper()
        i = 1
    if item["rarity"] in ("RARE", "UNIQUE") and len(lines) > i + 1:
        item["name"], item["base"] = lines[i], lines[i + 1]
        i += 2
    elif len(lines) > i:
        item["name"] = lines[i]
        item["base"] = lines[i] if item["rarity"] == "NORMAL" else None
        i += 1
    implicit_count = None
    while i < len(lines):
        ln = lines[i]
        i += 1
        key, sep, val = ln.partition(": ")
        if ln.startswith("Implicits:"):
            implicit_count = _int(ln.split(":", 1)[1].strip()) or 0
            break
        if not sep:
            if ln in FLAGS:
                item["flags"].append(ln)
            else:
                item["unknown_lines"].append(ln)
            continue
        if key == "Unique ID":
            item["external_id"] = val.strip()
        elif key == "Item Level":
            item["item_level"] = _int(val)
        elif key == "LevelReq":
            item["requirements"]["level"] = _int(val)
        elif key == "Sockets":
            item["sockets"] = val.replace("-", " ").split()
        elif key == "Rune":
            item.setdefault("rune_names", []).append(val.strip())
        elif key in ("Quality", "Armour", "Evasion", "Energy Shield", "Ward", "Spirit", "Radius", "Limited to",
                     "Physical Damage", "Critical Hit Chance", "Attacks per Second"):
            item["properties"][key] = val.strip()
        elif key in _POB_HEADER_KEYS:
            item["properties"].setdefault("pob", {})[key] = val.strip()
        else:
            item["unknown_lines"].append(ln)
    if implicit_count is None:
        item["warnings"].append("no_implicits_line")
        return _finish(item, bases)
    for n, ln in enumerate(lines[i:]):
        if ln in FLAGS:
            item["flags"].append(ln)
            continue
        tags = []
        while (m := _POB_TAG.match(ln)):
            tags.append(m.group(1).split(":", 1)[0])
            ln = ln[m.end():]
        ln = ln.strip()
        kind = "implicit" if n < implicit_count else "explicit"
        if "rune" in tags:
            kind = "rune"
        elif "enchant" in tags:
            kind = "enchant"
        entry: dict[str, Any] = {"text": ln, "kind": kind}
        other = [t for t in tags if t in ("crafted", "fractured", "desecrated", "mutated", "custom")]
        if other:
            entry["tags"] = other
        item["mods"].append(entry)
    return _finish(item, bases)


# ---------------------------------------------------------------- dispatch, identity


def is_pob_format(text: str) -> bool:
    raw = normalize_text(text)
    return "--------" not in raw and any(ln.strip().startswith("Implicits:") for ln in raw.split("\n"))


def parse(text: str, bases: BaseTypes | None = None) -> dict[str, Any]:
    """Game clipboard text or Path of Building item text, whichever it is."""
    if not text or not text.strip():
        raise ItemTextError("empty text")
    if len(text) > MAX_TEXT:
        raise ItemTextError("item text is too long")
    return parse_pob(text, bases) if is_pob_format(text) else parse_game(text, bases)


def _canon(s: str) -> str:
    return re.sub(r"\s+", " ", s.strip().lower())


def fingerprint(item: dict[str, Any]) -> str:
    """Same physical item -> same value, whether copied normally, with Ctrl+Alt+C, or again later.

    Rolls, quality, sockets and runes are part of it; mod order, whitespace and annotations such as
    "(unmet)" (which depend on the character) are not. Equal fingerprints mean "possibly the same
    item", never proof: two identical drops are possible.
    """
    mods = sorted(f"{m['kind']}|{_canon(m['text'])}" for m in item.get("mods") or [])
    parts = [
        item.get("rarity") or "", _canon(item.get("name") or ""), _canon(item.get("base") or ""),
        str(item.get("item_level") or ""), str(item.get("quality") or ""), " ".join(item.get("sockets") or []),
        "\n".join(mods), ",".join(sorted(f for f in item.get("flags") or [] if f != "Unidentified")),
    ]
    return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()


def summary(item: dict[str, Any]) -> dict[str, Any]:
    """The fields lists and MCP need, without the original text."""
    keep = ("name", "base", "rarity", "type", "category", "slots", "item_level", "requirements", "quality", "properties",
            "sockets", "implicits", "explicits", "runes", "enchants", "granted_skills", "flags", "corrupted",
            "unknown_lines", "warnings")
    return {k: item.get(k) for k in keep}


# ---------------------------------------------------------------- base types (game data)


class BaseTypes:
    """Base item names from the game data table (`item_bases`), for type and slot lookups."""

    def __init__(self, rows: list[sqlite3.Row] | list[dict[str, Any]]):
        self.by_name = {r["name"]: dict(r) for r in rows}
        # Longest names first so "Colossal Mana Flask" wins over "Mana Flask".
        self._ordered = sorted(self.by_name.values(), key=lambda r: -len(r["name"]))

    @classmethod
    def load(cls, conn: sqlite3.Connection) -> BaseTypes:
        try:
            rows = conn.execute("SELECT name, type, sub_type, req_level, req_str, req_dex, req_int FROM item_bases").fetchall()
        except sqlite3.OperationalError:
            rows = []
        return cls(rows)

    def __bool__(self) -> bool:
        return bool(self.by_name)

    def get(self, name: str) -> dict[str, Any] | None:
        return self.by_name.get(name)

    def find_in(self, magic_name: str) -> dict[str, Any] | None:
        for row in self._ordered:
            n = row["name"]
            idx = magic_name.find(n)
            if idx >= 0:
                before = magic_name[idx - 1] if idx > 0 else " "
                after = magic_name[idx + len(n)] if idx + len(n) < len(magic_name) else " "
                if before == " " and after == " ":
                    return row
        return None
