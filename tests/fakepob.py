"""A stand-in for Path of Building's calculation, for tests that run without a PoB install.

It only adds up a few modifier lines (life, resistances, attributes, physical damage), so tests of
the search and requirement logic have numbers that are easy to recompute independently. It is
never used by the application.
"""

from __future__ import annotations

import contextlib
import re
import threading
import time
from collections import defaultdict
from typing import Any

from poe2c import evaluator, itemtext, pobfile

BASE_ATTR = 50
RULES = [
    (re.compile(r"^\+(\d+) to maximum Life$"), lambda s, m: s.__setitem__("life", s["life"] + int(m[1]))),
    (re.compile(r"^\+(\d+) to maximum Energy Shield$"), lambda s, m: s.__setitem__("es", s["es"] + int(m[1]))),
    (re.compile(r"^\+(\d+)% to (Fire|Cold|Lightning|Chaos) Resistance$"),
     lambda s, m: s.__setitem__(m[2].lower(), s[m[2].lower()] + int(m[1]))),
    (re.compile(r"^\+(\d+) to (Strength|Dexterity|Intelligence)$"),
     lambda s, m: s.__setitem__(m[2][:3].lower(), s[m[2][:3].lower()] + int(m[1]))),
    (re.compile(r"^Adds (\d+) to (\d+) Physical Damage"), lambda s, m: s.__setitem__("flat", s["flat"] + (int(m[1]) + int(m[2])) / 2)),
    (re.compile(r"^(\d+)% increased Physical Damage$"), lambda s, m: s.__setitem__("inc", s["inc"] + int(m[1]))),
    (re.compile(r"^\+(\d+) to Spirit$"), lambda s, m: s.__setitem__("spirit", s["spirit"] + int(m[1]))),
]


def item_stats(parsed: dict[str, Any] | None) -> dict[str, float]:
    s: dict[str, float] = defaultdict(float)
    for mod in (parsed or {}).get("mods") or []:
        if mod["kind"] not in ("implicit", "explicit", "rune", "enchant"):
            continue
        for rx, fn in RULES:
            m = rx.match(mod["text"].strip())
            if m:
                fn(s, m)
                break
    return s


class FakeSession:
    zero_dps = False
    delay = 0.0
    reserved_spirit = 0
    calls = 0
    die_after: int | None = None  # the worker "stops" after this many calculations

    def __init__(self, worker: Any, xml: str, cfg: evaluator.CalcConfig, conn: Any = None):
        self.xml, self.cfg = xml, cfg
        snap = pobfile.parse_xml(xml)
        self.level = snap.get("level") or 1
        self.worn: dict[str, str] = {}
        for it in pobfile.list_items(xml):
            for ref in it["references"]:
                if ref["active_set"] and it["role"] in ("equipped", "weapon_swap"):
                    self.worn[ref["slot"]] = it["text"]
        self.info = {"main_skill": {"skill": "Ice Shot", "socket_group": 1}, "socket_groups": [], "config": {},
                     "level": self.level}

    def _calc(self, replacements: list[dict[str, Any]]) -> dict[str, Any]:
        gear = dict(self.worn)
        problems = []
        parsed_new = {}
        for r in replacements:
            if r.get("empty"):
                gear.pop(r["slot"], None)
                continue
            try:
                p = itemtext.parse(r["text"])
            except itemtext.ItemTextError:
                return {"ok": False, "error": "item could not be placed",
                        "problems": [{"slot": r["slot"], "reason": "item_not_parsed"}]}
            gear[r["slot"]] = r["text"]
            parsed_new[r["slot"]] = p
            lvl = (p.get("requirements") or {}).get("level") or 0
            if lvl > self.level:
                problems.append({"slot": r["slot"], "reason": "level_too_low", "need": lvl, "have": self.level})
        parsed = {s: parsed_new.get(s) or itemtext.parse(t) for s, t in gear.items()}
        w2 = parsed.get("Weapon 2")
        for slot in parsed_new:
            if slot == "Weapon 2" and w2 and w2.get("type") == "Quiver" and (parsed.get("Weapon 1") or {}).get("type") != "Bow":
                problems.append({"slot": slot, "reason": "not_valid_for_slot"})
        if any(p["reason"] == "not_valid_for_slot" for p in problems):  # as the PoB adapter does
            return {"ok": False, "error": "item not valid in this slot with this gear", "problems": problems}
        t: dict[str, float] = defaultdict(float)
        for s, p in parsed.items():
            if s.endswith("Swap"):
                continue
            for k, v in item_stats(p).items():
                t[k] += v
        attrs = {a: BASE_ATTR + t[a] for a in ("str", "dex", "int")}
        life, es = 100 + t["life"], t["es"]
        dps = 0.0 if self.zero_dps else (10 + t["flat"]) * (1 + t["inc"] / 100) * 10
        metrics = {k: None for k in evaluator.METRIC_OUTPUT}
        metrics.update(dps=dps, life=life, energy_shield=es, ehp=life + es, fire_res=t["fire"], cold_res=t["cold"],
                       lightning_res=t["lightning"], chaos_res=t["chaos"], spirit=t["spirit"],
                       spirit_unreserved=t["spirit"] - self.reserved_spirit, **attrs)
        unmet = []
        for a, key in (("Str", "str"), ("Dex", "dex"), ("Int", "int")):
            need = max([(p.get("requirements") or {}).get(key) or 0 for s, p in parsed.items() if not s.endswith("Swap")] or [0])
            if need > attrs[key]:
                unmet.append({"attribute": a, "need": need, "have": attrs[key]})
        return {"ok": True, "metrics": metrics, "unmet": unmet, "problems": problems, "skill": "Ice Shot"}

    def evaluate(self, sets: list[list[dict[str, Any]]], chunk: int = 25,
                 cancel: threading.Event | None = None) -> list[dict[str, Any]]:
        out = []
        for s in sets:
            if cancel is not None and cancel.is_set():
                raise evaluator.EngineCancelled("cancelled")
            if self.delay:
                time.sleep(self.delay)
            if self.die_after is not None and FakeSession.calls >= self.die_after:
                raise evaluator.EngineUnavailable("the PoB worker stopped (exit code 1)")
            FakeSession.calls += 1
            out.append(self._calc(s))
        return out

    def parse_items(self, texts: list[str]) -> list[dict[str, Any]]:
        out = []
        for t in texts:
            p = itemtext.parse(t)
            req = p.get("requirements") or {}
            out.append({"level_req": req.get("level"), "str_req": req.get("str"), "dex_req": req.get("dex"),
                        "int_req": req.get("int"), "mods": []})
        return out


def install(monkeypatch: Any, tmp_path: Any) -> type[FakeSession]:
    """Route the evaluator to FakeSession for one test."""
    class Session(FakeSession):
        pass

    @contextlib.contextmanager
    def acquire(pob_dir: Any):
        yield object()

    monkeypatch.setattr(evaluator, "Session", Session)
    monkeypatch.setattr(evaluator, "acquire", acquire)
    monkeypatch.setattr(evaluator, "find_pob_dir", lambda conn: tmp_path)
    monkeypatch.setattr(evaluator, "engine_status",
                        lambda conn: {"available": True, "reason": None, "engine_version": "fake-engine-1"})
    return Session
