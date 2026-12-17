"""formation.search: the card-swap search, checked against direct enumeration on small inventories."""

import random
import threading
from itertools import combinations

import pytest

from poe2c.formation import ARMY, RESERVE, Card, Limits, brute_force, search


def case(lock=("A",), keep_c=False, d_power=65):
    """The plan's required case: 2 slots, A=50 and B=40 in Your Army, C=70 and D=65 in Reserve."""
    return [Card("A", ARMY, 50, True, "A" in lock, "a|"), Card("B", ARMY, 40, True, "B" in lock, "b|"),
            Card("C", RESERVE, 70, True, keep_c, "c|"), Card("D", RESERVE, d_power, True, False, "d|")]


def test_required_case_swaps_b_for_c():
    res = search(case(), capacity=2, required_power=120)
    best = res["best"]
    assert best["bring_in"] == ["C"] and best["send_back"] == ["B"] and best["keep"] == ["A"]
    assert (res["current"]["power_known"], best["power_known"]) == (90, 120)
    assert best["changes"] == 2 and best["eligible"]
    assert res["coverage"]["complete"] and res["coverage"]["stop_reason"] == "found"


def test_lower_threshold_keeps_the_army():
    res = search(case(), capacity=2, required_power=90)
    assert res["best"]["changes"] == 0 and res["best"]["active"] == ["A", "B"]


@pytest.mark.parametrize("lock, keep_c", [(("A", "B"), False), (("A",), True)])
def test_no_plan_after_searching_everything(lock, keep_c):
    res = search(case(lock, keep_c), capacity=2, required_power=120)
    assert res["best"] is None
    assert res["coverage"]["complete"] and res["coverage"]["stop_reason"] == "exhausted"
    assert res["undetermined"] is False


def test_unknown_power_is_not_zero():
    cards = case()[:3] + [Card("D", RESERVE, None)]
    res = search(cards, capacity=2, required_power=200)
    assert res["best"] is None and res["undetermined"] is True  # D might be strong enough: not "impossible"
    known = search(cards, capacity=2, required_power=120)
    assert known["best"]["active"] == ["A", "C"]  # proven with known Power alone


def test_unknown_power_card_counts_as_a_lower_bound():
    cards = [Card("A", ARMY, 100, True), Card("X", ARMY, None)]
    res = search(cards, capacity=2, required_power=100)
    assert res["best"]["changes"] == 0 and res["best"]["unknown_power"] == ["X"]


def test_minimum_reserve_keeps_whole_cards_back():
    cards = [Card("A", ARMY, 10, True, kind="k|"), Card("C1", RESERVE, 70, True, kind="c|", quantity=10),
             Card("C2", RESERVE, 60, True, kind="c|", quantity=5), Card("D", RESERVE, 20, True, kind="d|", quantity=3)]
    res = search(cards, capacity=2, required_power=70, min_reserve={"c|": 10})
    assert res["best"]["active"] == ["A", "C2"]  # bringing C1 would leave only 5 of kind c in Reserve
    blocked = search(cards, capacity=2, required_power=70, min_reserve={"c|": 15})
    assert blocked["best"] is None


def test_minimum_reserve_with_unknown_quantity_is_not_proven():
    cards = [Card("A", ARMY, 10, True), Card("C1", RESERVE, 70, True, kind="c|", quantity=None),
             Card("C2", RESERVE, 70, True, kind="c|", quantity=None)]
    res = search(cards, capacity=2, required_power=80, min_reserve={"c|": 1})
    assert res["best"] is None and res["min_reserve_unproven"] is True


def test_capacity_allows_adding_without_removing():
    cards = [Card("A", ARMY, 50, True), Card("C", RESERVE, 30, True), Card("D", RESERVE, 40, True)]
    res = search(cards, capacity=3, required_power=90)
    assert res["best"]["bring_in"] == ["D"] and res["best"]["changes"] == 1


def test_over_capacity_forces_a_move():
    cards = [Card("A", ARMY, 50, True), Card("B", ARMY, 40, True), Card("C", ARMY, 5, True)]
    res = search(cards, capacity=2, required_power=80)
    assert res["best"]["send_back"] == ["C"]


def test_ties_prefer_verified_power_then_ids():
    cards = [Card("A", ARMY, 10, True), Card("X", RESERVE, 100, False), Card("Y", RESERVE, 90, True),
             Card("Z", RESERVE, 90, True)]
    res = search(cards, capacity=1, required_power=50)
    assert res["best"]["active"] == ["Y"]  # Y and Z tie on verified Power: the lower id wins; X is catalog only
    again = search(list(reversed(cards)), capacity=1, required_power=50)
    assert again["best"] == res["best"]


