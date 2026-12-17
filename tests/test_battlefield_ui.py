"""Trận đánh screen: contract checks against the bridge and the service, JS behaviour without a browser."""

import re
import shutil
import subprocess
from importlib import resources

import pytest

from poe2c import battlefield, desktop, formation
from test_campaign_ui import _rules

UI = resources.files("poe2c") / "ui"
JS = (UI / "battlefield.js").read_text(encoding="utf-8")
CSS = (UI / "battlefield.css").read_text(encoding="utf-8")
needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")


def _keys(name: str) -> set[str]:
    m = re.search(rf"const {name} = \{{(.*?)\n?\}};", JS, re.DOTALL)
    assert m, name
    return set(re.findall(r'(?:^|[{,])\s*(\w+): "', m.group(1), re.MULTILINE))


def test_page_inlines_the_battlefield_screen():
    html = desktop.page_html()
    assert "renderBattlefield" in html and ".battlefield .bf-bar" in html
    assert '<button data-view="battlefield">Trận đánh</button>' in html
    assert html.count("</script>") == 1 and "default-src 'none'" in html
    assert not re.search(r"<(script|link|img|iframe)[^>]+(src|href)=", html)
    assert html.index("const VIEWS =") < html.index("VIEWS.battlefield = renderBattlefield")
    assert html.index("function campDetailCard") < html.index("function bfOpenFromCampaign")
    assert desktop.FEATURE_UI == ("campaign", "battlefield")


def test_every_bridge_call_exists_and_is_guarded():
    names = set(re.findall(r'api\("(\w+)"', JS))
    assert {"battle_overview", "battle_save_army", "battle_view", "battle_save_prep", "battle_recommend",
            "battle_cancel", "battle_tooltip"} <= names
    assert sorted(n for n in names if not callable(getattr(desktop.Api, n, None))) == []
    code = re.sub(r"/\*.*?\*/", "", JS, flags=re.DOTALL)
    assert not re.search(r"\bapi\((?!\")", code)
    for n in names:
        assert getattr(desktop.Api, n).__wrapped__  # bad arguments come back as {"error": ...}


def test_no_html_parsing_dynamic_code_or_native_dialogs():
    for bad in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function",
                "confirm(", "alert(", "prompt("):
        assert bad not in JS, bad


def test_labels_cover_the_service_vocabulary():
    assert _keys("BF_NEED_VI") == set(battlefield.NEEDS)
    assert _keys("BF_BLOCKER_VI") == set(battlefield.BLOCKERS)
    assert _keys("BF_STATUS_VI") == set(battlefield.STATUSES)
    assert _keys("BF_STOP_VI") == {"found", "exhausted", "max_states", "timeout", "cancelled"}
    assert _keys("BF_SOURCE_VI") == {"tooltip", "manual", "catalog"}
    assert "Power địch" in JS and "Power yêu cầu để Attack" in JS  # two separate fields


def test_service_codes_are_all_declared():
    src = (resources.files("poe2c") / "battlefield.py").read_text(encoding="utf-8")
    used = set(re.findall(r'_need\("(\w+)"', src))
    assert used <= set(battlefield.NEEDS) | set(battlefield.BLOCKERS)
    assert formation.DEFAULT_MAX_STATES > 0


def test_css_is_scoped_to_the_battlefield_screen():
    rules = _rules(CSS)
    assert rules
    for head, _ in rules:
        assert not head.startswith("@"), head
        for sel in head.split(","):
            assert sel.strip().startswith(".battlefield"), sel


@needs_node
def test_battlefield_js_parses():
    run = subprocess.run(["node", "--check", str(UI / "battlefield.js")], capture_output=True, text=True, timeout=60)
    assert run.returncode == 0, run.stderr


