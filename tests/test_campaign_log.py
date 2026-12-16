"""Campaign log: parsing, incremental import, sessions, discovery and following. All logs are synthetic."""

import os
import shutil
import threading
import time
import zlib
from datetime import datetime, timedelta

import pytest

from poe2c import campaign_db, campaign_log as cl, db

SEED = "987654321123"
CHAT = "secret chat phrase"
DAY = datetime(2026, 12, 14, 20, 0, 0)


def ln(minute: float, body: str, level: str = "INFO", tick: int | None = None) -> str:
    """A client line `minute` minutes after DAY."""
    t = DAY + timedelta(minutes=minute)
    tick = tick if tick is not None else 1000 + int(minute * 60_000)
    return f"{t:%Y/%m/%d %H:%M:%S} {tick} cff94598 [{level} Client 1234] {body}"


def opening(minute: float) -> str:
    return f"{DAY + timedelta(minutes=minute):%Y/%m/%d %H:%M:%S} ***** LOG FILE OPENING *****"


def gen(minute: float, area: str, level: int = 1) -> str:
    return ln(minute, f'Generating level {level} area "{area}" with seed {SEED}', level="DEBUG")


def entered(minute: float, name: str) -> str:
    return ln(minute, f": You have entered {name}.")


def level_up(minute: float, who: str, cls: str, level: int) -> str:
    return ln(minute, f": {who} ({cls}) is now level {level}")


def slain(minute: float, who: str) -> str:
    return ln(minute, f": {who} has been slain.")


def write(path, lines, newline="\n", trailing=True):
    text = newline.join(lines) + (newline if trailing else "")
    path.write_bytes(text.encode("utf-8"))
    return path


def append(path, lines, newline="\n"):
    with open(path, "ab") as f:
        f.write((newline.join(lines) + newline).encode("utf-8"))


def basic_lines(start: float = 0.0, who: str = "Alpha", cls: str = "Ranger"):
    return [opening(start), gen(start + 1, "G1_town", 1), entered(start + 1, "Clearfell Encampment"),
            ln(start + 2, f"#Troll: {CHAT}"), gen(start + 3, "G1_1", 1), level_up(start + 4, who, cls, 2),
            slain(start + 5, who), gen(start + 6, "G1_2", 2)]


def scope(conn, character="Alpha"):
    campaign_db.ensure(conn)
    with conn:
        cur = conn.execute("INSERT INTO campaign_scopes(character, league, created_at, updated_at)"
                           " VALUES(?, 'Standard', 'now', 'now')", (character,))
    return cur.lastrowid


def count(conn, table):
    return conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]


# ---------------------------------------------------------------- parsing


def test_parse_each_kind():
    ev = cl.parse_line(gen(0, "G3_town", 44) + "\r\n")
    assert ev == {"kind": "area_generated", "local_time": "2026-12-14T20:00:00", "tick": 1000, "area_id": "G3_town",
                  "area_level": 44, "area_name": None, "character": None, "class_name": None, "level": None}
    assert cl.parse_line(ln(0, 'Generating level 12 area "Conquerors_Ogham" with seed 5'))["area_id"] == "Conquerors_Ogham"
    assert cl.parse_line(entered(1, "The Riverbank"))["area_name"] == "The Riverbank"
    up = cl.parse_line(level_up(2, "Alpha_Two", "Blood Mage", 33))
    assert (up["kind"], up["character"], up["class_name"], up["level"]) == ("level_up", "Alpha_Two", "Blood Mage", 33)
    death = cl.parse_line(slain(3, "Alpha"))
    assert (death["kind"], death["character"], death["level"]) == ("death", "Alpha", None)
    op = cl.parse_line(opening(4))
    assert (op["kind"], op["local_time"], op["tick"]) == ("log_opened", "2026-12-14T20:04:00", None)
    assert cl.parse_line("***** LOG FILE OPENING *****") == {**op, "local_time": None}
    assert "seed" not in str(cl.parse_line(gen(0, "G1_1")))


