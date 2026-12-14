"""Desktop window (pywebview on the system WebView2).

The UI is plain HTML/CSS/JS inlined into the window: no local web server, no open port.
JavaScript calls the `Api` methods below through pywebview's bridge. Each call opens and
closes its own database connection, so nothing is held between calls and the process ends
when the window closes.
"""

from __future__ import annotations

import json
import os
import time
import webbrowser
from contextlib import closing
from importlib import resources
from pathlib import Path
from typing import Any, Callable

from . import builds, character, cleanup, db, gamedata, passivemap, pobapp, pobfile

APP_TITLE = "PoE2 Companion"
BUILD_FILE_TYPES = ("Build guide (*.zip;*.build)", "All files (*.*)")


def _call(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    try:
        with closing(db.connect()) as conn:
            return fn(conn, *args, **kwargs)
    except (LookupError, ValueError, OSError, pobfile.PobError) as e:
        return {"error": str(e)}


class Api:
    """Methods callable from JavaScript as `window.pywebview.api.<name>(...)`."""

    def __init__(self) -> None:
        self._window = None  # set after the window exists; underscore keeps it out of the JS bridge

    # ------------------------------------------------------------ main screen

    def overview(self, level: int | None = None, build: str | int | None = None, sync: bool = True) -> dict[str, Any]:
        """Settings, builds, the character (after syncing new PoB saves) and the guide comparison."""
        def run(conn):
            out: dict[str, Any] = {"settings": character.settings(conn), "builds": builds.list_builds(conn)}
            try:
                out["character"] = character.character_view(conn, sync=sync)
            except LookupError as e:
                out["character"] = {"error": str(e)}
            if out["builds"] and "error" not in out["character"]:
                try:
                    out["compare"] = character.compare(conn, build or None, level or None, sync=False)
                except LookupError as e:
                    out["compare"] = {"error": str(e)}
            return out
        return _call(run)

    def stage(self, level: int, build: str | int | None = None) -> dict[str, Any]:
        return _call(builds.stage_view, int(level), build or None)

    def stage_changes(self, from_level: int, to_level: int, build: str | int | None = None) -> dict[str, Any]:
        return _call(builds.stage_changes, int(from_level), int(to_level), build or None)

    def history(self) -> Any:
        return _call(character.history)

    # ------------------------------------------------------------ passive tree map

    def tree_layout(self) -> dict[str, Any]:
        """Positions, links and names of the whole tree (about 0.7 MB): the page asks once and keeps it."""
        return _call(passivemap.layout)

    def passive_plan(self, stage: int | None = None, build: str | int | None = None) -> dict[str, Any]:
        return _call(passivemap.plan, None if stage is None else int(stage), build or None)

    # ------------------------------------------------------------ settings & imports

    def settings(self) -> dict[str, Any]:
        def run(conn):
            exe = pobapp.find_exe(conn)
            return {**character.settings(conn), "game_data": gamedata.status(conn), "database": str(db.db_path()),
                    "pob_exe": str(exe) if exe else None,
                    "builds": builds.list_builds(conn),
                    "snapshots": conn.execute("SELECT count(*) FROM character_snapshots").fetchone()[0]}
        return _call(run)

    def set_character(self, name: str) -> dict[str, Any]:
        name = (name or "").strip()
        if not name:
            return {"error": "character name is empty"}
        return _call(character.configure, name, None)

    def choose_pob_folder(self) -> dict[str, Any] | None:
        import webview
        picked = self._window.create_file_dialog(webview.FileDialog.FOLDER) if self._window else None
        if not picked:
            return None
        return _call(character.configure, None, Path(picked[0]))

    def open_pob(self) -> dict[str, Any]:
        return _call(pobapp.open_pob)

    def choose_pob_exe(self) -> dict[str, Any] | None:
        import webview
        picked = self._window.create_file_dialog(webview.FileDialog.OPEN, file_types=("Program (*.exe)",)) if self._window else None
        if not picked:
            return None
        return _call(pobapp.set_exe, Path(picked[0]))

    def import_build_dialog(self) -> dict[str, Any] | None:
        import webview
        picked = self._window.create_file_dialog(webview.FileDialog.OPEN, allow_multiple=True,
                                                 file_types=BUILD_FILE_TYPES) if self._window else None
        if not picked:
            return None
        results = _call(builds.import_paths, [Path(p) for p in picked])  # an error per path that fails
        return {"results": [results] if isinstance(results, dict) else results}

    def import_character(self, text: str) -> dict[str, Any]:
        text = (text or "").strip()
        if not text:
            return {"error": "paste a Path of Building code, link or .xml path"}
        return _call(character.import_source, text, None)

    def update_gamedata(self) -> dict[str, Any]:
        return _call(gamedata.update)

    def clean(self, dry_run: bool = True, keep_snapshots: int | None = None) -> dict[str, Any]:
        try:
            return cleanup.clean(bool(dry_run), int(keep_snapshots) if keep_snapshots else None)
        except (OSError, ValueError) as e:
            return {"error": str(e)}

    # ------------------------------------------------------------ small helpers

    def get_prefs(self) -> dict[str, Any]:
        def run(conn):
            raw = db.get_meta(conn, "ui_prefs")
            return json.loads(raw) if raw else {}
        return _call(run)

    def set_prefs(self, prefs: dict[str, Any]) -> dict[str, Any]:
        def run(conn):
            with conn:
                db.set_meta(conn, "ui_prefs", json.dumps(prefs or {}))
            return {"ok": True}
        return _call(run)

    def open_url(self, url: str) -> dict[str, Any]:
        if not isinstance(url, str) or not url.startswith(("https://", "http://")):
            return {"error": "only web links can be opened"}
        webbrowser.open(url)
        return {"ok": True}


def page_html() -> str:
    ui = resources.files("poe2c") / "ui"
    html = (ui / "index.html").read_text(encoding="utf-8")
    css = (ui / "style.css").read_text(encoding="utf-8")
    js = (ui / "app.js").read_text(encoding="utf-8")
    return html.replace("/*__CSS__*/", _inline_safe(css)).replace("/*__JS__*/", _inline_safe(js))


def _inline_safe(text: str) -> str:
    # Keep inline <script>/<style> blocks from being closed early by their own contents.
    return text.replace("</script", "<\\/script").replace("</style", "<\\/style")


def _icon() -> str | None:
    # Given as a file so the window gets every size (16 px title bar, 24-48 px taskbar). Without it
    # pywebview takes the exe's single 32 px icon and the taskbar shows a scaled copy.
    icon = resources.files("poe2c") / "ui" / "app.ico"
    return str(icon) if icon.is_file() else None


def _open_window(**kwargs: Any):
    import webview

    # Software rendering by default: the UI is text and tables, and the GPU stays with the game.
    # POE2C_GPU=1 turns hardware acceleration back on.
    if os.environ.get("POE2C_GPU") != "1":
        os.environ.setdefault("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS",
                              "--disable-gpu --disable-features=ElasticOverscroll")
    api = Api()
    window = webview.create_window(
        APP_TITLE, html=page_html(), js_api=api, width=1180, height=800, min_size=(860, 560),
        background_color="#101113", text_select=True, **kwargs,
    )
    api._window = window
    return webview, window


def main(debug: bool = False) -> None:
    webview, _ = _open_window()
    # private_mode: WebView2's profile folder is deleted on exit; UI preferences live in the database.
    webview.start(debug=debug, private_mode=True, icon=_icon())


def self_test(report: Path, timeout: float = 30.0) -> int:
    """Open the window minimized, wait for the first screen, record the result, close. Exit code 0 = ok."""
    result: dict[str, Any] = {"ok": False}
    webview, window = _open_window(minimized=True)

    def check() -> None:
        started = time.monotonic()
        try:
            while time.monotonic() - started < timeout:
                try:  # first screen done: something in the view, no loading text left
                    rendered = window.evaluate_js(
                        "(() => { const v = document.getElementById('view').innerText,"
                        " t = document.getElementById('topbar').innerText;"
                        " return v.length > 0 && !v.includes('Đang tải') && !t.includes('Đang đọc'); })()")
                except Exception:  # bridge not ready yet
                    rendered = False
                if rendered:
                    result.update(ok=True, first_render_s=round(time.monotonic() - started, 2),
                                  view=window.evaluate_js("document.getElementById('view').innerText.slice(0, 200)"))
                    break
                time.sleep(0.1)
            errors = window.evaluate_js("window.__errors") or []
            result["js_errors"] = errors
            result["ok"] = result["ok"] and not errors
        except Exception as e:  # report instead of hanging the build
            result["error"] = repr(e)
        finally:
            window.destroy()

    webview.start(check, private_mode=True)
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    main()