@needs_node
def test_rows_power_and_payloads():
    setup = "const VIEWS = {}; const state = { view: 'x' };\n"
    checks = """
    const assert = require("node:assert/strict");
    // Tooltip D: 19 x 7 = 133; typing 138 is flagged.
    assert.deepEqual(bfRowPower({ quantity: 19, unit_power: 7, stack_power: 133 }), { power: 133, mismatch: false, expected: null });
    const bad = bfRowPower({ quantity: "19", unit_power: "7", stack_power: "138" });
    assert.equal(bad.mismatch, true); assert.equal(bad.expected, 133); assert.equal(bad.power, 138);
    assert.equal(bfRowPower({ quantity: 19, unit_power: 7 }).power, 133);
    assert.equal(bfRowPower({ quantity: 19 }).power, null);   // unknown, not 0
    assert.equal(bfNum(""), null); assert.equal(bfNum("0"), 0);

    bfState.ov = { troops: [{ key: "azak_shaman", name: "Azak Shaman", unit_power: 7 }] };
    bfState.armyMeta = { roster_id: 3, base_revision: 2, reserve_complete: null, capacity: 8, army_power_shown: 1262,
                         confirmation: "confirmed" };
    bfState.rows = [
      { stack_id: "s1", compartment: "army", troop_key: null, name: "azak shaman", variant: "", quantity: 19,
        unit_power: 7, stack_power: null, power_source: "catalog", locked: true },
      { stack_id: null, compartment: "reserve", troop_key: null, name: "Mystery card", variant: "", quantity: "12",
        unit_power: null, stack_power: null, power_source: null, locked: false },
      { stack_id: null, compartment: "reserve", troop_key: null, name: "", variant: "", quantity: null,
        unit_power: null, stack_power: null, power_source: null, locked: false },
    ];
    const p = bfArmyPayload();
    assert.equal(p.roster_id, 3); assert.equal(p.base_revision, 2); assert.equal(p.stacks.length, 2);
    assert.equal(p.stacks[0].troop_key, "azak_shaman"); assert.equal(p.stacks[0].custom_name, null);
    assert.equal(p.stacks[0].locked, true);
    assert.equal(p.stacks[1].troop_key, null); assert.equal(p.stacks[1].custom_name, "Mystery card");
    assert.equal(p.stacks[1].quantity, 12);
    bfState.rows.push({ compartment: "army", name: "", quantity: 4 });
    assert.throws(() => bfArmyPayload(), /chọn loại quân/);

    // Source after the tooltip total is cleared: back to the catalog only while the unit Power is the catalog's.
    assert.equal(bfSourceAfter({ troop_key: "azak_shaman", unit_power: 7, power_source: "tooltip" }, null), "catalog");
    assert.equal(bfSourceAfter({ troop_key: "azak_shaman", unit_power: 8, power_source: "tooltip" }, null), "manual");
    assert.equal(bfSourceAfter({ troop_key: "azak_shaman", unit_power: 7, power_source: "manual" }, null), "manual");
    assert.equal(bfSourceAfter({ unit_power: null }, null), null);
    assert.equal(bfSourceAfter({}, 133), "tooltip");

    bfState.battleKey = "a1.conquerors.forest_outpost";
    bfState.prep = { id: 5, revision: 1, required_power: 120, enemy_power: 150, tray_power: null, deployed_power: 0,
      supplies_required: null, supplies_available: null, capacity: null, requires_siege: false, siege_ready: null,
      field_empty: true, trayText: "18, 20 16;2", min_reserve: [{ name: "Azak Shaman", variant: "", quantity: 5 }],
      link: true };
    const prep = bfPrepPayload();
    assert.deepEqual(prep.tray, [18, 20, 16, 2]);
    assert.equal(prep.required_power, 120); assert.equal(prep.enemy_power, 150);
    assert.equal(prep.objective_id, "a1.conquerors.forest_outpost"); assert.equal(prep.roster_id, 3);
    assert.deepEqual(prep.min_reserve, [{ troop_key: "azak_shaman", custom_name: null, variant: "", quantity: 5 }]);
    bfState.prep.trayText = "18, -2";
    assert.throws(() => bfPrepPayload(), /Khay/);
    bfState.prep.trayText = "";
    bfState.battleKey = "custom:Act 6 skirmish"; bfState.act = 6;
    const custom = bfPrepPayload();
    assert.equal(custom.objective_id, null); assert.equal(custom.custom_name, "Act 6 skirmish"); assert.equal(custom.act, 6);
    """
    run = subprocess.run(["node", "-"], input=setup + JS + checks, capture_output=True, encoding="utf-8", timeout=60)
    assert run.returncode == 0, run.stderr
