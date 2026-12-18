"""Contract and JavaScript behavior checks for Tiến độ without a browser dependency."""

import re
import shutil
import subprocess
from importlib import resources

import pytest

from poe2c import campaign_contracts, desktop

UI = resources.files("poe2c") / "ui"
JS = (UI / "campaign.js").read_text(encoding="utf-8")
CSS = (UI / "campaign.css").read_text(encoding="utf-8")


def _object_literal(name: str) -> str:
    m = re.search(rf"const {name} = \{{(.*?)\n\}};", JS, re.DOTALL)
    assert m, f"{name} not found in campaign.js"
    return m.group(1)


def _labels(name: str) -> dict[str, str]:
    return dict(re.findall(r'^\s*(\w+): "([^"]+)",?$', _object_literal(name), re.MULTILINE))


def test_page_inlines_the_campaign_screen():
    html = desktop.page_html()
    assert "renderCampaign" in html and ".campaign .camp-bar" in html
    assert html.count("</script>") == 1
    assert not re.search(r"<(script|link|img|iframe)[^>]+(src|href)=", html)
    assert "default-src 'none'" in html
    # The screen registers itself after app.js defined VIEWS (same script block).
    assert html.index("const VIEWS =") < html.index("VIEWS.campaign = renderCampaign")


def test_every_bridge_call_exists_on_the_api():
    names = set(re.findall(r'api\("(\w+)"', JS))
    assert {"campaign_overview", "campaign_correct", "campaign_record", "campaign_log_assign"} <= names
    missing = sorted(n for n in names if not callable(getattr(desktop.Api, n, None)))
    assert missing == []
    # Every call names its method literally, so the check above sees all of them.
    code = re.sub(r"/\*.*?\*/", "", JS, flags=re.DOTALL)
    assert not re.search(r"\bapi\((?!\")", code)


def test_no_html_parsing_or_dynamic_code():
    for bad in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function"):
        assert bad not in JS, bad
    assert not re.search(r"setTimeout\(\s*[\"'`]", JS)


def test_every_state_has_a_vietnamese_label():
    labels = _labels("CAMP_STATE_VI")
    assert set(labels) == set(campaign_contracts.STATES)
    assert labels["detected"] == "Đã thấy khu vực · cần xác nhận"
    assert labels["confirmed_missing"] == "Còn thiếu" and labels["excluded"] == "Nhánh khác đã chọn"
    assert all(labels[s] != s for s in labels)


def test_every_recommendation_kind_has_a_vietnamese_label():
    labels = _labels("CAMP_REC_VI")
    assert set(labels) == set(campaign_contracts.RECOMMENDATION_KINDS)
    assert all(labels[k] != k for k in labels)


def test_vocabularies_cover_the_contracts():
    def keys(name):
        m = re.search(rf"const {name} = \[(.*?)\];", JS, re.DOTALL)
        assert m, name
        return set(re.findall(r'\["(\w+)", "', m.group(1)))

    assert keys("CAMP_CATEGORIES") == set(campaign_contracts.CATEGORIES)
    assert keys("CAMP_REWARD_TYPES") == set(campaign_contracts.REWARD_TYPES)
    assert keys("CAMP_KINDS") == set(campaign_contracts.EVIDENCE_KINDS)
    from poe2c import campaign
    assert keys("CAMP_CORRECT") == set(campaign.CORRECTIONS)
    for src in campaign_contracts.EVIDENCE_SOURCES:
        assert re.search(rf"\b{src}: \"", JS), src


def test_no_screenshot_intake_is_left():
    # Screen recognition was removed; observations recorded from screenshots by older versions still show.
    assert "campaign_screen_" not in JS and "image/" not in JS and 'addEventListener("paste"' not in JS
    assert 'screenshot: "' in JS
    assert not any(n.startswith("campaign_screen_") for n in dir(desktop.Api))


def _rules(css: str):
    """(selector list, body) of every top-level rule; @-rules yield their name and block."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.DOTALL)
    depth, start, out = 0, 0, []
    head = ""
    for i, ch in enumerate(css):
        if ch == "{":
            if depth == 0:
                head = css[start:i].strip()
                body_start = i + 1
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                out.append((head, css[body_start:i]))
                start = i + 1
    assert depth == 0, "unbalanced braces in campaign.css"
    return out


def test_css_is_scoped_to_the_campaign_screen():
    rules = _rules(CSS)
    assert rules
    for head, body in rules:
        if head.startswith("@"):
            assert ".campaign" in body, head
            inner = [s for h, _ in _rules(body) for s in h.split(",")]
        else:
            inner = head.split(",")
        for sel in inner:
            assert sel.strip().startswith(".campaign"), sel


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_campaign_js_parses():
    run = subprocess.run(["node", "--check", str(UI / "campaign.js")], capture_output=True, text=True, timeout=60)
    assert run.returncode == 0, run.stderr


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_campaign_recommendations_and_manual_options():
    # Only the two registration statements need a browser at script load.
    setup = "const VIEWS = {}, document = {addEventListener() {}};\n"
    checks = """
    const assert = require("node:assert/strict");
    // Overview omits confirmed_gap, the complete list supplies it.
    for (const kind of ["claim_reward", "check_reward", "verify"]) {
      assert.equal(campRecGroup({kind})[0], "check");
      assert.equal(campRecGroup({kind, confirmed_gap: false})[0], "check");
    }
    assert.equal(campRecGroup({kind: "missing_reward"})[0], "gap");
    assert.equal(campRecGroup({kind: "blocker"})[0], "todo");

    const kinds = (category, rewards = []) => campManualKinds({category, rewards}).map(([k]) => k);
    const waypoint = kinds("waypoint");
    assert(waypoint.includes("waypoint_unlocked"));
    assert(!waypoint.includes("victory") && !waypoint.includes("reward_claimed"));
    const boss = kinds("boss", [{type: "spirit"}]);
    assert(boss.includes("victory") && boss.includes("reward_claimed"));
    assert(!boss.includes("waypoint_unlocked") && !boss.includes("troop_unlocked"));
    const battle = kinds("conquerors_mission", [{type: "troop_unlock"}]);
    assert(battle.includes("troop_unlocked") && battle.includes("defeat"));
    """
    run = subprocess.run(["node", "-"], input=setup + JS + checks, capture_output=True, encoding="utf-8", timeout=60)
    assert run.returncode == 0, run.stderr
