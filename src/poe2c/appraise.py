"""Is this item worth listing on the market? A quick, price-free read of an item's modifier tiers.

The verdict is a heuristic from tiers (modtiers) and a short hand-kept list of modifier groups that
buyers look for. It knows no prices: "sell" means "worth checking the trade site and listing", not a
value. Craft hints name the regular currency and the league's reforging materials (crafting) that fit
the item's state.
"""

from __future__ import annotations

import re
import sqlite3
from typing import Any

from . import crafting, itemtext, modtiers

# Groups buyers pay for at high tiers (Path of Building group names; prefixes match families).
PREMIUM = re.compile(
    r"SkillGemLevel|SkillGemLevels$|^MovementVelocity$|Spirit|^IncreasedLife$|^MaximumLifeIncreasePercent$"
    r"|EnergyShield(Percent)?$|^LocalEnergyShield$|Resist(ance|ances)?$|^LocalPhysicalDamage(Percent)?$"
    r"|^LocalIncreasedPhysicalDamagePercentAndAccuracy$|^Local(Fire|Cold|Lightning)Damage$"
    r"|^IncreasedWeaponElementalDamagePercent$|AttackSpeed$|^IncreasedCastSpeed$|CriticalStrike(Chance|Multiplier)$"
    r"|^SpellDamage$|MoreSpellDamage|^DamageGainedAs|^ItemFoundRarityIncrease|^Additional(Arrow|Projectile)"
    r"|^AdditionalAmmo$|^DamageWithBowSkills$|^Local(EvasionRating|PhysicalDamageReductionRating)IncreasePercent$"
    r"|^LocalEvasionRatingIncreasePercent$|^LocalPhysicalDamageReductionRatingPercent$"
    r"|^Local(Armour|Evasion)And(Evasion|EnergyShield)(AndEnergyShield)?$")
# Groups that add nothing to a price.
LOW = re.compile(
    r"LightRadius|^StunThreshold$|AttributeRequirements|GainedFromEnemyDeath|^LifeGainPerTarget|^ThornsPhysical"
    r"|^Reduced(Chill|Freeze|Shock|Burn|Bleed|Poison)Duration$|^LocalStunDamageIncrease$|^(Local)?Accuracy"
    r"|^IncreasedAccuracy$|^LocalAccuracyRating$|^LifeRegeneration$|^ManaRegeneration$")


def value_class(group: str) -> str:
    if LOW.search(group):
        return "low"
    if PREMIUM.search(group):
        return "premium"
    return "normal"


def grade(line: dict[str, Any]) -> str | None:
    """top: the best tier the base can roll; high: the second one (of four or more)."""
    if line["tier"] == 1:
        return "top"
    if line["tier"] == 2 and line["tiers"] >= 4:
        return "high"
    return None


POINTS = {("premium", "top"): 3, ("premium", "high"): 2, ("normal", "top"): 2, ("normal", "high"): 1}


def _verdict(item: dict[str, Any], lines: list[dict[str, Any]]) -> dict[str, Any]:
    rarity = item.get("rarity")
    if item.get("unidentified"):
        return {"level": "unknown", "why": "unidentified: identify it and copy it again"}
    if rarity == "UNIQUE":
        return {"level": "check_price", "why": "unique: the price depends on the name and its rolls, check the trade site"}
    if rarity not in ("MAGIC", "RARE"):
        if rarity == "NORMAL" and (item.get("item_level") or 0) >= 82:
            return {"level": "check_price", "why": f"item level {item['item_level']} base: can roll every top tier"}
        return {"level": "low", "why": "no modifiers to price"}
    score = sum(POINTS.get((ln["value"], ln["grade"]), 0) for ln in lines)
    premium = [ln for ln in lines if ln["value"] == "premium" and ln["grade"]]
    good = [ln for ln in lines if ln["grade"] and ln["value"] != "low"]
    names = ", ".join(_short(ln) for ln in good[:4])
    if score >= 6 or len(premium) >= 2:
        return {"level": "sell", "why": f"{len(good)} top/high-tier wanted lines: {names}"}
    if score >= 3 or any(ln["grade"] == "top" and ln["value"] == "premium" for ln in lines):
        return {"level": "check_price", "why": f"some good lines: {names}"}
    return {"level": "low", "why": "no wanted line at a top or second tier"}


