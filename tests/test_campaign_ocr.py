"""Screenshot intake for campaign progress: image input, field parsers, preview, confirm, privacy.

OCR output comes from a fake backend fed with synthetic lines (tests/fixtures/campaign_ocr); one test
runs the real Windows OCR on a PNG drawn here with a tiny pixel font, and skips when it is unavailable.
"""

from __future__ import annotations

import base64
import json
import socket
import struct
import zlib
from pathlib import Path

import pytest

import campaign_fixtures as cf
from poe2c import campaign, campaign_data, campaign_ocr, db

FIXTURES = json.loads((Path(__file__).parent / "fixtures" / "campaign_ocr" / "fake_lines.json").read_text("utf-8"))
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 64
BMP = b"BM" + b"\x00" * 12 + (40).to_bytes(4, "little") + b"\x00" * 40


class FakeBackend:
    engine_name = "fake"

    def __init__(self, lines: list[dict]):
        self.lines = lines
        self.paths: list[Path] = []
        self.existed: list[bool] = []

    def __call__(self, path: Path) -> list[dict]:
        self.paths.append(path)
        self.existed.append(path.is_file())
        return [dict(line) for line in self.lines]


@pytest.fixture
def scope(conn, monkeypatch) -> int:
    cf.install(monkeypatch)
    return campaign.set_scope(conn, "Hero", "Standard")["id"]


def use(monkeypatch, name_or_lines: str | list[dict]) -> FakeBackend:
    lines = FIXTURES[name_or_lines] if isinstance(name_or_lines, str) else name_or_lines
    backend = FakeBackend(lines)
    monkeypatch.setattr(campaign_ocr, "BACKEND", backend)
    return backend


def by(fields: list[dict], **want) -> list[dict]:
    return [f for f in fields if all(f.get(k) == v for k, v in want.items())]


def evidence_rows(conn) -> list:
    return conn.execute("SELECT * FROM campaign_evidence ORDER BY id").fetchall()


# ---------------------------------------------------------------- image input


@pytest.mark.parametrize("data, ext", [(PNG, "png"), (JPEG, "jpg"), (BMP, "bmp")])
def test_load_image_accepts_png_jpeg_bmp(data, ext):
    assert campaign_ocr.load_image(data) == (data, ext)


def test_load_image_decodes_data_url():
    url = "data:image/png;base64," + base64.b64encode(PNG).decode()
    assert campaign_ocr.load_image(url) == (PNG, "png")
    wrapped = "data:image/png;base64," + "\n".join(base64.b64encode(PNG).decode()[i:i + 20] for i in range(0, 96, 20))
    assert campaign_ocr.load_image(wrapped)[0] == PNG


@pytest.mark.parametrize("bad", [b"", b"hello world, not an image", b"BM too short", "C:/screens/shot.png",
                                 "data:text/plain;base64,aGVsbG8=", "data:image/png;base64,!!notbase64!!",
                                 "data:image/png;base64," + base64.b64encode(b"GIF89a....").decode(), 12345])
def test_load_image_rejects_non_images(bad):
    with pytest.raises(ValueError):
        campaign_ocr.load_image(bad)


def test_load_image_rejects_oversized_bytes_and_data_url(monkeypatch):
    with pytest.raises(ValueError, match="limit is 20 MB"):
        campaign_ocr.load_image(PNG + b"\x00" * campaign_ocr.MAX_IMAGE_BYTES)
    monkeypatch.setattr(campaign_ocr, "MAX_IMAGE_BYTES", 1000)
    big = "data:image/png;base64," + base64.b64encode(PNG + b"\x00" * 2000).decode()
    with pytest.raises(ValueError, match="larger than"):
        campaign_ocr.load_image(big)


def test_recognize_rejects_bad_input_before_any_ocr(conn, scope, monkeypatch):
    backend = use(monkeypatch, "battle_victory")
    with pytest.raises(ValueError):
        campaign_ocr.recognize(conn, scope, b"not an image")
    with pytest.raises(ValueError, match="screen must be one of"):
        campaign_ocr.recognize(conn, scope, PNG, "inventory")
    assert backend.paths == []


