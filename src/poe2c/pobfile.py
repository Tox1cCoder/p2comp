"""Read Path of Building (PoE2) builds: saved `.xml` files and export codes.

Format reference: PathOfBuilding-PoE2 `Modules/Build.lua` (SaveDB), `Classes/PassiveSpec.lua`,
`Classes/SkillsTab.lua`, `Classes/ItemsTab.lua`, `Classes/ImportTab.lua`, `Classes/Item.lua` (BuildRaw).
"""

from __future__ import annotations

import base64
import re
import xml.etree.ElementTree as ET
import zlib
from typing import Any

from .gamedata import gem_key

ROOT = "PathOfBuilding2"
DEFAULT_RESIST_PENALTY = -60
_TAG = re.compile(r"^\{([^}]*)\}")
_ITEM_FLAGS = {"Corrupted", "Mirrored", "Sanctified", "Twice Corrupted", "Unidentified"}

SLOT_LABELS = {
    "Weapon 1": "Main hand (set I)",
    "Weapon 2": "Off hand (set I)",
    "Weapon 1 Swap": "Main hand (set II)",
    "Weapon 2 Swap": "Off hand (set II)",
    "Body Armour": "Body armour",
    "Ring 1": "Ring (left)",
    "Ring 2": "Ring (right)",
}


class PobError(ValueError):
    pass


def decode_code(code: str) -> str:
    """PoB export code -> XML text (url-safe base64 of zlib-compressed XML)."""
    s = re.sub(r"\s+", "", code).replace("-", "+").replace("_", "/")
    s += "=" * (-len(s) % 4)
    try:
        return zlib.decompress(base64.b64decode(s)).decode("utf-8")
    except (ValueError, zlib.error) as e:
        raise PobError(f"not a Path of Building code: {e}") from None


def _bool(v: str | None, default: bool = True) -> bool:
    return default if v is None else v.lower() == "true"


def _int(v: str | None) -> int | None:
    try:
        return int(v) if v not in (None, "", "nil") else None
    except ValueError:
        return None


def _float(v: str | None) -> float | None:
    try:
        return float(v) if v is not None else None
    except ValueError:
        return None


def _node_list(v: str | None) -> list[int]:
    return [int(x) for x in (v or "").split(",") if x.strip().isdigit()]


def _skill_weapon_sets(attrib: dict[str, str]) -> list[int]:
    """Weapon sets a skill group may be used in, read as SkillsTab:LoadSkill does.

    A missing setN counts as usable; a missing set3 is unusable when set1 or set2 is turned off.
    Path of Building derives these flags itself (the game's character data does not carry them).
    """
    usable = {n: attrib.get(f"set{n}") != "false" for n in (1, 2, 3)}
    if "set3" not in attrib and not (usable[1] and usable[2]):
        usable[3] = False
    return [n for n in (1, 2, 3) if usable[n]]


def _active_weapon_set(items_el: ET.Element | None, item_set: ET.Element | None) -> int:
    """ItemsTab loadWeaponSet: `weaponSet`, else the older `useSecondWeaponSet` flag, else set I."""
    el = item_set if item_set is not None else items_el
    if el is None:
        return 1
    return _int(el.get("weaponSet")) or (2 if el.get("useSecondWeaponSet") == "true" else 1)


def _strip_tags(line: str) -> tuple[str, list[str]]:
    tags = []
    while (m := _TAG.match(line)):
        tag = m.group(1).split(":", 1)[0]
        if tag not in ("range", "corruptedRange", "variant", "tags"):
            tags.append(tag)
        line = line[m.end():]
    return line.strip(), tags