def _short(line: dict[str, Any]) -> str:
    return re.sub(r"\s+", " ", line["text"])[:48]


def _weak(line: dict[str, Any]) -> bool:
    """Low-value, or in the lower half of what the item level allows."""
    best = line.get("best_tier_at_ilvl") or 1
    return line["value"] == "low" or line["tier"] - best + 1 > max(2, (line["tiers"] - best + 2) // 2)


def craft_hints(item: dict[str, Any], rated: dict[str, Any], lines: list[dict[str, Any]]) -> list[str]:
    """At most four short ideas that fit the item's state."""
    rarity, ilvl = item.get("rarity"), item.get("item_level")
    fam = crafting.family(item.get("type"))
    if item.get("corrupted") or rarity not in ("MAGIC", "RARE") or fam is None:
        return ["corrupted: no more crafting"] if item.get("corrupted") else []
    hints: list[str] = []
    open_ = rated.get("open") or {}
    # Worth building on: a wanted line near the best its item level allows (a levelling item counts too).
    good = [ln for ln in lines if ln["value"] != "low"
            and (ln["grade"] or ln["tier"] <= (ln.get("best_tier_at_ilvl") or 1) + 1)]
    weak = [ln for ln in lines if _weak(ln) and "desecrated" not in ln.get("marks", [])]
    fractured = any("fractured" in ln.get("marks", []) for ln in lines)
    free = [k for k in ("prefix", "suffix") if open_.get(k)]

    if rarity == "MAGIC":
        if good:
            hints.append("Regal Orb (or Augmentation first if one affix is free) to keep the good line on a Rare")
        return hints
    if free and good:
        omen = {"prefix": "Sinistral", "suffix": "Dextral"}
        which = " / ".join(f"{omen[k]} Exaltation for a {k}" for k in free)
        hints.append(f"Exalted Orb on the free {' and '.join(free)} (Omen of {which})")
        bone = crafting.bone_for(fam, ilvl)
        if bone:
            hints.append(f"{bone}: desecrated modifier in a free slot, revealed at the Well of Souls (1 of 3)")
    if weak and good and not fractured:
        mats = crafting.forgemark_choice(fam, ilvl)
        if mats:
            names = ", ".join(_short(ln) for ln in weak[:3])
            hints.append(f"Reforge: {' / '.join(mats)} on {names}, then Varric's bench turns each mark into a "
                         "random fractured modifier (one reforge per item)")
        weak_suffix = [ln for ln in weak if ln["affix"] == "suffix"]
        vials = [m["name"] for m in crafting.materials_for(fam, "bloodmark") if fam != crafting.JEWEL]
        if weak_suffix and ilvl and ilvl >= 65 and vials:
            hints.append(f"{' or '.join(vials)}: Bloodmark on the weak suffix (level 65+ modifier, one per item)")
    if ilvl and ilvl <= 35 and not fractured:
        up = crafting.materials_for(fam, "upgrade")
        target = next((ln for ln in good if ln["tier"] > 1 and ln not in weak), None)  # never a line marked to go
        if up and target:
            hints.append(f"{up[0]['name']} on {_short(target)}: the reforge raises it one tier")
    if not free and weak and not hints:
        hints.append("Chaos Orb with Omen of Whittling (removes the lowest-level modifier) or Annulment with a "
                     "Sinistral / Dextral Annulment omen")
    low_roll = [ln for ln in good if ln["grade"] and ln.get("roll") is not None and ln["roll"] < 0.5]
    if low_roll:
        hints.append(f"Divine Orb: {len(low_roll)} good line(s) rolled low in their tier")
    return hints[:4]


def appraise_parsed(tbl: modtiers.ModTable, item: dict[str, Any]) -> dict[str, Any]:
    if item.get("type") in itemtext.NOT_WORN:
        reason = f"no tier data for this item type ({item['type']})"
        return {"verdict": {"level": "unknown", "why": reason}, "lines": [], "unrated": [], "open": None,
                "craft": [], "source": None, "reason": reason}
    rated = modtiers.rate(tbl, item)
    lines = []
    for ln in rated["lines"]:
        lines.append({**ln, "value": value_class(ln["group"]), "grade": grade(ln)})
    verdict = _verdict(item, lines)
    if rated.get("reason") and item.get("rarity") in ("MAGIC", "RARE"):
        verdict = {"level": "unknown", "why": rated["reason"]}
    out = {"verdict": verdict, "lines": lines, "unrated": rated["unrated"], "open": rated.get("open"),
           "craft": craft_hints(item, rated, lines), "source": rated["source"]}
    if rated.get("reason"):
        out["reason"] = rated["reason"]
    return out


def appraise(conn: sqlite3.Connection, text: str) -> dict[str, Any]:
    item = itemtext.parse(text, itemtext.BaseTypes.load(conn))
    return {"item": item, **appraise_parsed(modtiers.table(conn), item)}


# ---------------------------------------------------------------- compact views


def line_label(ln: dict[str, Any]) -> str:
    mark = {"top": "★ ", "high": "☆ "}.get(ln["grade"] or "", "")
    roll = f", roll {round(ln['roll'] * 100)}%" if ln.get("roll") is not None else ""
    extra = "".join(f", {m}" for m in ln.get("marks", [])) + (", approx" if ln.get("approximate") else "")
    return f"{mark}T{ln['tier']}/{ln['tiers']} {ln['affix'][0].upper()} {_short(ln)}{roll}{extra}"


def compact(app: dict[str, Any]) -> dict[str, Any]:
    """What the chat needs: one string per line, the verdict, free affixes and craft ideas."""
    it = app["item"]
    out: dict[str, Any] = {
        "item": " · ".join(str(x) for x in (it.get("name"), it.get("base") if it.get("base") != it.get("name") else None,
                                            (it.get("rarity") or "").title(), f"ilvl {it.get('item_level')}" if it.get("item_level") else None,
                                            "corrupted" if it.get("corrupted") else None) if x),
        "verdict": app["verdict"],
        "lines": [line_label(ln) for ln in app["lines"]],
    }
    if app.get("unrated"):
        out["unrated"] = [u["text"] for u in app["unrated"]]
    if app.get("open") is not None:
        out["open"] = app["open"]
    if app.get("craft"):
        out["craft"] = app["craft"]
    if app.get("reason"):
        out["reason"] = app["reason"]
    return out


def highlights(app: dict[str, Any]) -> dict[str, Any]:
    """The smallest form, for evaluate_loot: verdict and the top/high lines only."""
    return {"verdict": app["verdict"]["level"], "why": app["verdict"]["why"],
            "highlight": [line_label(ln) for ln in app["lines"] if ln["grade"]]}


def appraise_stash(conn: sqlite3.Connection, item_id: int) -> dict[str, Any]:
    """A stash item, read again from its original text (so newer parsers and tables apply)."""
    from . import stash
    return appraise(conn, stash.get_row(conn, item_id)["raw"])


def for_ui(app: dict[str, Any]) -> dict[str, Any]:
    """The window's form: marks keyed by the modifier's text (the tooltip draws lines by text)."""
    mods = app["item"].get("mods") or []
    marks = {}
    for ln in app["lines"]:
        for i in ln["index"]:
            if 0 <= i < len(mods):
                marks[mods[i]["text"]] = {"grade": ln["grade"], "label": line_label(ln)}
    return {"verdict": app["verdict"], "marks": marks, "open": app.get("open"), "craft": app.get("craft") or [],
            **({"reason": app["reason"]} if app.get("reason") else {})}


def safe(fn, *args: Any) -> dict[str, Any] | None:
    """Appraisal is an extra: without PoB data it reports why instead of failing the caller."""
    try:
        return fn(*args)
    except (LookupError, ValueError, OSError) as e:
        return {"error": str(e)}