# ---------------------------------------------------------------- matching


def test_normalize_and_fuzzy_match_with_ocr_noise():
    assert campaign_ocr.normalize("Count Ge0nor") == "count geonor"
    assert campaign_ocr.normalize("Traitor’s  Passage!") == "traitors passage"
    assert campaign_ocr.normalize("+10% to Fire Resistance") == "10 to fire resistance"
    cands = campaign_ocr._candidates((o["name"], campaign_ocr.Target(o["name"], objective_id=o["id"]))
                                     for o in cf.catalog()["objectives"])
    ranked = campaign_ocr.match("Count Ge0nor", cands)
    assert ranked[0][1].objective_id == "a1.boss.count_geonor" and ranked[0][0] >= 0.92
    assert campaign_ocr.match("Defeat Count Gconor here", cands)[0][1].objective_id == "a1.boss.count_geonor"
    assert campaign_ocr.match("Settings", cands) == []


def test_numbers_must_agree_for_reward_wording():
    cands = campaign_ocr._candidates(campaign_ocr._reward_pairs(cf.catalog()))
    assert campaign_ocr.match("+5% to Fire Resistance", cands) == []
    assert campaign_ocr.match("+10% to Fire Resistance", cands)[0][1].reward_id == "a1.reward.fire_res"


# ---------------------------------------------------------------- screens (fake OCR, tiny catalog)


def test_battle_victory_names_mission_and_troop(conn, scope, monkeypatch):
    use(monkeypatch, "battle_victory")
    p = campaign_ocr.recognize(conn, scope, PNG, "battle_result")
    assert p["screen"] == "battle_result" and p["engine"] == "fake" and p["lines_found"] == 4
    battle = by(p["fields"], field="battle")[0]
    assert battle["kind"] == "victory" and battle["objective_id"] == "conq.faridun_gates"
    assert battle["area_id"] == "Conquerors_FaridunGates" and battle["confidence"] == "high"
    assert battle["needs_confirmation"] is False and battle["box"] == [0.42, 0.20, 0.16, 0.04]
    troop = by(p["fields"], field="troop")[0]
    assert troop["kind"] == "troop_unlocked" and troop["reward_id"] == "conq.reward.azak_shaman"
    assert troop["needs_confirmation"] is True and troop["confidence"] in ("medium", "low")
    assert [f["index"] for f in p["fields"]] == list(range(len(p["fields"])))


def test_battle_defeat_without_mission_needs_confirmation(conn, scope, monkeypatch):
    use(monkeypatch, "battle_defeat_unknown")
    p = campaign_ocr.recognize(conn, scope, PNG, "battle_result")
    [battle] = p["fields"]
    assert battle["kind"] == "defeat" and battle["objective_id"] is None and battle["value"] is None
    assert battle["needs_confirmation"] is True and battle["confidence"] == "low"


def test_battle_with_mission_but_no_outcome_is_an_attempt_to_confirm(conn, scope, monkeypatch):
    use(monkeypatch, [{"text": "Faridun Gates", "box": None}, {"text": "Start Battle", "box": None}])
    p = campaign_ocr.recognize(conn, scope, PNG, "battle_result")
    assert p["fields"][0]["kind"] == "attempt" and p["fields"][0]["needs_confirmation"] is True
    assert any("Victory/Defeat" in r for r in p["unsupported"])


def test_battle_with_both_outcome_words_needs_confirmation(conn, scope, monkeypatch):
    use(monkeypatch, [{"text": "VICTORY", "box": [0.4, 0.1, 0.2, 0.1]}, {"text": "Faridun Gates", "box": None},
                      {"text": "Defeat the enemy general", "box": [0.1, 0.5, 0.3, 0.03]}])
    battle = campaign_ocr.recognize(conn, scope, PNG, "battle_result")["fields"][0]
    assert battle["kind"] == "victory" and battle["needs_confirmation"] is True and battle["confidence"] == "low"