@pytest.mark.parametrize("line", [
    ln(0, '#Troll: Generating level 99 area "G1_1" with seed 1'),
    ln(0, "Troll: : Foo (Ranger) is now level 99"),
    ln(0, "#Troll: : Foo (Ranger) is now level 99"),
    ln(0, "$Trader: : You have entered The Riverbank."),
    ln(0, "%Party: : Foo has been slain."),
    ln(0, "&Guild: : Foo has been slain."),
    ln(0, "@From Troll: : Foo (Ranger) is now level 99"),
    ln(0, "@To Troll: : You have entered G1_1."),
    ln(0, "#Troll: You have entered The Riverbank."),
    ln(0, "Troll: Foo (Ranger) is now level 99"),
    ln(0, "@From Troll: Foo has been slain."),
    ln(0, "%Party: Foo (Ranger) is now level 99"),
    ln(0, 'Troll: Generating level 99 area "G1_1" with seed 1'),
    ln(0, "Troll: ***** LOG FILE OPENING *****"),
    "#Troll: ***** LOG FILE OPENING *****",
    ln(0, ': Foo (Ranger) is now level 99 and more'),
    ln(0, 'Generating level 5 area "G1_1" with seed 1 extra'),
    ln(0, "Connecting to instance server"),
    "garbage",
    "",
])
def test_chat_and_other_lines_are_rejected(line):
    assert cl.parse_line(line) is None


# ---------------------------------------------------------------- import


def test_import_crlf_and_reimport_adds_nothing(conn, tmp_path):
    path = write(tmp_path / "Client.txt", basic_lines(), newline="\r\n")
    first = cl.import_file(conn, path, utc_offset_min=420)
    assert first["new_events"] == 7 and first["restarted"] is None and not first["partial_line"]
    assert first["offset"] == first["size"] == path.stat().st_size
    rows = conn.execute("SELECT kind, area_id, area_name, character FROM campaign_log_events ORDER BY id").fetchall()
    assert rows[2]["area_name"] == "Clearfell Encampment"  # no trailing \r
    assert {r["utc_offset_min"] for r in conn.execute("SELECT utc_offset_min FROM campaign_log_events")} == {420}
    assert {r["tz_certain"] for r in conn.execute("SELECT tz_certain FROM campaign_log_events")} == {0}
    again = cl.import_file(conn, path)
    assert (again["new_events"], again["bytes_read"], again["restarted"]) == (0, 0, None)
    assert count(conn, "campaign_log_events") == 7


def test_partial_last_line_waits_for_completion(conn, tmp_path):
    path = write(tmp_path / "Client.txt", basic_lines())
    full = path.read_bytes()
    with open(path, "ab") as f:
        f.write(gen(7, "G1_3").encode()[:30])
    res = cl.import_file(conn, path)
    assert res["partial_line"] and res["offset"] == len(full) and res["new_events"] == 7
    with open(path, "ab") as f:
        f.write(gen(7, "G1_3").encode()[30:] + b"\n")
    res = cl.import_file(conn, path)
    assert (res["new_events"], res["restarted"], res["partial_line"]) == (1, None, False)
    assert conn.execute("SELECT area_id FROM campaign_log_events ORDER BY id DESC").fetchone()[0] == "G1_3"


def test_copy_at_other_path_adds_nothing(conn, tmp_path):
    path = write(tmp_path / "Client.txt", basic_lines())
    cl.import_file(conn, path)
    copy = tmp_path / "backup" / "Client_old.txt"
    copy.parent.mkdir()
    shutil.copyfile(path, copy)
    res = cl.import_file(conn, copy)
    assert (res["new_events"], res["duplicates"]) == (0, 7)
    assert count(conn, "campaign_log_events") == 7 and count(conn, "campaign_log_sessions") == 1
    assert conn.execute("SELECT events FROM campaign_log_sessions").fetchone()[0] == 7


def test_truncation_restarts_from_zero(conn, tmp_path):
    path = write(tmp_path / "Client.txt", basic_lines())
    cl.import_file(conn, path)
    with open(path, "r+b") as f:
        f.truncate(40)
    res = cl.import_file(conn, path)
    assert res["restarted"] == "truncated" and res["offset"] == 0 and res["partial_line"]
    append(path, [gen(60, "G2_1")])  # grows again: the cursor stays valid
    assert cl.import_file(conn, path)["restarted"] is None