def parse_item_text(text: str) -> dict[str, Any]:
    lines = [ln.strip() for ln in (text or "").strip().splitlines() if ln.strip()]
    item: dict[str, Any] = {"rarity": None, "name": None, "base": None, "properties": {},
                            "implicits": [], "explicits": [], "flags": []}
    if not lines:
        return item
    i = 0
    if lines[0].startswith("Rarity:"):
        item["rarity"] = lines[0].split(":", 1)[1].strip().upper()
        i = 1
    if item["rarity"] in ("RARE", "UNIQUE") and len(lines) > i + 1:
        item["name"], item["base"] = lines[i], lines[i + 1]
        i += 2
    elif len(lines) > i:
        item["name"] = lines[i]
        # A magic item's name wraps the base in affix words ("Blessed Rope Cuffs of the Mongoose");
        # the base cannot be split out without the base item list, so it is left unknown.
        item["base"] = lines[i] if item["rarity"] == "NORMAL" else None
        i += 1

    implicit_count = None
    while i < len(lines):
        line = lines[i]
        i += 1
        if line.startswith("Implicits:"):
            implicit_count = _int(line.split(":", 1)[1].strip()) or 0
            break
        key, sep, val = line.partition(": ")
        if sep and not line.startswith("{"):
            item["properties"][key] = val
        # lines before "Implicits:" without "key: value" are rare (e.g. "Requires Class X"): keep them visible
        elif line:
            item["properties"].setdefault("other", []).append(line)
    if implicit_count is None:
        return item

    mods = lines[i:]
    for n, raw in enumerate(mods):
        if raw in _ITEM_FLAGS:
            item["flags"].append(raw)
            continue
        text_line, tags = _strip_tags(raw)
        entry = text_line if not tags else {"text": text_line, "tags": tags}
        (item["implicits"] if n < implicit_count else item["explicits"]).append(entry)
    return item


def _active_child(parent: ET.Element | None, tag: str, active_attr: str) -> ET.Element | None:
    if parent is None:
        return None
    children = parent.findall(tag)
    if not children:
        return None
    wanted = parent.get(active_attr)
    for c in children:
        if c.get("id") == wanted:
            return c
    idx = _int(wanted)  # Tree/activeSpec is a 1-based position, not an id
    if idx and 1 <= idx <= len(children):
        return children[idx - 1]
    return children[0]


