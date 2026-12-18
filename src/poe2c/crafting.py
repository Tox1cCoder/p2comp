"""Crafting reference for the assistant: regular currency, Abyss desecration and the 1.0 league's
reforging materials (Conquerors of Wraeclast), as short facts with how sure each one is.

Kept by hand from web guides (checked 2026-12-18, patch 1.0.0c); Path of Building's data only has
the item names, and uses the names from before 1.0.0c. `confidence`: "confirmed" (several guides
or patch notes agree), "reported" (one guide or player reports), "unverified" (no source read).
Prices move all league: none are given here.
"""

from __future__ import annotations

from typing import Any

CHECKED = "2026-12-18"
PATCH = "1.0.0c"
LEAGUE = "Conquerors of Wraeclast"
SOURCES = [
    "https://poexile.com/factions/guide/reforging/",
    "https://pathofexile.gg/conquerors-of-wraeclast-reforging-guide/",
    "https://timesaver.gg/blog/poe2-reforging-crimson-iron-bloodvials-1-0",
    "https://metabot.gg/en/path-of-exile-2/guides/crafting-guide",
    "https://outputlag.com/news/path-of-exile-2s-1-0-0c-patch-breaks-loot-filters-by-renaming-three-currencies-but-neversink-already-has-the-fix/",
]

# Item families as the materials name them; itemtext types map onto them with `family`.
WEAPON, ARMOUR, JEWELLERY, JEWEL = "weapon", "armour", "jewellery", "jewel"


def family(item_type: str | None) -> str | None:
    if item_type in ("Ring", "Amulet"):
        return JEWELLERY
    if item_type in ("Helmet", "Body Armour", "Gloves", "Boots", "Belt", "Shield", "Focus"):
        return ARMOUR
    if item_type == "Jewel":
        return JEWEL
    if item_type in (None, "Flask", "Charm", "Transcendent Limb"):
        return None
    return WEAPON  # every weapon and the quiver


REFORGING = {
    "how": ("Right-click a material, click a Rare item, pick a modifier: it gets a Forgemark. At the Reforging "
            "Bench (Varric, unlocked by the Act 1 quest 'Forged in Blood') reforge the item: every Forgemark "
            "becomes a random Fractured (locked) modifier of the same item. Mark only modifiers you would "
            "remove anyway."),
    "rules": [
        ("One reforge per item; several Forgemarks are reforged together.", "reported"),
        ("An item that already has a Fractured modifier cannot be marked (so no reforge after a Fracturing "
         "Orb, and no Fracturing Orb after a reforge).", "reported"),
        ("Desecrated modifiers cannot be Fractured: do not mark them.", "confirmed"),
        ("Basic materials (Crimson Iron, Scarlet Hide, Vermilion Gold) work on items up to item level 64.", "confirmed"),
        ("Greater materials give a new modifier of modifier level 35+, Perfect ones of level 50+ (like Greater "
         "and Perfect Exalted Orbs); the item level must allow such modifiers.", "confirmed"),
        ("Corrupted items: not covered by any guide; assume no.", "unverified"),
    ],
}