def test_rewrite_in_place_is_replaced(conn, tmp_path):
    path = write(tmp_path / "Client.txt", basic_lines())
    cl.import_file(conn, path)
    write(path, basic_lines(start=300) + [gen(320, "G2_town", 20)])
    res = cl.import_file(conn, path)
    assert res["restarted"] == "replaced" and res["new_events"] == 8
    assert count(conn, "campaign_log_files") == 1


def test_checkpoint_mismatch_restarts(conn, tmp_path):
    filler = [ln(2, f"Unrelated client line number {i:04d}") for i in range(100)]  # head stays the same
    path = write(tmp_path / "Client.txt", basic_lines()[:3] + filler + basic_lines()[3:])
    assert path.stat().st_size > cl.HEAD_BYTES + cl.CHECKPOINT_BYTES
    cl.import_file(conn, path)
    data = bytearray(path.read_bytes())
    data[-5] = ord("9")  # same head, same size, different bytes just before the cursor
    path.write_bytes(bytes(data))
    assert cl.import_file(conn, path)["restarted"] == "truncated"


def test_new_file_identity_marks_old_row_replaced(conn, tmp_path):
    path = write(tmp_path / "Client.txt", basic_lines())
    cl.import_file(conn, path)
    new = write(tmp_path / "next.txt", basic_lines(start=600, who="Beta", cls="Witch"))
    os.replace(new, path)
    res = cl.import_file(conn, path)
    assert res["restarted"] == "replaced" and res["new_events"] == 7
    states = [r[0] for r in conn.execute("SELECT state FROM campaign_log_files ORDER BY id")]
    assert states == ["replaced", "active"]


def test_missing_and_locked_files_return_errors(conn, tmp_path, monkeypatch):
    path = write(tmp_path / "Client.txt", basic_lines())
    cl.import_file(conn, path)
    path.unlink()
    res = cl.import_file(conn, path)
    assert "not found" in res["error"]
    assert conn.execute("SELECT state FROM campaign_log_files").fetchone()[0] == "missing"
    write(path, basic_lines())

    def locked(*args, **kwargs):
        raise PermissionError(13, "The process cannot access the file")

    with monkeypatch.context() as m:
        m.setattr(cl, "open", locked, raising=False)
        res = cl.import_file(conn, path)
    assert "locked" in res["error"] and "file_id" not in res
    assert cl.import_file(conn, path)["new_events"] == 0  # unlocked again: nothing new, nothing lost
    assert "error" in cl.import_file(conn, tmp_path)  # a folder, not a file


def test_small_batches_chunks_and_max_bytes_match_one_pass(conn, tmp_path, monkeypatch):
    lines = []
    for i in range(40):
        lines += [gen(i, f"G1_{i}"), ln(i, "Some unrelated client line " * 3), level_up(i, "Alpha", "Ranger", i + 1)]
    path = write(tmp_path / "Client.txt", lines)
    monkeypatch.setattr(cl, "BATCH_EVENTS", 7)
    monkeypatch.setattr(cl, "CHUNK_BYTES", 333)
    steps = 0
    while True:
        res = cl.import_file(conn, path, max_bytes=500)
        assert res["restarted"] is None and "error" not in res
        steps += 1
        if res["offset"] == res["size"]:
            break
    assert steps > 5 and count(conn, "campaign_log_events") == 80
    assert count(conn, "campaign_log_sessions") == 1
    assert conn.execute("SELECT events FROM campaign_log_sessions").fetchone()[0] == 80
    append(path, [gen(41, "G2_1")])
    assert cl.import_file(conn, path)["new_events"] == 1


# ---------------------------------------------------------------- sessions