def test_cards_are_never_split_or_duplicated():
    res = search(case(), capacity=2, required_power=120)
    best = res["best"]
    assert len(best["active"]) == len(set(best["active"])) <= 2
    reserve_after = {"A", "B", "C", "D"} - set(best["active"])
    assert reserve_after == {"B", "D"}


def test_input_is_not_modified():
    cards = case()
    before = list(cards)
    search(cards, capacity=2, required_power=120)
    assert cards == before


def test_duplicate_ids_are_rejected():
    with pytest.raises(ValueError):
        search([Card("A", ARMY, 1), Card("A", RESERVE, 2)], 1, 1)


def _random_cards(rng, n_army, n_reserve):
    cards = []
    for i in range(n_army + n_reserve):
        power = None if rng.random() < 0.1 else rng.randint(0, 60)
        cards.append(Card(f"c{i:02d}", ARMY if i < n_army else RESERVE, power, rng.random() < 0.7,
                          rng.random() < 0.15, rng.choice(["x|", "y|", "z|"]), rng.randint(1, 20)))
    return cards


@pytest.mark.parametrize("seed", range(40))
def test_matches_direct_enumeration(seed):
    rng = random.Random(seed)
    n_army = rng.randint(0, 4)
    cards = _random_cards(rng, n_army, rng.randint(0, 6))
    capacity = rng.randint(max(1, n_army - 1), n_army + 2)
    required = rng.randint(0, 150)
    min_res = {"x|": rng.randint(0, 15)} if rng.random() < 0.4 else {}
    res = search(cards, capacity, required, min_res)
    expected = brute_force(cards, capacity, required, min_res)
    assert res["coverage"]["complete"]
    if expected:
        best = res["best"]
        assert best is not None
        assert (best["changes"], -best["power_verified"], tuple(best["active"])) == expected[0]
    else:
        assert res["best"] is None


def test_brute_force_is_independent_of_the_search_order():
    # Sanity check of the checker itself on the required case.
    assert brute_force(case(), 2, 120)[0] == (2, -120, ("A", "C"))
    assert brute_force(case(("A", "B")), 2, 120) == []


def _hard_case():
    """Every swap is worth it on Power, but the minimum Reserve rejects each plan: the bound cannot
    prune, so the search has to look at many states before it can say "no plan"."""
    cards = [Card(f"a{i:02d}", ARMY, 1, True, kind="a|", quantity=1) for i in range(10)]
    cards += [Card(f"r{i:02d}", RESERVE, 20, True, kind="k|", quantity=1) for i in range(40)]
    return cards, {"k|": 40}


def test_state_budget_stops_and_says_so():
    cards, min_res = _hard_case()
    res = search(cards, 10, 50, min_res, Limits(max_states=500))
    assert res["best"] is None
    assert res["coverage"]["complete"] is False and res["coverage"]["stop_reason"] == "max_states"
    assert res["coverage"]["examined"] == 500


def test_cancel_event_stops_the_search():
    cards, min_res = _hard_case()
    event = threading.Event()
    event.set()
    res = search(cards, 10, 50, min_res, Limits(cancel=event))
    assert res["coverage"]["stop_reason"] == "cancelled" and not res["coverage"]["complete"]
    assert res["coverage"]["examined"] == 1


def test_deadline_stops_the_search():
    cards, min_res = _hard_case()
    res = search(cards, 10, 50, min_res, Limits(seconds=0.0))
    assert res["coverage"]["stop_reason"] == "timeout" and not res["coverage"]["complete"]


def test_large_inventory_finishes_with_pruning():
    cards = [Card(f"a{i:02d}", ARMY, 10, True) for i in range(10)]
    cards += [Card(f"r{i:02d}", RESERVE, 10 + i, True) for i in range(40)]
    res = search(cards, 10, 160)
    assert res["coverage"]["complete"]
    best = res["best"]
    assert best["power_known"] >= 160
    # The fewest moves: each swap gains at most 49 - 10 = 39 Power; 60 more needs 2 swaps (4 moves).
    assert best["changes"] == 4
    # Branch and bound: far fewer states than every pair out x every pair in.
    assert res["coverage"]["examined"] < len(list(combinations(range(10), 2))) * len(list(combinations(range(40), 2))) // 4