# name, also known as, family, kind, item level rule, what it does, confidence
MATERIALS: list[dict[str, Any]] = [
    {"name": "Crimson Iron", "family": WEAPON, "kind": "forgemark", "ilvl_max": 64,
     "does": "Forgemark on a weapon or quiver modifier", "confidence": "confirmed"},
    {"name": "Sanguine Iron", "family": WEAPON, "kind": "forgemark", "min_mod_level": 35,
     "does": "Greater Forgemark (new modifier level 35+) on a weapon or quiver", "confidence": "confirmed"},
    {"name": "Sovereign Iron", "family": WEAPON, "kind": "forgemark", "min_mod_level": 50,
     "does": "Perfect Forgemark (new modifier level 50+) on a weapon or quiver", "confidence": "confirmed"},
    {"name": "Scarlet Hide", "family": ARMOUR, "kind": "forgemark", "ilvl_max": 64,
     "does": "Forgemark on an armour piece or belt", "confidence": "confirmed"},
    {"name": "Incurable Hide", "family": ARMOUR, "kind": "forgemark", "min_mod_level": 35,
     "does": "Greater Forgemark on an armour piece or belt (reported on shields and foci too)", "confidence": "confirmed"},
    {"name": "Undying Hide", "family": ARMOUR, "kind": "forgemark", "min_mod_level": 50,
     "does": "Perfect Forgemark on an armour piece or belt", "confidence": "confirmed"},
    {"name": "Vermilion Gold", "family": JEWELLERY, "kind": "forgemark", "ilvl_max": 64,
     "does": "Forgemark on a ring or amulet", "confidence": "confirmed"},
    {"name": "Auric Gold", "family": JEWELLERY, "kind": "forgemark", "min_mod_level": 35,
     "does": "Greater Forgemark on a ring or amulet", "confidence": "confirmed"},
    {"name": "Eternal Gold", "family": JEWELLERY, "kind": "forgemark", "min_mod_level": 50,
     "does": "Perfect Forgemark on a ring or amulet", "confidence": "confirmed"},
    {"name": "Raw Bloodstone", "family": JEWEL, "kind": "forgemark",
     "does": "Forgemark on a Rare jewel", "confidence": "reported"},
    {"name": "Sanguar Resin", "aka": "Crimson Copper (before 1.0.0c)", "family": WEAPON, "kind": "upgrade", "ilvl_max": 35,
     "does": "Upgrading Forgemark: the reforge raises that weapon/quiver modifier by one tier (Acts 1-2 items)",
     "confidence": "confirmed"},
    {"name": "Sanguar Thread", "aka": "Crimson Leather (before 1.0.0c)", "family": ARMOUR, "kind": "upgrade", "ilvl_max": 35,
     "does": "Upgrading Forgemark: the reforge raises that armour/belt modifier by one tier (Acts 1-2 items)",
     "confidence": "confirmed"},
    {"name": "Sanguar Oil", "aka": "Crimson Silver (before 1.0.0c)", "family": JEWELLERY, "kind": "upgrade", "ilvl_max": 35,
     "does": "Upgrading Forgemark: the reforge raises that ring/amulet modifier by one tier (Acts 1-2 items)",
     "confidence": "confirmed"},
    {"name": "Bloodvial of Komaki", "family": WEAPON, "kind": "bloodmark", "ilvl_min": 65,
     "does": "Bloodmark in place of a chosen suffix of a weapon; reforged into a modifier of level 65+",
     "confidence": "reported"},
    {"name": "Bloodvial of Eldra", "family": ARMOUR, "kind": "bloodmark", "ilvl_min": 65,
     "does": "Bloodmark in place of a chosen suffix of an armour piece", "confidence": "reported"},
    {"name": "Bloodvial of Rithva", "family": JEWELLERY, "kind": "bloodmark", "ilvl_min": 65,
     "does": "Bloodmark in place of a chosen suffix of a ring or amulet", "confidence": "reported"},
    {"name": "Bloodvial of Sevira", "family": JEWELLERY, "kind": "bloodmark", "ilvl_min": 65,
     "does": "Bloodmark in place of a chosen suffix of an amulet or belt (guides disagree on rings)",
     "confidence": "reported"},
    {"name": "Bloodstone of Sevira", "family": JEWEL, "kind": "bloodmark",
     "does": "Bloodmark on a Rare jewel (no effect text in game)", "confidence": "reported"},
]
BLOODMARK_NOTES = [
    ("One Bloodmark per item; it replaces a suffix you choose; the new modifier is level 65+, so the item "
     "needs item level 65+.", "reported"),
    ("Which modifiers a Bloodmark can give is not documented; players report skill-specific ones.", "reported"),
    ("Bloodvials drop in the endgame (area level 75+, Sanguar castles / bosses).", "reported"),
]
NOT_CRAFTING = [("Mark of Silas", "castle item (Bloodmoon drains a castle's garrison), not a crafting material")]

DESECRATION = {
    "how": ("An Abyssal bone desecrates a Rare item: it gains an unrevealed Desecrated modifier, revealed at "
            "the Well of Souls (Act 2) by choosing one of three. It adds a modifier, so the item needs a free "
            "prefix or suffix."),
    "bones": [
        ("Jawbone", WEAPON, "weapon or quiver"),
        ("Rib", ARMOUR, "armour piece"),
        ("Collarbone", JEWELLERY, "ring, amulet (and belt)"),
        ("Cranium", JEWEL, "jewel"),
    ],
    "grades": [("Gnawed", "items up to item level 64"), ("Preserved", "any item level"),
               ("Ancient", "higher minimum modifier level")],
    "omens": ("Omen of the Sovereign / the Liege / the Blackblooded choose whose modifiers the reveal offers; "
              "Omen of Abyssal Echoes rerolls the three choices once; Sinistral / Dextral Necromancy make the "
              "bone add a prefix / suffix."),
    "confidence": "reported",  # desecration is confirmed in 1.0; bone level caps come from 0.x guides
}

