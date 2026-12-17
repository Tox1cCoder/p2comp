"""Which troop cards to field: a pure search over whole cards of Your Army and Reserve Troops.

No database, no I/O. A plan is the set of card ids in Your Army after the player's changes. Cards are
never split, merged or duplicated, so every card and every troop is kept: a card leaves Your Army
only by going back to Reserve. Constraints:
- at most `capacity` cards in Your Army;
- a locked card stays where it is;
- the Reserve keeps at least `min_reserve[kind]` troops of each kind (troop type + variant);
- the known Power of the plan reaches `required_power`.

Unknown Power is never counted as 0 to reject a card: the known sum is a lower bound, so a plan whose
known Power reaches the threshold is proven eligible, and a plan that only might reach it with unknown
Power is "undetermined", never "impossible". Eligible plans are ranked by
`(len(old ^ new), -verified_power, tuple(sorted(new)))`: fewest cards moved, then more Power the
player confirmed, then stable ids. Moving one card in and another out counts as 2.

The search goes through change counts 0, 1, 2, ... and stops after the first count that has an
eligible plan, so the answer is the best plan when `coverage.complete` is True. With a state budget,
a deadline or a cancel event it can stop early: then the result says so and claims nothing beyond the
states it examined.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from itertools import combinations
from typing import Iterable, Sequence

ARMY = "army"
RESERVE = "reserve"
DEFAULT_MAX_STATES = 250_000
_CHECK_EVERY = 256


@dataclass(frozen=True)
class Card:
    id: str
    compartment: str                 # army | reserve
    power: int | None                # known Power of the whole card; None = unknown
    verified: bool = False           # the player confirmed this Power (tooltip or typed), not the catalog
    locked: bool = False
    kind: str = ""                   # troop key + variant, for min_reserve
    quantity: int | None = None


@dataclass
class Limits:
    max_states: int = DEFAULT_MAX_STATES
    seconds: float | None = None
    cancel: threading.Event | None = None


@dataclass
class _Search:
    cards: dict[str, Card]
    required: int
    min_reserve: dict[str, int]
    limits: Limits
    started: float = field(default_factory=time.monotonic)
    examined: int = 0
    stop: str | None = None
    min_reserve_unproven: bool = False

    def tick(self) -> bool:
        """Count one state; False once a limit says stop."""
        self.examined += 1
        if self.limits.cancel is not None and self.limits.cancel.is_set():
            self.stop = "cancelled"
        elif self.examined >= self.limits.max_states:
            self.stop = "max_states"
        elif self.examined % _CHECK_EVERY == 0 and self.limits.seconds is not None \
                and time.monotonic() - self.started > self.limits.seconds:
            self.stop = "timeout"
        return self.stop is None

    def known(self, ids: Iterable[str]) -> int:
        return sum(self.cards[i].power or 0 for i in ids)

    def verified(self, ids: Iterable[str]) -> int:
        return sum(self.cards[i].power or 0 for i in ids if self.cards[i].verified)

    def reserve_ok(self, active: frozenset[str]) -> bool:
        """Every minimum is proven kept (unknown quantities count as 0 here)."""
        if not self.min_reserve:
            return True
        kept: dict[str, int] = {}
        unknown: set[str] = set()
        for c in self.cards.values():
            if c.id in active or c.kind not in self.min_reserve:
                continue
            if c.quantity is None:
                unknown.add(c.kind)
            kept[c.kind] = kept.get(c.kind, 0) + (c.quantity or 0)
        short = [k for k, need in self.min_reserve.items() if kept.get(k, 0) < need]
        if short and any(k in unknown for k in short):
            self.min_reserve_unproven = True
        return not short


def _rank(s: _Search, active: frozenset[str], old: frozenset[str]) -> tuple:
    return (len(old ^ active), -s.verified(active), tuple(sorted(active)))


def _plan(s: _Search, active: frozenset[str], old: frozenset[str]) -> dict:
    unknown = sorted(i for i in active if s.cards[i].power is None)
    return {"active": sorted(active), "changes": len(old ^ active),
            "bring_in": sorted(active - old), "send_back": sorted(old - active), "keep": sorted(active & old),
            "power_known": s.known(active), "power_verified": s.verified(active), "unknown_power": unknown,
            "eligible": s.known(active) >= s.required and s.reserve_ok(active)}


def search(cards: Sequence[Card], capacity: int, required_power: int, min_reserve: dict[str, int] | None = None,
           limits: Limits | None = None) -> dict:
    """The best eligible plan with the fewest card moves, or why there is none. See the module doc."""
    by_id = {c.id: c for c in cards}
    if len(by_id) != len(cards):
        raise ValueError("card ids must be unique")
    if capacity < 0 or required_power < 0:
        raise ValueError("capacity and required_power must not be negative")
    s = _Search(by_id, int(required_power), {k: int(v) for k, v in (min_reserve or {}).items() if int(v) > 0},
                limits or Limits())
    old = frozenset(c.id for c in cards if c.compartment == ARMY)
    removable = sorted((c for c in cards if c.compartment == ARMY and not c.locked), key=lambda c: c.id)
    addable = sorted((c for c in cards if c.compartment == RESERVE and not c.locked), key=lambda c: c.id)
    best, best_rank, level, blocks_pruned = None, None, None, 0
    total = len(removable) + len(addable)
    for d in range(total + 1):
        for r in range(min(d, len(removable)) + 1):
            a = d - r
            if a > len(addable) or len(old) - r + a > capacity:
                continue
            if _block_bound(s, old, removable, addable, r, a) < s.required:
                blocks_pruned += 1
                continue
            found = _scan_block(s, old, removable, addable, r, a)
            for active in found:
                rank = _rank(s, active, old)
                if best_rank is None or rank < best_rank:
                    best, best_rank = active, rank
            if s.stop:
                break
        if s.stop or best is not None:
            level = d
            break
    complete = s.stop is None
    return {
        "current": _plan(s, old, old),
        "best": None if best is None else _plan(s, best, old),
        "coverage": {"complete": complete, "examined": s.examined, "blocks_pruned": blocks_pruned,
                     "stop_reason": s.stop or ("found" if best is not None else "exhausted"),
                     "changes_searched_up_to": level if level is not None else total},
        "undetermined": best is None and _unknown_could_help(cards, capacity),
        "min_reserve_unproven": s.min_reserve_unproven,
    }


def _block_bound(s: _Search, old: frozenset[str], removable: list[Card], addable: list[Card], r: int, a: int) -> int:
    """The most known Power any plan removing r and adding a cards can prove."""
    lost = sorted((c.power or 0) for c in removable)[:r]
    gained = sorted((c.power for c in addable if c.power is not None), reverse=True)[:a]
    return s.known(old) - sum(lost) + sum(gained)


def _scan_block(s: _Search, old: frozenset[str], removable: list[Card], addable: list[Card], r: int,
                a: int) -> list[frozenset[str]]:
    """Every eligible plan that removes exactly r and adds exactly a cards (until a limit stops it)."""
    found: list[frozenset[str]] = []
    # Strongest first, so the bound below cuts whole branches; unknown Power proves nothing (0).
    pool = sorted(addable, key=lambda c: (-(c.power or 0), c.id))
    gains = [c.power or 0 for c in pool]
    best_gain = sum(gains[:a])
    for out in combinations(removable, r):
        if not s.tick():
            return found
        kept = old - {c.id for c in out}
        need = s.required - s.known(kept)
        if best_gain < need:
            continue  # no choice of a cards can prove the threshold with this removal
        for into in _additions(s, pool, gains, a, need):
            active = kept | {c.id for c in into}
            if s.reserve_ok(active):
                found.append(active)
        if s.stop:
            return found
    return found


def _additions(s: _Search, pool: list[Card], gains: list[int], a: int, need: int):
    """Every choice of a cards from pool whose known Power is at least need (branch and bound)."""
    chosen: list[Card] = []

    def walk(start: int, total: int):
        if len(chosen) == a:
            if total >= need:
                yield tuple(chosen)
            return
        left = a - len(chosen)
        for i in range(start, len(pool) - left + 1):
            # pool is sorted by Power: the next `left` cards are the most this branch can still add
            if total + sum(gains[i:i + left]) < need:
                return
            if not s.tick():
                return
            chosen.append(pool[i])
            yield from walk(i + 1, total + gains[i])
            chosen.pop()
            if s.stop:
                return

    yield from walk(0, 0)


def _unknown_could_help(cards: Sequence[Card], capacity: int) -> bool:
    """A card of unknown Power could be in Your Army: no plan can be ruled out for sure."""
    return capacity > 0 and any(c.power is None and not (c.locked and c.compartment == RESERVE) for c in cards)


def brute_force(cards: Sequence[Card], capacity: int, required_power: int,
                min_reserve: dict[str, int] | None = None) -> list[tuple]:
    """Every eligible plan by direct enumeration, ranked: an independent check for small inventories."""
    s = _Search({c.id: c for c in cards}, int(required_power), dict(min_reserve or {}), Limits(max_states=10**12))
    old = frozenset(c.id for c in cards if c.compartment == ARMY)
    out = []
    ids = [c.id for c in cards]
    for n in range(0, min(capacity, len(ids)) + 1):
        for chosen in combinations(ids, n):
            active = frozenset(chosen)
            if any(c.locked and ((c.id in active) != (c.compartment == ARMY)) for c in cards):
                continue
            if s.known(active) >= s.required and s.reserve_ok(active):
                out.append(_rank(s, active, old))
    return sorted(out)