def parse_xml(text: str) -> dict[str, Any]:
    if "<!DOCTYPE" in text[:2000] or "<!ENTITY" in text:
        raise PobError("XML with DOCTYPE/ENTITY declarations is not accepted")
    try:
        root = ET.fromstring(text)
    except ET.ParseError as e:
        raise PobError(f"invalid XML: {e}") from None
    if root.tag != ROOT:
        raise PobError(f"root element is <{root.tag}>, expected <{ROOT}> (Path of Building PoE2)")

    build = root.find("Build")
    imp = root.find("Import")
    b = build.attrib if build is not None else {}
    snap: dict[str, Any] = {
        "level": _int(b.get("level")),
        "class": b.get("className"),
        "ascendancy": b.get("ascendClassName") if b.get("ascendClassName") not in (None, "None") else None,
        "import": {k: imp.get(k) for k in ("lastLeague", "lastRealm", "lastCharacterHash", "lastAccountHash")} if imp is not None else {},
        "stats": {},
    }
    if build is not None:
        for st in build.findall("PlayerStat"):
            val = _float(st.get("value"))
            if st.get("stat") and val is not None:
                snap["stats"][st.get("stat")] = val

    spec = _active_child(root.find("Tree"), "Spec", "activeSpec")
    tree: dict[str, Any] = {"nodes": [], "weapon_sets": {}, "tree_version": None}
    if spec is not None:
        tree["nodes"] = _node_list(spec.get("nodes"))
        tree["tree_version"] = spec.get("treeVersion")
        for child in spec:
            m = re.fullmatch(r"WeaponSet(\d+)", child.tag)
            if m:
                tree["weapon_sets"][m.group(1)] = _node_list(child.get("nodes"))
    snap["tree"] = tree

    skills_el = root.find("Skills")
    skill_set = _active_child(skills_el, "SkillSet", "activeSkillSet")
    groups_parent = skill_set if skill_set is not None else skills_el
    saved_groups = groups_parent.findall("Skill") if groups_parent is not None else []
    socket_groups = [sk for sk in saved_groups if not _bool(sk.get("removed"), False)]
    groups = []
    for sk in socket_groups:
        gems = []
        for g in sk.findall("Gem"):
            gid = g.get("gemId")
            gems.append({
                "id": gem_key(gid) if gid else None,
                "name": g.get("nameSpec"),
                "level": _int(g.get("level")),
                "quality": _int(g.get("quality")),
                "enabled": _bool(g.get("enabled")),
            })
        if gems:
            groups.append({"label": sk.get("label") or None, "slot": sk.get("slot") or None,
                           "source": sk.get("source") or None,
                           "enabled": _bool(sk.get("enabled")),
                           "weapon_sets": _skill_weapon_sets(sk.attrib), "gems": gems})
    snap["skills"] = groups

    items_el = root.find("Items")
    items_by_id = {}
    if items_el is not None:
        for it in items_el.findall("Item"):
            items_by_id[it.get("id")] = it.text or ""
    item_set = _active_child(items_el, "ItemSet", "activeItemSet")
    slot_parent = item_set if item_set is not None else items_el
    equipped = []
    if slot_parent is not None:
        for sl in slot_parent.findall("Slot"):
            item_id = sl.get("itemId")
            if not item_id or item_id == "0" or item_id not in items_by_id:
                continue
            name = sl.get("name") or "?"
            equipped.append({"slot": name, "label": SLOT_LABELS.get(name, name),
                             **parse_item_text(items_by_id[item_id])})
    snap["items"] = equipped
    active_set = _active_weapon_set(items_el, item_set)
    snap["active_weapon_set"] = active_set
    stats_set = _int(b.get("statsWeaponSet"))
    if stats_set in (1, 2, 3):
        snap["stats_weapon_set"] = stats_set
    elif build is not None and items_el is not None:
        # Match CalcSetup: when the main skill excludes the active set, use its first allowed set.
        main_group = _int(b.get("mainSkillIndex")) or _int(b.get("mainSocketGroup")) or 1
        sets = _skill_weapon_sets(socket_groups[main_group - 1].attrib) if 1 <= main_group <= len(socket_groups) else []
        snap["stats_weapon_set"] = active_set if active_set in sets or not sets else sets[0]

    config_set = _active_child(root.find("Config"), "ConfigSet", "activeConfigSet")
    config_parent = config_set if config_set is not None else root.find("Config")
    penalty = None
    if config_parent is not None:
        quest_inputs: dict[str, bool | str] = {}
        for inp in config_parent.findall("Input"):
            name = inp.get("name", "")
            if name == "resistancePenalty":
                penalty = _int(inp.get("number") or inp.get("string"))
            elif name.startswith("quest"):
                if inp.get("boolean") in ("true", "false"):
                    quest_inputs[name] = inp.get("boolean") == "true"
                elif "string" in inp.attrib:
                    quest_inputs[name] = inp.attrib["string"]
        snap["quest_inputs"] = quest_inputs
    # PoB's default for this option is the endgame penalty (Modules/ConfigOptions.lua).
    snap["config"] = {"resistance_penalty": DEFAULT_RESIST_PENALTY if penalty is None else penalty,
                      "resistance_penalty_is_default": penalty is None}

    notes = root.find("Notes")
    snap["notes"] = (notes.text or "").strip() if notes is not None else ""
    return snap


def _root(text: str) -> ET.Element:
    if "<!DOCTYPE" in text[:2000] or "<!ENTITY" in text:
        raise PobError("XML with DOCTYPE/ENTITY declarations is not accepted")
    try:
        root = ET.fromstring(text)
    except ET.ParseError as e:
        raise PobError(f"invalid XML: {e}") from None
    if root.tag != ROOT:
        raise PobError(f"root element is <{root.tag}>, expected <{ROOT}> (Path of Building PoE2)")
    return root


SWAP_SLOTS = {"Weapon 1 Swap", "Weapon 2 Swap"}