def test_quest_journal_is_conservative(conn, scope, monkeypatch):
    use(monkeypatch, "quest_journal")
    p = campaign_ocr.recognize(conn, scope, PNG, "quest_journal")
    book = by(p["fields"], objective_id="a1.quest.book")[0]
    assert book["kind"] == "in_progress" and book["needs_confirmation"] is True and book["value"] == "The Lost Book"
    town = by(p["fields"], objective_id="a1.quest.reach_town")[0]
    assert town["kind"] == "completed" and town["needs_confirmation"] is True
    assert all(f["confidence"] != "high" for f in p["fields"])
    assert not by(p["fields"], objective_id="a1.boss.count_geonor")


def test_rewards_screen_claims_only_with_confirmation(conn, scope, monkeypatch):
    use(monkeypatch, "rewards")
    p = campaign_ocr.recognize(conn, scope, PNG, "rewards")
    fire = by(p["fields"], reward_id="a1.reward.fire_res")
    assert len(fire) == 1 and fire[0]["text"] == "+10% to Fire Resistance"
    assert fire[0]["kind"] == "reward_claimed" and fire[0]["objective_id"] == "a1.quest.choice"
    assert fire[0]["confidence"] == "medium" and fire[0]["needs_confirmation"] is True
    spirit = by(p["fields"], reward_id="a2.reward.spirit")[0]
    assert spirit["objective_id"] == "a2.boss.jamanra"
    assert not by(p["fields"], text="+5% to Fire Resistance")


def test_campaign_map_reads_area_names(conn, scope, monkeypatch):
    use(monkeypatch, "campaign_map")
    p = campaign_ocr.recognize(conn, scope, PNG, "campaign_map")
    areas = {f["area_id"] for f in p["fields"]}
    assert areas == {"G1_1", "G1_5", "G1_15"}
    assert all(f["kind"] == "area_seen" and f["needs_confirmation"] for f in p["fields"])
    assert all(f["objective_id"] is None for f in p["fields"])


@pytest.mark.parametrize("name, screen", [("battle_victory", "battle_result"), ("quest_journal", "quest_journal"),
                                          ("rewards", "rewards"), ("campaign_map", "campaign_map")])
def test_auto_detects_the_screen(conn, scope, monkeypatch, name, screen):
    use(monkeypatch, name)
    assert campaign_ocr.recognize(conn, scope, PNG)["screen"] == screen


def test_auto_when_unsure_asks_to_confirm_every_field(conn, scope, monkeypatch):
    use(monkeypatch, [{"text": "Faridun Gates", "box": None}, {"text": "The Lost Book", "box": None}])
    p = campaign_ocr.recognize(conn, scope, PNG, "auto")
    assert p["fields"] and all(f["needs_confirmation"] for f in p["fields"])
    assert any("uncertain" in r for r in p["unsupported"])


def test_auto_with_nothing_recognizable(conn, scope, monkeypatch):
    use(monkeypatch, [{"text": "Options", "box": None}, {"text": "Exit to desktop", "box": None}])
    p = campaign_ocr.recognize(conn, scope, PNG)
    assert p["fields"] == [] and p["screen"] == "auto" and p["unsupported"]


def test_ambiguous_match_lists_alternatives(conn, monkeypatch):
    cat = cf.catalog()
    book = next(o for o in cat["objectives"] if o["id"] == "a1.quest.book")
    book["rewards"].append({"id": "a1.reward.book_spirit", "type": "spirit", "amount": 30, "detail": "+30 to Spirit",
                            "permanent": True})
    cf.install(monkeypatch, cat)
    sid = campaign.set_scope(conn, "Hero", "Standard")["id"]
    use(monkeypatch, [{"text": "+30 to Spirit", "box": None}])
    [f] = campaign_ocr.recognize(conn, sid, PNG, "rewards")["fields"]
    assert f["needs_confirmation"] is True and f["reward_id"] is None and f["confidence"] == "low"
    assert {a["reward_id"] for a in f["alternatives"]} == {"a2.reward.spirit", "a1.reward.book_spirit"}