def test_sessions_split_hints_and_nothing_assigned(conn, tmp_path):
    lines = basic_lines(0, "Alpha", "Ranger")
    lines += [level_up(10, "Alpha", "Ranger", 3), level_up(11, "Helper", "Warrior", 40)]  # party member
    lines += [gen(50, "G1_3")]                                    # 39 min later: gap
    lines += basic_lines(100, "Beta", "Witch")                    # LOG FILE OPENING
    path = write(tmp_path / "Client.txt", lines)
    res = cl.import_file(conn, path)
    sessions = cl.list_sessions(conn)["items"]
    assert len(sessions) == 4 and len(res["sessions"]) == 4
    by_reason = {s["start_reason"]: s for s in sessions}
    assert set(by_reason) == {"log_opened", "gap", "character_change"}
    assert [h["name"] for h in by_reason["character_change"]["character_hints"]] == ["Helper"]
    first = min(sessions, key=lambda s: s["started_local"])
    hints = {(h["name"], h["kind"]): h for h in first["character_hints"]}
    assert hints[("Alpha", "level_up")]["level"] == 3 and hints[("Alpha", "level_up")]["count"] == 2
    assert hints[("Alpha", "death")]["count"] == 1 and ("Helper", "level_up") not in hints
    assert first["events"] == 8 and first["counts"]["area_generated"] == 3 and first["area_events"] == 4
    newest = sessions[0]
    assert [h["name"] for h in newest["character_hints"]] == ["Beta", "Beta"]
    assert all(s["status"] == "unassigned" and s["scope_id"] is None for s in sessions)
    assert "lines" not in str(sessions) and CHAT not in str(sessions)


def test_session_continues_across_incremental_imports(conn, tmp_path):
    path = write(tmp_path / "Client.txt", basic_lines())
    cl.import_file(conn, path)
    append(path, [gen(10, "G1_4")])
    cl.import_file(conn, path)
    append(path, [gen(60, "G1_5")])
    cl.import_file(conn, path)
    reasons = [r[0] for r in conn.execute("SELECT start_reason FROM campaign_log_sessions ORDER BY id")]
    assert reasons == ["log_opened", "gap"]
    assert [r[0] for r in conn.execute("SELECT events FROM campaign_log_sessions ORDER BY id")] == [8, 1]


def session_layout(c):
    """Sessions as (key, start_reason, events, hint names), independent of row ids."""
    rows = c.execute("SELECT session_key, start_reason, events, character_hints FROM campaign_log_sessions"
                     " ORDER BY started_local, session_key").fetchall()
    return [(r[0], r[1], r[2], sorted({h["name"] for h in (db.unpack(r[3]) if r[3] else [])})) for r in rows]


def test_other_character_appended_after_assignment_gets_new_session(conn, tmp_path):
    path = write(tmp_path / "Client.txt", basic_lines(0, "Alpha", "Ranger"))
    cl.import_file(conn, path)
    (alpha_session,) = [s["session_id"] for s in cl.list_sessions(conn)["items"]]
    alpha = scope(conn, "Alpha")
    cl.assign_sessions(conn, [alpha_session], alpha)
    append(path, [gen(8, "G1_3", 3), level_up(9, "Alpha", "Ranger", 4)])   # same character: continues
    res = cl.import_file(conn, path)
    assert res["sessions"] == [alpha_session]
    append(path, [level_up(12, "Carol", "Witch", 40), gen(13, "G4_town", 65), entered(13, "Kingsmarch")])
    res = cl.import_file(conn, path)
    assert res["new_events"] == 3 and alpha_session not in res["sessions"]
    new = [s for s in cl.list_sessions(conn)["items"] if s["session_id"] != alpha_session]
    assert len(new) == 1 and new[0]["status"] == "unassigned" and new[0]["start_reason"] == "character_change"
    assert new[0]["events"] == 3 and [h["name"] for h in new[0]["character_hints"]] == ["Carol"]
    areas = {r["area_id"] for r in cl.events_for_scope(conn, alpha) if r["area_id"]}
    assert "G4_town" not in areas and "G1_3" in areas
    assert all(r["character"] in (None, "Alpha") for r in cl.events_for_scope(conn, alpha))


