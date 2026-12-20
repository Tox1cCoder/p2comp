"""Clipboard scanning with a stand-in clipboard: what is read, stored and ignored."""

import time
from pathlib import Path

import pytest

from poe2c import character, clipboard_win, stash
from poe2c.clipboard_win import ClipboardLocked, Foreground, Scanner

FIX = Path(__file__).resolve().parent / "fixtures" / "stash"
GAME = Foreground("pathofexile_x64steam.exe", "POEWindowClass")
NOTEPAD = Foreground("notepad.exe", "Notepad")


class FakeClipboard:
    def __init__(self, text: str | None = "something copied before"):
        self.seq, self.text, self.fg = 1, text, GAME
        self.reads = 0
        self.locked = 0

    def copy(self, text: str | None, fg: Foreground = GAME) -> None:
        self.text, self.fg = text, fg
        self.seq += 1

    def sequence(self) -> int:
        return self.seq

    def foreground(self) -> Foreground:
        return self.fg

    def read_text(self) -> str | None:
        if self.locked:
            self.locked -= 1
            raise ClipboardLocked()
        self.reads += 1
        return self.text


def wait_for(cond, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


@pytest.fixture
def scope(conn):
    character.import_source(conn, str(FIX / "minimal_pob.xml"))
    return stash.get_scope(conn)


def test_scan_stores_items_copied_in_game_only(conn, scope):
    clip = FakeClipboard(FIX.joinpath("bow_rare.txt").read_text(encoding="utf-8"))  # already there: never read
    beeps = []
    s = Scanner(scope["id"], tab="Tab 1", source=clip, poll=0.01, beep=beeps.append)
    s.start()
    time.sleep(0.1)
    assert clip.reads == 0
    clip.copy(FIX.joinpath("quiver_rare.txt").read_text(encoding="utf-8"), fg=NOTEPAD)
    time.sleep(0.1)
    assert clip.reads == 0 and s.counters["other_app"] == 1  # other program: not even read
    clip.copy("Hello, this is a chat message")
    assert wait_for(lambda: s.counters["not_item"] == 1)
    clip.copy(FIX.joinpath("currency.txt").read_text(encoding="utf-8"))
    clip.copy(FIX.joinpath("quiver_rare.txt").read_text(encoding="utf-8"))
    assert wait_for(lambda: any(e["status"] == "added" for e in s.events))
    clip.locked = 2  # the game still holds the clipboard for a moment
    clip.copy(FIX.joinpath("ring_advanced.txt").read_text(encoding="utf-8"))
    assert wait_for(lambda: len([e for e in s.events if e["status"] == "added"]) == 2)
    status = s.stop()
    assert not status["running"] and status["end_reason"] == "stopped"
    assert status["session"]["added"] == 2 and status["session"]["end_reason"] == "stopped"
    assert beeps == ["added", "added"]
    items = stash.list_items(conn, scope["id"], include_raw=True)["items"]
    assert sorted(i["name"] for i in items) == ["Gloom Knuckle", "Glyph Flight"]
    assert all(i["tab"] == "Tab 1" and i["source"] == "clipboard" for i in items)
    assert "raw" not in status["events"][0]  # events carry names, never the copied text


def test_scan_copied_twice_and_too_long(conn, scope):
    clip = FakeClipboard()
    s = Scanner(scope["id"], source=clip, poll=0.01, sound=False)
    s.start()
    quiver = FIX.joinpath("quiver_rare.txt").read_text(encoding="utf-8")
    clip.copy(quiver)
    assert wait_for(lambda: len(s.events) == 1)
    time.sleep(0.05)
    clip.copy(quiver)  # within a second: the same copy event
    assert wait_for(lambda: s.counters["repeated"] == 1)
    clip.copy("Rarity: Rare\n--------\n" + "x" * 70000)
    assert wait_for(lambda: s.counters["not_item"] == 1)
    s.stop()
    assert stash.list_items(conn, scope["id"])["total"] == 1


def test_scan_stores_waystone(conn, scope):
    clip = FakeClipboard()
    scanner = Scanner(scope["id"], source=clip, poll=0.01, sound=False)
    scanner.start()
    try:
        raw = FIX.joinpath("waystone_magic.txt").read_text(encoding="utf-8")
        clip.copy(raw.replace("\n", "\r\n"))
        assert wait_for(lambda: len(scanner.events) == 1)
        assert scanner.events[0]["status"] == "added"
    finally:
        scanner.stop()
    items = stash.list_items(conn, scope["id"], {"category": "waystone"})["items"]
    assert len(items) == 1 and items[0]["source"] == "clipboard"


def test_scan_stops_when_idle(conn, scope):
    clip = FakeClipboard()
    s = Scanner(scope["id"], source=clip, poll=0.01, idle_timeout=0.2)
    s.start()
    assert wait_for(lambda: not s.running, 3)
    assert s.status()["session"]["end_reason"] == "timeout"


def test_one_scanner_per_process(conn, scope):
    clip = FakeClipboard()
    first = clipboard_win.start(scope["id"], source=clip, poll=0.01)
    again = clipboard_win.start(scope["id"], source=clip, poll=0.01)
    assert first["running"] and again["note"] == "already scanning"
    assert clipboard_win.status()["running"]
    assert not clipboard_win.stop("app_closed")["running"]
    assert clipboard_win.status()["session"]["end_reason"] == "app_closed"

    with conn:  # the data folder was cleaned while the app stayed open
        conn.execute("DELETE FROM stash_sessions")
    gone = clipboard_win.status()
    assert gone["running"] is False and gone["session"] is None


def test_foreground_rules():
    assert GAME.is_game and Foreground("PathOfExile.exe", None).is_game
    assert Foreground(None, "POEWindowClass").is_game
    assert not NOTEPAD.is_game and not Foreground("chrome.exe", "Chrome_WidgetWin_1").is_game
    assert not Foreground(None, None).is_game


@pytest.mark.skipif(clipboard_win.platform_problem() is not None, reason="Windows only")
def test_windows_clipboard_reads_sequence_and_foreground():
    c = clipboard_win.WinClipboard()
    assert isinstance(c.sequence(), int)
    assert isinstance(c.foreground(), Foreground)