def share_slots(xml: str, slots: list[str], skills: list[str]) -> tuple[str, list[str]]:
    """Link empty slots in the active set only. Reuse item IDs so stash ownership stays unchanged."""
    root = _root(xml)
    items = root.find("Items")
    if items is None:
        return xml, []
    parent = _active_child(items, "ItemSet", "activeItemSet")
    if parent is None:
        parent = items
    by_name = {s.get("name"): s for s in parent.findall("Slot")}
    ids = {i.get("id") for i in items.findall("Item")}
    applied = []
    for name in slots:
        target = name + " Swap"
        if target not in SWAP_SLOTS or name not in by_name:
            continue
        src = by_name[name]
        item = src.get("itemId")
        if not item or item == "0" or item not in ids:
            continue
        dst = by_name.get(target)
        if dst is None:
            dst = ET.SubElement(parent, "Slot", name=target)
        elif dst.get("itemId") not in (None, "", "0"):
            continue  # explicit equipment always wins
        dst.set("itemId", item)
        if src.get("active") is not None:
            dst.set("active", src.attrib["active"])
        applied.append(name)
    if not applied:
        return xml, []
    groups = root.find("Skills")
    active = _active_child(groups, "SkillSet", "activeSkillSet")
    if active is not None:
        groups = active
    if groups is not None and skills:
        for group in groups.findall("Skill"):
            if group.get("source") or _bool(group.get("removed"), False):
                continue
            key = group.find("Gem")
            sets = _skill_weapon_sets(group.attrib)
            if (key is not None and key.get("gemId") and gem_key(key.attrib["gemId"]) in skills
                    and 1 in sets and 2 not in sets):
                group.set("set2", "true")
                if 3 not in sets:
                    group.set("set3", "false")
    return ET.tostring(root, encoding="unicode"), applied


def list_items(text: str) -> list[dict[str, Any]]:
    """Every item in a PoB save and where the save uses it.

    `role` is one of: equipped (active item set), weapon_swap (active set, weapon set II), other_set
    (only in an item set that is not active), socketed (jewel in the passive tree), unused (in the
    save's item list but not referenced). Item ids only mean something inside this one file.
    """
    root = _root(text)
    items_el = root.find("Items")
    if items_el is None:
        return []
    active_set = items_el.get("activeItemSet")
    sets = items_el.findall("ItemSet")
    if active_set is None and sets:
        active_set = sets[0].get("id")
    refs: dict[str, list[dict[str, Any]]] = {}
    for item_set in sets:
        set_id = item_set.get("id")
        for sl in item_set.findall("Slot"):
            item_id = sl.get("itemId")
            if item_id and item_id != "0":
                refs.setdefault(item_id, []).append({
                    "item_set": set_id, "item_set_title": item_set.get("title") or None,
                    "active_set": set_id == active_set, "slot": sl.get("name")})
    for sl in items_el.findall("Slot"):  # very old saves: slots directly under <Items>
        item_id = sl.get("itemId")
        if item_id and item_id != "0":
            refs.setdefault(item_id, []).append({"item_set": None, "item_set_title": None, "active_set": True,
                                                 "slot": sl.get("name")})
    sockets: dict[str, list[int]] = {}
    tree = root.find("Tree")
    active_spec = _active_child(tree, "Spec", "activeSpec")
    if active_spec is not None:
        for sock in active_spec.iter("Socket"):
            if sock.get("itemId") and sock.get("itemId") != "0":
                sockets.setdefault(sock.get("itemId"), []).append(_int(sock.get("nodeId")) or 0)

    out = []
    for it in items_el.findall("Item"):
        item_id = it.get("id")
        r = refs.get(item_id, [])
        active = [x for x in r if x["active_set"]]
        if any(x["slot"] not in SWAP_SLOTS for x in active):
            role = "equipped"
        elif active:
            role = "weapon_swap"
        elif item_id in sockets:
            role = "socketed"
        elif r:
            role = "other_set"
        else:
            role = "unused"
        out.append({"xml_id": item_id, "text": (it.text or "").strip(), "role": role, "references": r,
                    "socket_nodes": sockets.get(item_id, [])})
    return out


def parse(source_text: str) -> dict[str, Any]:
    """XML text or a PoB export code."""
    stripped = source_text.lstrip("﻿ \t\r\n")
    return parse_xml(stripped if stripped.startswith("<") else decode_code(stripped))