def test_weak_match_needs_confirmation_with_top_three(conn, scope, monkeypatch):
    use(monkeypatch, [{"text": "Frdn Gs", "box": None}, {"text": "Victory", "box": None}])
    battle = campaign_ocr.recognize(conn, scope, PNG, "battle_result")["fields"][0]
    assert battle["score"] < campaign_ocr.MATCH_THRESHOLD
    assert battle["needs_confirmation"] is True and battle["confidence"] == "low"
    assert 1 <= len(battle["alternatives"]) <= 3
    assert battle["alternatives"][0]["objective_id"] == "conq.faridun_gates"


# ---------------------------------------------------------------- real 1.0 catalog names


def test_real_catalog_battle_and_journal():
    cat = campaign_data.load("1.0")
    lines = [{"text": "VICTORY", "box": None}, {"text": "Forest 0utpost", "box": None}]
    screen, fields, _ = campaign_ocr.parse(lines, cat)
    assert screen == "battle_result"
    assert fields[0]["objective_id"] == "a1.conquerors.forest_outpost" and fields[0]["kind"] == "victory"
    _, fields, _ = campaign_ocr.parse([{"text": "The Lost Lute", "box": None}], cat, "quest_journal")
    assert fields[0]["objective_id"] == "a1.quest.the_lost_lute"


def test_real_catalog_shared_reward_wording_is_ambiguous():
    cat = campaign_data.load("1.0")
    _, fields, _ = campaign_ocr.parse([{"text": "+30 to Spirit", "box": None}], cat, "rewards")
    assert fields[0]["reward_id"] is None and len(fields[0]["alternatives"]) >= 2
    _, fields, _ = campaign_ocr.parse([{"text": "5% increased maximum Life", "box": None}], cat, "rewards")
    assert fields[0]["reward_id"] == "a5.reward.mysterious_vial"


# ---------------------------------------------------------------- engine availability


def test_engine_unavailable_gives_empty_preview_with_reason(conn, scope, monkeypatch):
    monkeypatch.setattr(campaign_ocr, "BACKEND", campaign_ocr.windows_ocr)
    reason = "no English OCR language is installed"
    monkeypatch.setattr(campaign_ocr, "_probe", lambda: {"available": False, "engine": None, "languages": ["vi-VN"],
                                                         "reason": reason})
    assert campaign_ocr.engine_status() == {"available": False, "engine": None, "languages": ["vi-VN"],
                                            "reason": reason}
    p = campaign_ocr.recognize(conn, scope, PNG)
    assert p["fields"] == [] and p["engine"] is None and p["unsupported"] == [reason]
    assert p["preview_id"] and p["lines_found"] == 0


def test_backend_errors_become_unsupported_reasons(conn, scope, monkeypatch):
    def broken(path):
        raise campaign_ocr.OcrError("Windows OCR did not answer within 30 s")
    monkeypatch.setattr(campaign_ocr, "BACKEND", broken)
    p = campaign_ocr.recognize(conn, scope, PNG)
    assert p["fields"] == [] and "did not answer" in p["unsupported"][0]


def test_engine_status_off_windows(monkeypatch):
    campaign_ocr._probe.cache_clear()
    monkeypatch.setattr(campaign_ocr.sys, "platform", "linux")
    try:
        status = campaign_ocr.engine_status()
        assert status["available"] is False and "Windows" in status["reason"]
    finally:
        campaign_ocr._probe.cache_clear()


def test_powershell_command_is_one_stdin_line():
    cmd = campaign_ocr._stdin_command()
    assert cmd.count("\n") == 1 and cmd.endswith("\n") and "ScriptBlock" in cmd


# ---------------------------------------------------------------- privacy: files and network


def test_temp_file_is_removed_and_nothing_kept(conn, scope, monkeypatch):
    backend = use(monkeypatch, "battle_victory")
    p = campaign_ocr.recognize(conn, scope, PNG)
    assert backend.existed == [True] and not backend.paths[0].exists()
    assert p["kept_image"] is None
    assert not (db.data_dir() / campaign_ocr.IMAGES_DIR).exists()