CORE_CURRENCY: list[tuple[str, str]] = [
    ("Orb of Transmutation / Augmentation", "Normal -> Magic with one modifier / add the second modifier to a Magic item"),
    ("Regal Orb", "Magic -> Rare, adds one modifier"),
    ("Orb of Alchemy", "Normal -> Rare with four modifiers"),
    ("Exalted Orb", "adds a random modifier to a Rare with a free affix"),
    ("Chaos Orb", "removes a random modifier and adds a new one"),
    ("Orb of Annulment", "removes a random modifier"),
    ("Divine Orb", "rerolls the numbers of every modifier"),
    ("Fracturing Orb", "locks a random modifier of a Rare that has at least 4 modifiers"),
    ("Vaal Orb", "corrupts: unpredictable, no crafting afterwards"),
    ("Greater / Perfect orbs", "Transmutation, Augmentation, Regal, Exalted, Chaos with a minimum modifier level (35 / 50)"),
    ("Essences", "Magic -> Rare with a guaranteed modifier; Perfect Essence swaps a random modifier of a Rare for it"),
    ("Omens", "Sinistral / Dextral Exaltation (Exalted adds a prefix / suffix), Greater Exaltation (two modifiers), "
              "Sinistral / Dextral Annulment (Annulment removes a prefix / suffix), Whittling (Chaos removes the "
              "lowest-level modifier)"),
]
CORE_NOTE = "Core currency rules since 0.x; names and effects as of 1.0 were not re-checked one by one."


def materials_for(fam: str | None, kind: str | None = None) -> list[dict[str, Any]]:
    return [m for m in MATERIALS if (fam is None or m["family"] == fam) and (kind is None or m["kind"] == kind)]


def forgemark_choice(fam: str, item_level: int | None) -> list[str]:
    """Forgemark materials usable on an item of this family and item level, cheapest first."""
    out = []
    for m in materials_for(fam, "forgemark"):
        if m.get("ilvl_max") and item_level and item_level > m["ilvl_max"]:
            continue
        if m.get("min_mod_level") and item_level and item_level < m["min_mod_level"]:
            continue
        out.append(m["name"])
    return out


def bone_for(fam: str | None, item_level: int | None) -> str | None:
    bone = next((b for b, f, _ in DESECRATION["bones"] if f == fam), None)
    if bone is None:
        return None
    return f"Gnawed {bone}" if item_level is not None and item_level <= 64 else f"Preserved / Ancient {bone}"


def reference(item_type: str | None = None) -> dict[str, Any]:
    """The whole reference, or only what applies to one item type (e.g. "Boots", "Bow", "Ring")."""
    fam = family(item_type) if item_type else None
    mats = materials_for(fam)
    if item_type and fam is None:
        mats = []
    return {
        "checked": CHECKED, "patch": PATCH, "league": LEAGUE, "sources": SOURCES,
        "confidence_levels": "confirmed: several guides or patch notes agree; reported: one guide or player "
                             "reports; unverified: no source read",
        "league_reforging": {**REFORGING, "rules": [{"rule": r, "confidence": c} for r, c in REFORGING["rules"]],
                             "materials": mats,
                             "bloodmarks": [{"rule": r, "confidence": c} for r, c in BLOODMARK_NOTES],
                             "not_crafting": [{"name": n, "what": w} for n, w in NOT_CRAFTING]},
        "desecration": {k: v for k, v in DESECRATION.items() if k != "bones"} | {
            "bones": [{"bone": b, "for": what} for b, f, what in DESECRATION["bones"] if fam is None or f == fam]},
        "core_currency": [{"name": n, "does": d} for n, d in CORE_CURRENCY],
        "core_note": CORE_NOTE,
        **({"item_type": item_type, "family": fam} if item_type else {}),
    }
