"""Check that Path of Building's engine runs headless here and gives PoB's own numbers.

    .venv\\Scripts\\python tools\\pob_probe.py <build.xml> [--pob <PoB folder>] [--item <game item text file>] [--record]

The build file is copied to a temporary folder first; the PoB folder and its Builds\\ are only read
(their file hashes are compared before and after). Prints a JSON report:

1. reference: every stat PoB saved in the file (<PlayerStat>, written by the PoB app) against the
   headless engine after loading the same XML, and against the calculator path used for comparisons.
2. replacements: original -> other item -> original gives identical numbers; each item put in a slot
   equals a fresh process loading an XML where that item is equipped; left and right ring separately;
   an item copied from the game (Ctrl+C text) equals the same item in PoB's format; an item the
   character cannot wear is reported.
3. main skill and configuration: every socket group as main skill, resistance penalty applied once.
4. timing: start-up, load, 100 replacements (median, p95), worker memory, timeout and cancellation.
"""

from __future__ import annotations

import argparse
import atexit
import ctypes
import hashlib
import json
import re
import shutil
import statistics
import sys
import tempfile
import threading
import time
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from poe2c import cleanup, db, evaluator, itemtext, pobfile  # noqa: E402

TOLERANCE_REL = 1e-9
DPS_EHP_REL = 0.005  # plan: at most 0.5 % on unrounded DPS / EHP


def tree_hash(root: Path, patterns: tuple[str, ...]) -> str:
    h = hashlib.sha256()
    for pat in patterns:
        for p in sorted(root.glob(pat)):
            if p.is_file():
                h.update(str(p.relative_to(root)).encode())
                h.update(hashlib.sha256(p.read_bytes()).digest())
    return h.hexdigest()


def rss_mb(pid: int) -> float | None:
    if sys.platform != "win32":
        return None

    class PMC(ctypes.Structure):
        _fields_ = [("cb", ctypes.c_ulong), ("PageFaultCount", ctypes.c_ulong), ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t), ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t), ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t), ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t)]
    k32 = ctypes.windll.kernel32
    k32.OpenProcess.restype = ctypes.c_void_p
    h = k32.OpenProcess(0x0410, False, pid)
    if not h:
        return None
    pmc = PMC()
    pmc.cb = ctypes.sizeof(PMC)
    ok = ctypes.windll.psapi.GetProcessMemoryInfo(ctypes.c_void_p(h), ctypes.byref(pmc), pmc.cb)
    k32.CloseHandle(ctypes.c_void_p(h))
    return round(pmc.WorkingSetSize / 2**20, 1) if ok else None


def saved_stats(xml: str) -> dict[str, float]:
    root = ET.fromstring(xml)
    out = {}
    b = root.find("Build")
    for st in (b.findall("PlayerStat") if b is not None else []):
        try:
            out[st.get("stat")] = float(st.get("value"))
        except (TypeError, ValueError):
            pass
    return out


def compare_stats(ref: dict[str, float], got: dict[str, float], skip=()) -> list[dict]:
    bad = []
    for k, v in ref.items():
        if k in skip:
            continue
        g = got.get(k)
        if g is None or abs(g - v) > TOLERANCE_REL * max(1.0, abs(v)):
            bad.append({"stat": k, "reference": v, "headless": g})
    return bad


def equip_xml(xml: str, slot: str, item_text: str) -> str:
    """The same save with `item_text` added as a new item and equipped in `slot` (active item set)."""
    root = ET.fromstring(xml)
    items = root.find("Items")
    new_id = str(max(int(i.get("id")) for i in items.findall("Item")) + 1)
    el = ET.Element("Item", {"id": new_id})
    el.text = "\n" + item_text + "\n"
    items.insert(0, el)
    active = items.get("activeItemSet") or "1"
    for s in items.findall("ItemSet"):
        if s.get("id") == active:
            found = [sl for sl in s.findall("Slot") if sl.get("name") == slot]
            if found:
                found[0].set("itemId", new_id)
            else:
                ET.SubElement(s, "Slot", {"name": slot, "itemId": new_id})
    return ET.tostring(root, encoding="unicode")