def test_incremental_and_whole_file_imports_give_the_same_sessions(conn, tmp_path, monkeypatch):
    parts = [basic_lines(0, "Alpha", "Ranger"),
             [gen(8, "G1_3"), level_up(9, "Alpha", "Ranger", 4)],
             [level_up(12, "Carol", "Witch", 40), gen(13, "G4_town", 65)],
             [slain(14, "Carol"), gen(15, "G4_1", 66)],
             [gen(60, "G4_2", 66)],
             basic_lines(100, "Beta", "Mercenary")]
    path = tmp_path / "Client.txt"
    path.write_bytes(b"")
    for part in parts:
        append(path, part)
        cl.import_file(conn, path)
    incremental = session_layout(conn)
    assert [r[1] for r in incremental] == ["log_opened", "character_change", "gap", "log_opened"]
    again = cl.import_file(conn, path)
    assert again["bytes_read"] == 0 and session_layout(conn) == incremental
    copy = tmp_path / "copy.txt"
    shutil.copyfile(path, copy)
    assert cl.import_file(conn, copy)["new_events"] == 0 and session_layout(conn) == incremental
    monkeypatch.setenv("POE2C_HOME", str(tmp_path / "fresh"))
    fresh = campaign_db.connect()
    try:
        cl.import_file(fresh, path)
        assert session_layout(fresh) == incremental
    finally:
        fresh.close()


def test_session_keys_are_stable_across_databases(tmp_path, monkeypatch):
    path = write(tmp_path / "Client.txt", basic_lines() + [gen(60, "G1_5")])
    keys = []
    for name in ("a", "b"):
        monkeypatch.setenv("POE2C_HOME", str(tmp_path / name))
        c = campaign_db.connect()
        cl.import_file(c, path)
        keys.append([r[0] for r in c.execute("SELECT session_key FROM campaign_log_sessions ORDER BY started_local")])
        c.close()
    assert keys[0] == keys[1] and len(keys[0]) == 2


def test_assign_unassign_ignore_round_trip(conn, tmp_path):
    path = write(tmp_path / "Client.txt", basic_lines() + basic_lines(100, "Beta", "Witch"))
    cl.import_file(conn, path)
    s1, s2 = sorted(s["session_id"] for s in cl.list_sessions(conn)["items"])
    alpha, beta = scope(conn, "Alpha"), scope(conn, "Beta")
    prev = cl.assign_sessions(conn, [s1], alpha)
    assert prev == {s1: (None, "unassigned")}
    assert [r["kind"] for r in cl.events_for_scope(conn, alpha)][0] == "log_opened"
    assert len(cl.events_for_scope(conn, alpha)) == 7 and cl.events_for_scope(conn, beta) == []
    prev = cl.assign_sessions(conn, [s1, s2], beta)
    assert prev == {s1: (alpha, "assigned"), s2: (None, "unassigned")}
    assert cl.events_for_scope(conn, alpha) == [] and len(cl.events_for_scope(conn, beta)) == 14
    assert cl.unassign_sessions(conn, [s1]) == {s1: (beta, "assigned")}
    assert cl.ignore_sessions(conn, [s2]) == {s2: (beta, "assigned")}
    assert cl.events_for_scope(conn, beta) == []
    assert cl.status(conn)["sessions"] == {"unassigned": 1, "assigned": 0, "ignored": 1}
    assigned = cl.list_sessions(conn, status="ignored")["items"]
    assert [s["session_id"] for s in assigned] == [s2]
    with pytest.raises(LookupError):
        cl.assign_sessions(conn, [s1], 9999)
    with pytest.raises(LookupError):
        cl.assign_sessions(conn, [s1, 12345], alpha)
    with pytest.raises(ValueError):
        cl.assign_sessions(conn, [s1], alpha, by="guess")
    assert conn.execute("SELECT status FROM campaign_log_sessions WHERE id=?", (s1,)).fetchone()[0] == "unassigned"