def test_keep_image_saves_and_delete_image_removes(conn, scope, monkeypatch):
    use(monkeypatch, "battle_victory")
    p = campaign_ocr.recognize(conn, scope, PNG, keep_image=True)
    kept = Path(p["kept_image"])
    assert kept.parent == db.data_dir() / "campaign_screens" and kept.name == f"{p['preview_id']}.png"
    assert kept.read_bytes() == PNG
    assert campaign_ocr.delete_image(p["preview_id"])["deleted"] == 1 and not kept.exists()
    assert campaign_ocr.delete_image(p["preview_id"])["deleted"] == 0
    with pytest.raises(ValueError):
        campaign_ocr.delete_image("../../secrets")


def test_recognize_never_opens_a_socket(conn, scope, monkeypatch):
    use(monkeypatch, "quest_journal")

    def no_network(*args, **kwargs):
        raise AssertionError("campaign_ocr tried to open a network socket")
    monkeypatch.setattr(socket, "socket", no_network)
    monkeypatch.setattr(socket, "create_connection", no_network)
    assert campaign_ocr.recognize(conn, scope, PNG)["fields"]


# ---------------------------------------------------------------- confirm


def test_confirm_records_screenshot_evidence_with_detail(conn, scope, monkeypatch):
    use(monkeypatch, "battle_victory")
    p = campaign_ocr.recognize(conn, scope, PNG, "battle_result")
    battle = dict(by(p["fields"], field="battle")[0])
    troop = dict(by(p["fields"], field="troop")[0])
    edited_troop = {**troop, "kind": "reward_claimed"}
    out = campaign_ocr.confirm(conn, scope, p, [battle, edited_troop])
    assert len(out["evidence_ids"]) == 2
    rows = evidence_rows(conn)
    assert [r["source"] for r in rows] == ["screenshot", "screenshot"]
    assert rows[0]["kind"] == "victory" and rows[0]["objective_id"] == "conq.faridun_gates"
    assert rows[0]["confidence"] == "high" and rows[0]["is_correction"] == 0
    assert db.unpack(rows[0]["detail"]) == {"preview_id": p["preview_id"], "screen": "battle_result",
                                            "field": "battle", "ocr_value": "Faridun Gates", "edited": False}
    assert rows[1]["kind"] == "reward_claimed" and rows[1]["confidence"] == "high"
    assert db.unpack(rows[1]["detail"])["edited"] is True
    action = conn.execute("SELECT kind, summary FROM campaign_actions WHERE id=?", (out["action_id"],)).fetchone()
    assert action["kind"] == "screenshot" and "battle result" in action["summary"]
    view = campaign.evaluate(conn, scope).objective("conq.faridun_gates")
    assert view["state"] != "unknown"


def test_confirm_keeps_ocr_confidence_unless_edited(conn, scope, monkeypatch):
    use(monkeypatch, "quest_journal")
    p = campaign_ocr.recognize(conn, scope, PNG, "quest_journal")
    book = dict(by(p["fields"], objective_id="a1.quest.book")[0])
    campaign_ocr.confirm(conn, scope, p, [{**book, "confidence": "high"}])
    row = evidence_rows(conn)[0]
    assert row["confidence"] == book["confidence"] != "high"
    assert row["kind"] == "in_progress"


def test_confirm_ambiguous_field_after_player_picks(conn, scope, monkeypatch):
    use(monkeypatch, "battle_defeat_unknown")
    p = campaign_ocr.recognize(conn, scope, PNG, "battle_result")
    picked = {**p["fields"][0], "objective_id": "conq.faridun_gates"}
    campaign_ocr.confirm(conn, scope, p, [picked])
    row = evidence_rows(conn)[0]
    assert row["kind"] == "defeat" and row["confidence"] == "high"
    assert db.unpack(row["detail"])["ocr_value"] is None


def test_confirm_manual_entry_without_ocr(conn, scope, monkeypatch):
    monkeypatch.setattr(campaign_ocr, "_probe", lambda: {"available": False, "engine": None, "languages": [],
                                                         "reason": "off"})
    monkeypatch.setattr(campaign_ocr, "BACKEND", campaign_ocr.windows_ocr)
    p = campaign_ocr.recognize(conn, scope, PNG, "battle_result")
    campaign_ocr.confirm(conn, scope, p, [{"field": "battle", "kind": "victory", "objective_id": "conq.faridun_gates"}])
    row = evidence_rows(conn)[0]
    assert row["confidence"] == "high" and db.unpack(row["detail"])["edited"] is True