def close(a: float | None, b: float | None, rel: float) -> bool:
    if a is None or b is None:
        return a is b
    return abs(a - b) <= rel * max(1.0, abs(a))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("build", type=Path)
    ap.add_argument("--pob", type=Path, default=Path(__file__).resolve().parents[1] / "POB")
    ap.add_argument("--item", type=Path, help="an item copied in game (Ctrl+C) to try in its slot")
    ap.add_argument("--record", action="store_true",
                    help="when every check passes, note it in the app's database (shown as 'checked against PoB')")
    args = ap.parse_args()

    pob = args.pob.resolve()
    work = Path(tempfile.mkdtemp(prefix=cleanup.temp_prefix("probe")))
    atexit.register(shutil.rmtree, work, True)  # also when a check raises
    build_copy = work / "build.xml"
    shutil.copyfile(args.build, build_copy)
    xml = build_copy.read_text(encoding="utf-8-sig")
    report: dict = {"pob_dir": str(pob), "pob_version": evaluator.pob_version(pob),
                    "engine_version": evaluator.engine_version(pob), "python": sys.version.split()[0],
                    "command": " ".join(evaluator.worker_command(pob)), "checks": {}}
    checks = report["checks"]
    watched = ("*.lua", "*.dll", "*.xml", "Modules/*.lua", "Classes/*.lua", "Data/*.lua", "lua/*.lua", "TreeData/*/tree.lua")
    before_pob = tree_hash(pob, watched)
    before_builds = tree_hash(pob / "Builds", ("**/*",)) if (pob / "Builds").is_dir() else None
    before_build_file = hashlib.sha256(args.build.read_bytes()).hexdigest()

    # ---------------------------------------------------------- 1. reference
    t0 = time.perf_counter()
    w = evaluator.Worker(pob)
    ready = w.start()
    report["startup_seconds"] = round(time.perf_counter() - t0, 2)
    report["lua"] = ready.get("lua")
    t1 = time.perf_counter()
    loaded = w.request({"cmd": "load", "xml": xml, "display_stats": True})
    report["load_seconds"] = round(time.perf_counter() - t1, 3)
    report["main_skill"] = loaded["main_skill"]
    ref = saved_stats(xml)
    main_bad = compare_stats(ref, loaded["display_stats"])
    calc = w.request({"cmd": "evaluate", "sets": [[]], "display_stats": True})["results"][0]
    # Spec:* are passive-tree-only figures PoB computes in its main pass for the tree tab.
    calc_bad = compare_stats(ref, calc["display_stats"], skip=tuple(k for k in ref if k.startswith("Spec:")))
    checks["reference_main_pass"] = {"stats": len(ref), "mismatches": main_bad, "pass": not main_bad and len(ref) > 0}
    checks["reference_calculator"] = {"stats": len(ref), "mismatches": calc_bad, "pass": not calc_bad and len(ref) > 0}

    # ---------------------------------------------------------- 2. replacements
    items = pobfile.list_items(xml)
    equipped_by_slot = {}
    for it in items:
        for r in it["references"]:
            if r["active_set"]:
                equipped_by_slot[r["slot"]] = it
    parsed = {it["xml_id"]: itemtext.parse(it["text"]) for it in items}

    def evaluate(sets):
        return w.request({"cmd": "evaluate", "sets": sets})["results"]

    quiver_slot = "Weapon 2"
    spare = [it for it in items if it["role"] == "unused" and "Quiver" in it["text"]]
    if spare and quiver_slot in equipped_by_slot:
        a_text = equipped_by_slot[quiver_slot]["text"]
        b_text = spare[0]["text"]
        a1, b, a2 = evaluate([[], [{"slot": quiver_slot, "text": b_text}], []])
        same = all(close(a1["output"].get(k), a2["output"].get(k), 0) for k in a1["output"])
        changed = any(not close(a1["output"].get(k), b["output"].get(k), 0) for k in ("TotalDPS", "CombinedDPS"))
        checks["a_b_a"] = {"pass": same and b["ok"] and not b["problems"], "b_changes_dps": changed,
                           "dps": [a1["output"]["CombinedDPS"], b["output"]["CombinedDPS"], a2["output"]["CombinedDPS"]]}
        # B equipped in the XML and loaded by a new process (PoB's normal path) == B put in the slot.
        w2 = evaluator.Worker(pob)
        w2.start()
        loaded_b = w2.request({"cmd": "load", "xml": equip_xml(xml, quiver_slot, b_text)})
        w2.close()
        diffs = {k: [b["output"].get(k), loaded_b["main_output"].get(k)] for k in b["output"]
                 if not close(b["output"].get(k), loaded_b["main_output"].get(k), TOLERANCE_REL)}
        checks["replacement_equals_fresh_load"] = {"pass": not diffs, "differences": diffs}
        # Same item from a fresh process for the original too (no state carried between runs).
        checks["fresh_process_baseline"] = {"pass": close(a1["output"]["CombinedDPS"], loaded["main_output"]["CombinedDPS"], 0)}
        del a_text
    else:
        checks["a_b_a"] = {"pass": None, "note": "no spare quiver in this save"}

    if args.item:
        game_text = args.item.read_text(encoding="utf-8")
        gp = itemtext.parse(game_text)
        match = [it for it in items if parsed[it["xml_id"]]["name"] == gp["name"] and gp["name"]]
        slot = (gp["slots"] or [None])[0]
        res_game = evaluate([[{"slot": slot, "text": game_text}]])[0]
        entry = {"item": gp["name"], "slot": slot, "ok": res_game["ok"], "problems": res_game.get("problems"),
                 "dps": res_game.get("output", {}).get("CombinedDPS")}
        if match:
            res_pob = evaluate([[{"slot": slot, "text": match[0]["text"]}]])[0]
            diffs = {k: [res_game["output"].get(k), res_pob["output"].get(k)] for k in res_pob["output"]
                     if not close(res_game["output"].get(k), res_pob["output"].get(k), TOLERANCE_REL)}
            entry.update(same_item_in_pob_format=match[0]["xml_id"], differences=diffs, pass_=not diffs and res_game["ok"])
        checks["game_clipboard_item"] = entry
        pi = w.request({"cmd": "parse_items", "texts": [game_text]})["items"][0]
        checks["game_clipboard_item"]["pob_reads"] = {k: pi.get(k) for k in ("base", "type", "rarity", "level_req")}
        checks["game_clipboard_item"]["unsupported_mods"] = [m["line"] for m in pi.get("mods", []) if not m["supported"]]

    rings = [equipped_by_slot.get("Ring 1"), equipped_by_slot.get("Ring 2")]
    if all(rings):
        base, left, right = evaluate([[], [{"slot": "Ring 1", "text": rings[1]["text"]}],
                                      [{"slot": "Ring 2", "text": rings[0]["text"]}]])
        swapped = evaluate([[{"slot": "Ring 1", "text": rings[1]["text"]}, {"slot": "Ring 2", "text": rings[0]["text"]}]])[0]
        checks["rings"] = {"pass": all(r["ok"] for r in (base, left, right, swapped))
                           and close(base["output"]["Life"], swapped["output"]["Life"], 0),
                           "life": [base["output"]["Life"], left["output"]["Life"], right["output"]["Life"], swapped["output"]["Life"]],
                           "note": "swapping the two rings gives the base numbers; each ring twice changes them"}

    heavy = ("Item Class: Body Armours\nRarity: Normal\nGlorious Plate\n--------\nArmour: 534\n--------\n"
             "Requires: Level 65, 121 Str\n--------\nItem Level: 80")
    hv = evaluate([[{"slot": "Body Armour", "text": heavy}]])[0]
    checks["unmet_requirements"] = {"pass": hv["ok"] and any(p["reason"] == "level_too_low" for p in hv["problems"])
                                    and any(u["attribute"] == "Str" for u in hv["unmet"]),
                                    "problems": hv["problems"], "unmet": hv["unmet"]}
    bad_slot = evaluate([[{"slot": "Weapon 2", "text": heavy}]])[0]
    checks["invalid_slot"] = {"pass": any(p["reason"] == "not_valid_for_slot" for p in bad_slot.get("problems", [])),
                              "problems": bad_slot.get("problems")}
    garbage = evaluate([[{"slot": "Helmet", "text": "Rarity: Rare\nNothing\nNot A Real Base\n--------\nItem Level: 1"}]])[0]
    checks["unparsed_item_not_calculated"] = {"pass": garbage["ok"] is False, "error": garbage.get("error")}

    # ---------------------------------------------------------- 3. main skill and configuration
    groups = []
    for g in loaded["socket_groups"]:
        if not g["skills"]:
            continue
        r = w.request({"cmd": "set_main", "socket_group": g["index"]})
        e = evaluate([[]])[0]
        groups.append({"group": g["index"], "label": g["label"], "reported_skill": r["main_skill"]["skill"],
                       "calculated_skill": e["main_skill"], "dps": e["output"].get("CombinedDPS"), "enabled": g["enabled"]})
    w.request({"cmd": "set_main", "socket_group": loaded["main_skill"]["socket_group"]})
    checks["main_skill_selection"] = {"pass": all(g["reported_skill"] == g["calculated_skill"] for g in groups),
                                      "groups": groups}
    pen = {}
    for p in (0, -60):
        w.request({"cmd": "set_main", "config": {"resistancePenalty": p}})
        pen[p] = evaluate([[]])[0]["output"]
    fire0, fire60 = pen[0].get("FireResistTotal"), pen[-60].get("FireResistTotal")
    checks["resistance_penalty"] = {"pass": fire0 is not None and fire60 is not None and abs((fire0 - fire60) - 60) < 1e-9,
                                    "fire_total": {"0": fire0, "-60": fire60},
                                    "fire_shown": {"0": pen[0].get("FireResist"), "-60": pen[-60].get("FireResist")}}

    # ---------------------------------------------------------- 4. timing, memory, timeout, cancel
    w.request({"cmd": "load", "xml": xml})
    texts = [it["text"] for it in items if it["role"] != "equipped"] or [equipped_by_slot["Weapon 2"]["text"]]
    times, errors = [], 0
    for i in range(100):
        t = time.perf_counter()
        r = evaluate([[{"slot": quiver_slot, "text": texts[i % len(texts)]}]])[0]
        times.append((time.perf_counter() - t) * 1000)
        errors += 0 if r["ok"] else 1
    times.sort()
    report["timing_ms"] = {"median": round(statistics.median(times), 1), "p95": round(times[94], 1),
                           "max": round(times[-1], 1), "errors": errors}
    report["worker_memory_mb"] = rss_mb(w.proc.pid) if w.proc else None
    t = time.perf_counter()
    try:
        w.request({"cmd": "evaluate", "sets": [[]] * 2000}, timeout=0.05)
        checks["timeout_kills_worker"] = {"pass": False}
    except evaluator.EngineTimeout:
        checks["timeout_kills_worker"] = {"pass": not w.alive, "seconds": round(time.perf_counter() - t, 2)}
    w.kill()

    w3 = evaluator.Worker(pob)
    w3.start()
    sess = evaluator.Session(w3, xml, evaluator.CalcConfig())
    cancel = threading.Event()
    threading.Timer(0.3, cancel.set).start()
    try:
        sess.evaluate([[{"slot": quiver_slot, "text": texts[0]}]] * 400, chunk=5, cancel=cancel)
        checks["cancel"] = {"pass": False}
    except evaluator.EngineCancelled:
        checks["cancel"] = {"pass": True, "worker_still_usable": bool(sess.evaluate([[]])[0]["ok"])}
    w3.close()

    after_pob = tree_hash(pob, watched)
    after_builds = tree_hash(pob / "Builds", ("**/*",)) if (pob / "Builds").is_dir() else None
    checks["pob_install_unchanged"] = {"pass": before_pob == after_pob}
    checks["builds_folder_unchanged"] = {"pass": before_builds == after_builds}
    checks["source_file_unchanged"] = {"pass": before_build_file == hashlib.sha256(args.build.read_bytes()).hexdigest()}
    shutil.rmtree(work, ignore_errors=True)

    report["all_pass"] = all(v.get("pass") is not False for v in checks.values())
    if args.record and report["all_pass"]:
        conn = db.connect()
        try:
            report["recorded"] = evaluator.record_verification(conn, report)
        finally:
            conn.close()
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0 if report["all_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