def test_events_for_scope_are_ordered(conn, tmp_path):
    path = write(tmp_path / "Client.txt", [opening(0), gen(1, "G1_1", 1), ln(1, ': Alpha (Ranger) is now level 2',
                                                                              tick=999_999), gen(2, "G1_2")])
    cl.import_file(conn, path)
    sid = cl.list_sessions(conn)["items"][0]["session_id"]
    sc = scope(conn)
    cl.assign_sessions(conn, [sid], sc)
    rows = cl.events_for_scope(conn, sc)
    assert [r["kind"] for r in rows] == ["log_opened", "area_generated", "level_up", "area_generated"]


def test_pagination(conn, tmp_path):
    lines = []
    for i in range(7):
        lines += [opening(i * 100), gen(i * 100 + 1, f"G1_{i}")]
    cl.import_file(conn, write(tmp_path / "Client.txt", lines))
    seen, cursor, pages = [], None, 0
    while True:
        page = cl.list_sessions(conn, cursor=cursor, limit=3)
        assert page["total"] == 7
        seen += [s["session_id"] for s in page["items"]]
        pages += 1
        cursor = page["next_cursor"]
        if cursor is None:
            break
    assert pages == 3 and len(set(seen)) == 7
    starts = [s["started_local"] for s in cl.list_sessions(conn, limit=50)["items"]]
    assert starts == sorted(starts, reverse=True)
    with pytest.raises(ValueError):
        cl.list_sessions(conn, cursor="abc")
    with pytest.raises(ValueError):
        cl.list_sessions(conn, status="bogus")


def test_nothing_raw_is_stored(conn, tmp_path):
    lines = basic_lines() + [ln(9, f"Troll: {CHAT}"), ln(9, f"@From Troll: {CHAT}")]
    cl.import_file(conn, write(tmp_path / "Client.txt", lines))
    tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'campaign_%'")]
    dump = []
    for table in tables:
        for row in conn.execute(f"SELECT * FROM {table}"):
            for value in row:
                if isinstance(value, bytes):
                    try:
                        value = zlib.decompress(value).decode("utf-8")
                    except zlib.error:
                        value = value.hex()
                dump.append(str(value))
    text = "\n".join(dump)
    assert SEED not in text and CHAT not in text and "Troll" not in text and "cff94598" not in text
    assert "G1_1" in text  # the scan does see stored values


# ---------------------------------------------------------------- path, discovery, status


def test_configured_path_and_status(conn, tmp_path):
    assert cl.configured_path(conn) is None
    path = write(tmp_path / "Client.txt", basic_lines())
    cand = cl.set_path(conn, path)
    assert cand["exists"] and cand["origin"] == "configured" and cl.configured_path(conn) == str(path)
    cl.import_file(conn, path)
    st = cl.status(conn)
    assert st["configured_path"] == str(path) and st["events"] == 7
    assert st["files"][0]["offset"] == path.stat().st_size and st["follow"]["running"] is False
    assert cl.set_path(conn, None) is None and cl.configured_path(conn) is None


def test_parse_libraryfolders():
    vdf = '''"libraryfolders"
{
	"0"
	{
		"path"		"C:\\\\Program Files (x86)\\\\Steam"
		"apps" { "2694490"		"123" }
	}
	"1"
	{
		"path"		"D:\\\\SteamLibrary"
	}
}'''
    assert cl.parse_libraryfolders(vdf) == [r"C:\Program Files (x86)\Steam", r"D:\SteamLibrary"]