def test_confirm_unknown_id_raises_and_writes_nothing(conn, scope, monkeypatch):
    use(monkeypatch, "battle_victory")
    p = campaign_ocr.recognize(conn, scope, PNG, "battle_result")
    good = dict(p["fields"][0])
    with pytest.raises(campaign.CampaignError, match="unknown objective id"):
        campaign_ocr.confirm(conn, scope, p, [good, {**good, "objective_id": "a9.boss.nobody"}])
    with pytest.raises(campaign.CampaignError):
        campaign_ocr.confirm(conn, scope, p, [{**good, "objective_id": None, "area_id": None}])
    with pytest.raises(campaign.CampaignError):
        campaign_ocr.confirm(conn, scope, {"screen": "rewards"}, [good])
    assert evidence_rows(conn) == []
    assert conn.execute("SELECT COUNT(*) FROM campaign_actions").fetchone()[0] == 0


# ---------------------------------------------------------------- live Windows OCR (optional)

_GLYPHS = {
    "A": "00100 01010 10001 10001 11111 10001 10001", "C": "01110 10001 10000 10000 10000 10001 01110",
    "D": "11110 10001 10001 10001 10001 10001 11110", "E": "11111 10000 10000 11110 10000 10000 11111",
    "F": "11111 10000 10000 11110 10000 10000 10000", "G": "01110 10001 10000 10111 10001 10001 01111",
    "I": "01110 00100 00100 00100 00100 00100 01110", "N": "10001 11001 10101 10011 10001 10001 10001",
    "O": "01110 10001 10001 10001 10001 10001 01110", "R": "11110 10001 10001 11110 10100 10010 10001",
    "S": "01111 10000 10000 01110 00001 00001 11110", "T": "11111 00100 00100 00100 00100 00100 00100",
    "U": "10001 10001 10001 10001 10001 10001 01110", "V": "10001 10001 10001 01010 01010 00100 00100",
    "Y": "10001 10001 01010 00100 00100 00100 00100", " ": "00000 00000 00000 00000 00000 00000 00000",
}


def _text_png(lines: list[str], scale: int = 6) -> bytes:
    """A black-on-white grayscale PNG of upper-case text in a 5x7 pixel font (stdlib only)."""
    width = max(len(t) for t in lines) * 6 + 4
    rows: list[list[int]] = [[0] * width] * 3
    for text in lines:
        for r in range(7):
            row = [0, 0]
            for ch in text:
                row += [int(b) for b in _GLYPHS[ch].split()[r]] + [0]
            rows.append(row + [0] * (width - len(row)))
        rows += [[0] * width] * 5
    raw = b"".join((b"\x00" + bytes(0 if v else 255 for v in row for _ in range(scale))) * scale for row in rows)

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))
    header = struct.pack(">IIBBBBB", width * scale, len(rows) * scale, 8, 0, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


def _windows_ocr_ready() -> bool:
    try:
        return campaign_ocr.engine_status()["available"]
    except Exception:  # noqa: BLE001 - any probe failure means "skip"
        return False


@pytest.mark.skipif(not _windows_ocr_ready(), reason="Windows OCR with an English language is not available")
def test_live_windows_ocr_reads_a_drawn_victory_screen(conn, scope):
    data_url = "data:image/png;base64," + base64.b64encode(_text_png(["VICTORY", "FARIDUN GATES"])).decode()
    p = campaign_ocr.recognize(conn, scope, data_url)
    assert p["engine"] == campaign_ocr.ENGINE and p["lines_found"] >= 2
    battle = by(p["fields"], field="battle")[0]
    assert battle["kind"] == "victory" and battle["objective_id"] == "conq.faridun_gates"
    assert battle["box"] is not None and all(0 <= v <= 1 for v in battle["box"])