def test_discover_with_injected_sources(conn, tmp_path, monkeypatch):
    def game(root):
        d = tmp_path / root / "Path of Exile 2"
        (d / "logs").mkdir(parents=True)
        write(d / "logs" / "Client.txt", basic_lines())
        return d

    running = game("proc")
    steam = tmp_path / "steamroot"
    lib = tmp_path / "lib2"
    (steam / "steamapps").mkdir(parents=True)
    (steam / "steamapps" / "libraryfolders.vdf").write_text(f'"path" "{str(lib).replace(chr(92), chr(92) * 2)}"')
    game("lib2/steamapps/common")
    drive = tmp_path / "drive"
    game("drive/Games")
    configured = tmp_path / "chosen" / "Client.txt"
    cl.set_path(conn, configured)

    monkeypatch.setattr(cl, "_process_image_paths", lambda: [str(running / "PathOfExileSteam.exe"),
                                                              str(tmp_path / "poe1" / "PathOfExile.exe"),
                                                              str(tmp_path / "x" / "notepad.exe")])
    monkeypatch.setattr(cl, "_steam_roots", lambda: [str(steam)])
    monkeypatch.setattr(cl, "_standalone_game_dirs", lambda: [str(running), str(tmp_path / "nowhere")])
    monkeypatch.setattr(cl, "_fixed_drives", lambda: [str(drive)])
    found = cl.discover(conn)
    by_origin = {}
    for c in found:
        by_origin.setdefault(c["origin"], []).append(c)
    assert by_origin["process"][0]["path"] == str(running / "logs" / "Client.txt")
    assert len(by_origin["process"]) == 1  # the PoE1 folder and other programs are skipped
    assert {c["path"] for c in by_origin["steam"]} == {
        str(steam / "steamapps" / "common" / "Path of Exile 2" / "logs" / "Client.txt"),
        str(lib / "steamapps" / "common" / "Path of Exile 2" / "logs" / "Client.txt")}
    assert [c["exists"] for c in by_origin["standalone"]] == [False]  # the running one is not listed twice
    assert [c["path"] for c in by_origin["common"]] == [str(drive / "Games" / "Path of Exile 2" / "logs" / "Client.txt")]
    assert by_origin["configured"][0]["exists"] is False
    assert [c["exists"] for c in found] == sorted((c["exists"] for c in found), reverse=True)
    assert all(set(c) == {"path", "origin", "exists", "size", "mtime"} for c in found)


def test_discover_survives_broken_sources(monkeypatch):
    def boom():
        raise OSError("registry unavailable")

    for name in ("_process_image_paths", "_steam_roots", "_standalone_game_dirs", "_fixed_drives"):
        monkeypatch.setattr(cl, name, boom)
    assert cl.discover() == []


# ---------------------------------------------------------------- follower


def wait_for(predicate, timeout=10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return False


def test_follower_picks_up_appended_lines(conn, tmp_path):
    path = write(tmp_path / "Client.txt", basic_lines())
    campaign_db.ensure(conn)
    follower = cl.Follower()
    try:
        st = follower.start(path, interval=0.05)
        assert st["running"] and st["path"] == str(path)
        assert follower.start(path, interval=0.05)["running"]  # idempotent
        assert wait_for(lambda: count(conn, "campaign_log_events") == 7)
        append(path, [gen(10, "G1_9")])
        assert wait_for(lambda: count(conn, "campaign_log_events") == 8)
        assert wait_for(lambda: (follower.status()["last_result"] or {}).get("offset") == path.stat().st_size)
        assert follower.status()["error"] is None
    finally:
        st = follower.stop()
    assert st["running"] is False
    append(path, [gen(11, "G1_10")])
    time.sleep(0.2)
    assert count(conn, "campaign_log_events") == 8


def test_follower_reports_missing_file(tmp_path):
    follower = cl.Follower()
    try:
        follower.start(tmp_path / "absent.txt", interval=0.05)
        assert wait_for(lambda: follower.status()["error"] is not None)
        assert "not found" in follower.status()["error"] and follower.status()["running"]
    finally:
        follower.stop()


def test_concurrent_starts_leave_one_stoppable_thread(conn, tmp_path):
    campaign_db.ensure(conn)
    paths = [write(tmp_path / f"Client{i}.txt", basic_lines(i * 100)) for i in range(4)]
    follower = cl.Follower()
    barrier = threading.Barrier(len(paths) * 2)

    def go(p):
        barrier.wait()
        follower.start(p, interval=0.05)

    starters = [threading.Thread(target=go, args=(p,)) for p in paths * 2]
    try:
        for t in starters:
            t.start()
        for t in starters:
            t.join(10)
        assert follower.status()["running"]
        assert len([t for t in threading.enumerate() if t.name == "poe2c-campaign-log"]) == 1
    finally:
        follower.stop()
    assert wait_for(lambda: not any(t.name == "poe2c-campaign-log" for t in threading.enumerate()))
    assert follower.status()["running"] is False
