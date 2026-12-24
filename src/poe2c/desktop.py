"""Desktop window (pywebview on the system WebView2).

The UI is plain HTML/CSS/JS inlined into the window: no local web server, no open port.
JavaScript calls the `Api` methods below through pywebview's bridge. Each call opens and
closes its own database connection, so nothing is held between calls and the process ends
when the window closes.
"""

from __future__ import annotations

import base64
import functools
import hashlib
import json
import os
import sqlite3
import sys
import tempfile
import threading
import time
import webbrowser
import zlib
from contextlib import closing
from importlib import resources
from pathlib import Path
from typing import Any, Callable

from . import (appraise, army, battlefield, builds, campaign, campaign_log, character, cleanup, clipboard_win, compare, db, evaluator, gamedata, guidehtml,
               itemtext, optimizer, passivemap, pobapp, pobfile, pobimport, pobpatch, stash)

APP_TITLE = "PoE2 Companion"
BUILD_FILE_TYPES = ("Build guide (*.zip;*.build)", "All files (*.*)")

# calc_setup results by (PoB XML as calculated, calculation options, engine). The Tối ưu đồ screen asks
# on every render, including after each window focus; without this every ask after the idle worker
# was closed (2 min) starts Path of Building again (about 2 s and 300 MB) to repeat the same answer.
_SETUP_CACHE: dict[tuple[str, str, str], dict[str, Any]] = {}
_SETUP_CACHE_SIZE = 8
_setup_lock = threading.Lock()


def _call(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    try:
        with closing(db.connect()) as conn:
            return fn(conn, *args, **kwargs)
    except pobimport.ImportFailed:
        raise  # a RuntimeError with a code: update_from_game passes it on
    except (LookupError, ValueError, OSError, RuntimeError, sqlite3.Error, pobfile.PobError, itemtext.ItemTextError,
            stash.StashError, evaluator.EngineError) as e:  # sqlite3.Error: e.g. locked by the MCP process
        return {"error": str(e), "kind": type(e).__name__}


def _int(v: Any) -> int | None:
    return None if v in (None, "") else int(v)


def _worn_view(e: dict[str, Any]) -> dict[str, Any]:
    """A worn item for the tooltip shown next to a stash item (the page's itemTooltip format)."""
    it = itemtext.summary(e["item"])
    props = {k: v for k, v in (e["item"].get("properties") or {}).items() if isinstance(v, (str, int, float))}
    if (it.get("requirements") or {}).get("level"):
        props["LevelReq"] = it["requirements"]["level"]
    if it.get("item_level"):
        props["Item Level"] = it["item_level"]
    return {**it, "slot": e["slot"], "properties": props}


class Api:
    """Methods callable from JavaScript as `window.pywebview.api.<name>(...)`."""

    def __init__(self) -> None:
        self._window = None  # set after the window exists; underscore keeps it out of the JS bridge

    # ------------------------------------------------------------ main screen

    def overview(self, level: int | None = None, build: str | int | None = None, sync: bool = True) -> dict[str, Any]:
        """Settings, builds, the character (after syncing new PoB saves) and the guide comparison."""
        def run(conn):
            out: dict[str, Any] = {"settings": character.settings(conn),
                                   "pob_patch": pobpatch.status(evaluator.find_pob_dir(conn))}
            try:
                out["character"] = character.character_view(conn, sync=sync)
            except LookupError as e:
                out["character"] = {"error": str(e)}
            # `current` of each guide: the stage the views use for this character (chosen, else by level).
            out["builds"] = builds.list_builds(conn, (out["character"] or {}).get("level"))
            if out["builds"] and "error" not in out["character"]:
                # No guide picked yet: the latest imported, as in Guide (list_builds is newest first).
                guide = build or out["builds"][0]["id"]
                try:
                    out["compare"] = character.compare(conn, guide, level or None, sync=False)
                except LookupError as e:
                    out["compare"] = {"error": str(e)}
            return out
        return _call(run)

    def stage(self, level: int | None = None, build: str | int | None = None,
              stage: str | int | None = None) -> dict[str, Any]:
        return _call(builds.stage_view, None if level is None else int(level), build or None, stage)

    def set_stage(self, build: str | int | None, stage: str | int | None) -> dict[str, Any]:
        """The stage the player is at, by number or name; "auto" follows the character's level again."""
        return _call(builds.set_current_stage, stage, build or None)

    def guide_html_preview(self, html: str) -> dict[str, Any]:
        try:
            found = guidehtml.guide_sections(html)
            return {"text": guidehtml.format_sections(found["sections"]), "variant": found["variant"]}
        except (ValueError, AssertionError) as exc:
            return {"error": str(exc) or "Không đọc được HTML."}

    def save_guide_note(self, build_id: int, levels: str, text: str) -> dict[str, Any]:
        return _call(builds.save_guide_note, build_id, levels, text)

    def stage_changes(self, from_level: int | None = None, to_level: int | None = None, build: str | int | None = None,
                      from_stage: str | int | None = None, to_stage: str | int | None = None) -> dict[str, Any]:
        return _call(builds.stage_changes, None if from_level is None else int(from_level),
                     None if to_level is None else int(to_level), build or None, from_stage, to_stage)

    def history(self) -> Any:
        return _call(character.history)

    def set_sharing(self, snapshot_id: int, slots: list[str], skills: list[str]) -> dict[str, Any]:
        return _call(character.set_sharing, snapshot_id, slots, skills)

    def shared_pob_code(self, snapshot_id: int) -> dict[str, Any]:
        def run(conn):
            row = character.get_snapshot_row(conn, snapshot_id)
            _, xml, sharing = character.effective_snapshot(conn, row)
            if not xml or not sharing["applied"]:
                raise ValueError("Không có ô dùng chung trong bản lưu này.")
            return {"code": base64.urlsafe_b64encode(zlib.compress(xml.encode())).decode("ascii")}
        return _call(run)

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
                    "pob_patch": pobpatch.status(evaluator.find_pob_dir(conn)),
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

    def apply_pob_patch(self) -> dict[str, Any]:
        """Apply this app's patch to PoB's Lua files (the player pressed Vá PoB in Settings)."""
        def run(conn):
            out = pobpatch.apply_patch(evaluator.find_pob_dir(conn))
            if out["changed"]:
                evaluator.POOL.close_all()  # idle calculation workers loaded the old files: start fresh ones
            return out
        return _call(run)

    def update_from_game(self) -> dict[str, Any]:
        """Làm mới: PoB imports the character from the game into its save, without its window (a few seconds)."""
        try:
            return _call(pobimport.update_save)
        except pobimport.ImportFailed as e:
            return {"error": str(e), "code": e.code}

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

    # ------------------------------------------------------------ stash (Kho đồ)

    def stash_overview(self, scope_id: int | None = None) -> dict[str, Any]:
        """The stash of the current league (or the chosen one), the other leagues, scanning and engine state."""
        def run(conn):
            try:
                scope = stash.resolve_scope(conn, _int(scope_id))
            except LookupError as e:
                return {"scope": None, "need_league": str(e), "scopes": stash.list_scopes(conn),
                        "scan": clipboard_win.status(), "engine": evaluator.engine_status(conn)}
            return {"scope": stash.scope_view(conn, scope), "scopes": stash.list_scopes(conn),
                    "events": stash.recent_events(conn, scope["id"], 8), "scan": clipboard_win.status(),
                    "engine": evaluator.engine_status(conn), "scan_platform": clipboard_win.platform_problem()}
        return _call(run)

    def stash_list(self, scope_id: int, filters: dict[str, Any] | None = None, cursor: int | None = None,
                   limit: int = 60) -> dict[str, Any]:
        return _call(stash.list_items, int(scope_id), filters or {}, _int(cursor), int(limit or 60), False, True)

    def stash_groups(self, scope_id: int, filters: dict[str, Any] | None = None) -> dict[str, Any]:
        return _call(stash.list_groups, int(scope_id), filters)

    def stash_matching_ids(self, scope_id: int, filters: dict[str, Any]) -> list[int]:
        return _call(stash.matching_item_ids, int(scope_id), filters)

    def stash_item(self, item_id: int, include_raw: bool = False) -> dict[str, Any]:
        """One item with what the character wears in the slots it fits (for the side-by-side view)."""
        def run(conn):
            item = stash.get_item(conn, int(item_id), bool(include_raw))
            worn, _ = stash.equipped_items(conn, socketed=True)
            item["equipped"] = [_worn_view(e) for e in worn if stash.fits_slot(item, e["slot"])]
            item["value"] = None if item["type"] in itemtext.NOT_WORN else appraise.safe(
                lambda: appraise.for_ui(appraise.appraise_stash(conn, int(item_id))))
            return item
        return _call(run)

    def stash_preview(self, text: str) -> dict[str, Any]:
        def run(conn):
            out = stash.preview_text(conn, text or "")
            out["value"] = None if out["item"]["type"] in itemtext.NOT_WORN else appraise.safe(
                lambda: appraise.for_ui(appraise.appraise(conn, text or "")))
            return out
        return _call(run)

    def stash_add(self, text: str, scope_id: int, tab: str | None = None) -> dict[str, Any]:
        return _call(lambda conn: stash.add_text(conn, text or "", scope_id=int(scope_id), source="paste", tab=tab))

    def stash_import_preview(self, scope_id: int, snapshot_id: int | None = None) -> dict[str, Any]:
        return _call(stash.import_preview, _int(snapshot_id), int(scope_id))

    def stash_import_confirm(self, scope_id: int, snapshot_id: int, xml_ids: list[str], tab: str | None = None) -> dict[str, Any]:
        return _call(stash.confirm_import, int(snapshot_id), list(xml_ids or []), tab, int(scope_id))

    def stash_set_tab(self, item_id: int, tab: str | None, version: int | None = None) -> dict[str, Any]:
        return _call(stash.set_tab, int(item_id), tab, _int(version))

    def stash_set_status(self, item_id: int, status: str, reason: str | None = None, version: int | None = None) -> dict[str, Any]:
        return _call(stash.set_status, int(item_id), status, reason, _int(version))

    def stash_delete(self, scope_id: int, item_ids: list[int]) -> dict[str, Any]:
        """Delete items from the stash; the returned event_ids undo it (stash_undo_many)."""
        return _call(stash.delete_items, int(scope_id), list(item_ids or []))

    def stash_delete_archived(self, scope_id: int) -> dict[str, Any]:
        """Delete every item an older version of the app archived (they are no longer shown in the stash)."""
        def run(conn):
            ids = stash.archived_ids(conn, int(scope_id))
            return stash.delete_items(conn, int(scope_id), ids) if ids else {"deleted": 0, "event_ids": []}
        return _call(run)

    def stash_undo_many(self, scope_id: int, event_ids: list[int]) -> dict[str, Any]:
        return _call(stash.undo_many, int(scope_id), list(event_ids or []))

    def stash_resolve(self, item_id: int, action: str, version: int | None = None) -> dict[str, Any]:
        return _call(stash.resolve_review, int(item_id), action, _int(version))

    def stash_undo(self, scope_id: int, event_id: int | None = None) -> dict[str, Any]:
        return _call(stash.undo, int(scope_id), _int(event_id))

    def stash_set_league(self, league: str) -> dict[str, Any]:
        return _call(stash.set_league, league)

    def stash_confirm(self, scope_id: int) -> dict[str, Any]:
        return _call(stash.confirm_scope, int(scope_id))

    # ------------------------------------------------------------ clipboard scanning

    def scan_start(self, scope_id: int, tab: str | None = None, sound: bool = True) -> dict[str, Any]:
        problem = clipboard_win.platform_problem()
        if problem:
            return {"error": problem}
        try:
            return clipboard_win.start(int(scope_id), tab, bool(sound))
        except (OSError, RuntimeError, LookupError) as e:
            return {"error": str(e)}

    def scan_stop(self) -> dict[str, Any]:
        return clipboard_win.stop("stopped")

    def scan_status(self) -> dict[str, Any]:
        return clipboard_win.status()

    # ------------------------------------------------------------ comparison, optimisation

    def engine_status(self) -> dict[str, Any]:
        return _call(evaluator.engine_status)

    def calc_setup(self, calc: dict[str, Any] | None = None) -> dict[str, Any]:
        """Main skill choices and configuration of the latest PoB save, as PoB's engine sees them."""
        def run(conn):
            ctx = compare.Context(conn, None, calc)
            if not ctx.engine.get("available"):
                return {"available": False, "reason": ctx.engine.get("reason"), "snapshot": ctx.snapshot_info()}
            key = (hashlib.sha256(ctx.xml.encode("utf-8")).hexdigest(), ctx.cfg.key(), str(ctx.engine.get("engine_version")))
            with _setup_lock:
                known = _SETUP_CACHE.get(key)
            if known is None:
                with evaluator.acquire(ctx.pob_dir()) as worker:
                    session = ctx.session(worker)
                    base = session.evaluate([[]])[0]
                    known = {"setup": evaluator.describe_setup(session.info, ctx.cfg), "metrics": base.get("metrics")}
                with _setup_lock:
                    _SETUP_CACHE[key] = known
                    while len(_SETUP_CACHE) > _SETUP_CACHE_SIZE:
                        _SETUP_CACHE.pop(next(iter(_SETUP_CACHE)))
            return {"available": True, "snapshot": ctx.snapshot_info(), **known,
                    "engine_version": ctx.engine.get("engine_version"), "verified": ctx.engine.get("verified")}
        return _call(run)

    def compare_item(self, item_id: int | None = None, text: str | None = None, slot: str | None = None,
                     calc: dict[str, Any] | None = None, weapon_set: int = 1) -> dict[str, Any]:
        return _call(lambda conn: compare.compare_item(conn, _int(item_id), text, slot or None, None, calc, int(weapon_set or 1)))

    def run_start(self, kind: str, request: dict[str, Any]) -> dict[str, Any]:
        try:
            return optimizer.start_run(kind, request or {})
        except (LookupError, ValueError, OSError) as e:
            return {"error": str(e)}

    def run_get(self, run_id: int, include_result: bool = True) -> dict[str, Any]:
        return _call(optimizer.get_run, int(run_id), bool(include_result))

    def run_cancel(self, run_id: int) -> dict[str, Any]:
        return _call(optimizer.cancel_run, int(run_id))

    def runs_recent(self) -> Any:
        return _call(optimizer.list_runs, None, 8)

    def snapshots(self) -> Any:
        """Every PoB save kept (any character, imported codes included), newest first: for build comparison."""
        def run(conn):
            rows = conn.execute("SELECT id, character, level, saved_at, source FROM character_snapshots "
                                "ORDER BY id DESC LIMIT 40").fetchall()
            return [dict(r) for r in rows]
        return _call(run)

    # ------------------------------------------------------------ campaign progress (Tiến độ)

    def campaign_overview(self, scope_id: int | None = None) -> dict[str, Any]:
        """The chosen progress (or the followed character's), every scope, catalog patches and log state."""
        def run(conn):
            out: dict[str, Any] = {"scopes": campaign.list_scopes(conn), "log": campaign_log.status(conn),
                                   "defaults": {"character": db.get_meta(conn, "character_name"),
                                                "league": campaign._default_league(conn)}}
            try:
                out["catalog"] = campaign.catalog_info(None)
            except campaign.CampaignError as e:
                out["catalog"] = {"error": str(e)}
            try:
                out["overview"] = campaign.overview(conn, _int(scope_id))
            except LookupError as e:
                out["overview"], out["need_scope"] = None, str(e)
            return out
        return _call(run)

    def campaign_set_scope(self, character_name: str, league: str, patch: str | None = None) -> dict[str, Any]:
        return _call(campaign.set_scope, character_name, league, patch or None)

    def campaign_set_patch(self, scope_id: int, patch: str) -> dict[str, Any]:
        return _call(campaign.set_patch, int(scope_id), patch)

    def campaign_set_act(self, scope_id: int, act: int | None) -> dict[str, Any]:
        return _call(campaign.set_current_act, int(scope_id), _int(act))

    def campaign_act(self, scope_id: int, act: int, filters: dict[str, Any] | None = None) -> dict[str, Any]:
        return _call(campaign.act_view, int(scope_id), int(act), filters or {})

    def campaign_objective(self, scope_id: int, objective_id: str) -> dict[str, Any]:
        return _call(campaign.objective_detail, int(scope_id), objective_id)

    def campaign_missed(self, scope_id: int, filters: dict[str, Any] | None = None, cursor: str | None = None,
                        limit: int = 50) -> dict[str, Any]:
        f = filters or {}
        return _call(lambda conn: campaign.missed_content(
            conn, int(scope_id), act=_int(f.get("act")), categories=f.get("categories") or None,
            include_checks=f.get("include_checks", True), cursor=cursor, limit=limit))

    def campaign_rewards(self, scope_id: int, reward_type: str | None = None, cursor: str | None = None,
                         limit: int = 50) -> dict[str, Any]:
        return _call(lambda conn: campaign.missing_rewards(conn, int(scope_id), reward_type=reward_type or None,
                                                           cursor=cursor, limit=limit))

    def campaign_import_pob_rewards(self, scope_id: int, snapshot_id: int, reward_ids: list[str]) -> dict[str, Any]:
        return _call(campaign.import_pob_rewards, int(scope_id), int(snapshot_id), reward_ids)

    def campaign_battles(self, scope_id: int, cursor: str | None = None, limit: int = 50) -> dict[str, Any]:
        return _call(lambda conn: campaign.battle_history(conn, int(scope_id), cursor=cursor, limit=limit))

    def campaign_troops(self, scope_id: int, cursor: str | None = None, limit: int = 50) -> dict[str, Any]:
        return _call(lambda conn: campaign.missing_troop_unlocks(conn, int(scope_id), cursor=cursor, limit=limit))

    def campaign_timeline(self, scope_id: int, filters: dict[str, Any] | None = None, cursor: str | None = None,
                          limit: int = 50) -> dict[str, Any]:
        f = filters or {}
        return _call(lambda conn: campaign.timeline(conn, int(scope_id), kinds=f.get("kinds") or None,
                                                    sources=f.get("sources") or None, act=_int(f.get("act")),
                                                    cursor=cursor, limit=limit))

    def campaign_record(self, scope_id: int, observations: list[dict[str, Any]]) -> dict[str, Any]:
        return _call(campaign.record, int(scope_id), list(observations or []), source="manual")

    def campaign_correct(self, scope_id: int, objective_id: str, status: str, reward_id: str | None = None,
                         note: str | None = None) -> dict[str, Any]:
        return _call(lambda conn: campaign.correct(conn, int(scope_id), objective_id, status,
                                                   reward_id=reward_id or None, note=note or None))

    def campaign_undo(self, scope_id: int, action_id: int | None = None) -> dict[str, Any]:
        return _call(campaign.undo, int(scope_id), _int(action_id))

    def campaign_actions(self, scope_id: int) -> Any:
        return _call(campaign.actions, int(scope_id), 20)

    # Client.txt: read only when the player asks (import) or while following is on.

    def campaign_log_discover(self) -> Any:
        return _call(lambda conn: campaign_log.discover())

    def campaign_log_choose(self) -> dict[str, Any] | None:
        import webview
        picked = self._window.create_file_dialog(webview.FileDialog.OPEN, file_types=("Client.txt (*.txt)", "All files (*.*)")) \
            if self._window else None
        if not picked:
            return None
        return _call(campaign_log.set_path, Path(picked[0]))

    def campaign_log_set_path(self, path: str) -> dict[str, Any]:
        if not (path or "").strip():
            return {"error": "path is empty"}
        return _call(campaign_log.set_path, Path(path.strip()))

    def campaign_log_import(self, path: str | None = None) -> dict[str, Any]:
        def run(conn):
            target = Path(path) if path else campaign_log.configured_path(conn)
            if target is None:
                return {"error": "choose Client.txt first"}
            return campaign_log.import_file(conn, Path(target))
        return _call(run)

    def campaign_log_sessions(self, filters: dict[str, Any] | None = None, cursor: str | None = None,
                              limit: int = 50) -> dict[str, Any]:
        f = filters or {}
        return _call(lambda conn: campaign_log.list_sessions(conn, status=f.get("status") or None,
                                                             scope_id=_int(f.get("scope_id")), cursor=cursor,
                                                             limit=int(limit or 50)))

    def campaign_log_assign(self, scope_id: int, session_ids: list[int]) -> dict[str, Any]:
        return _call(campaign.assign_sessions, int(scope_id), list(session_ids or []))

    def campaign_log_unassign(self, scope_id: int, session_ids: list[int]) -> dict[str, Any]:
        return _call(campaign.unassign_sessions, int(scope_id), list(session_ids or []))

    def campaign_log_ignore(self, session_ids: list[int]) -> dict[str, Any]:
        return _call(campaign_log.ignore_sessions, [int(s) for s in session_ids or []])

    def campaign_follow(self, start: bool) -> dict[str, Any]:
        def run(conn):
            if not start:
                campaign_log.FOLLOWER.stop()
                return campaign_log.FOLLOWER.status()
            target = campaign_log.configured_path(conn)
            if target is None:
                return {"error": "choose Client.txt first"}
            campaign_log.FOLLOWER.start(Path(target))
            return campaign_log.FOLLOWER.status()

        out = _call(run)
        if isinstance(out, dict) and out.get("error") is None:
            out.pop("error", None)  # the follower's status always has the key; the page reads it as a failure
        return out

    # ------------------------------------------------------------ battle optimizer (Trận đánh)

    def battle_overview(self, scope_id: int | None = None) -> dict[str, Any]:
        """Characters, the chosen one's battles by act, the troop catalog for search and the army."""
        def run(conn):
            out: dict[str, Any] = {"scopes": campaign.list_scopes(conn),
                                   "defaults": {"character": db.get_meta(conn, "character_name"),
                                                "league": campaign._default_league(conn)}}
            try:
                scope = campaign.get_scope(conn, _int(scope_id))
            except LookupError as e:
                return {**out, "need_scope": str(e)}
            out["battles"] = battlefield.battle_list(conn, scope["id"])
            out["troops"] = battlefield.troops(scope["patch"])
            out["army"] = army.get_army(conn, scope["id"])
            return out
        return _call(run)

    def battle_army(self, scope_id: int, roster_id: int | None = None) -> dict[str, Any]:
        return _call(army.get_army, int(scope_id), _int(roster_id))

    def battle_save_army(self, scope_id: int, data: dict[str, Any]) -> dict[str, Any]:
        return _call(army.save_army, int(scope_id), dict(data or {}))

    def battle_tooltip(self, scope_id: int, tooltip: dict[str, Any]) -> dict[str, Any]:
        def run(conn):
            scope = campaign.get_scope(conn, int(scope_id))
            return army.match_tooltip(army.get_army(conn, scope["id"]), dict(tooltip or {}),
                                      battlefield.troop_index(scope["patch"]))
        return _call(run)

    def battle_view(self, scope_id: int, objective_id: str | None = None, prep_id: int | None = None,
                    custom_name: str | None = None) -> dict[str, Any]:
        return _call(battlefield.get_battlefield, int(scope_id), objective_id or None, _int(prep_id),
                     custom_name or None)

    def battle_save_prep(self, scope_id: int, data: dict[str, Any]) -> dict[str, Any]:
        return _call(battlefield.save_prep, int(scope_id), dict(data or {}))

    def battle_recommend(self, prep_id: int, roster_id: int | None = None, token: str | None = None) -> dict[str, Any]:
        """Runs on pywebview's call thread, so the page stays responsive; battle_cancel(token) stops it."""
        from . import formation
        token = str(token or "")
        cancel = battlefield.start_job(token) if token else None
        limits = formation.Limits(max_states=battlefield.MAX_STATES, seconds=battlefield.MAX_SECONDS, cancel=cancel)
        try:
            return _call(battlefield.recommend, int(prep_id), _int(roster_id), limits, True)
        finally:
            if token:
                battlefield.end_job(token)

    def battle_cancel(self, token: str) -> dict[str, Any]:
        return {"cancelled": battlefield.cancel_job(str(token or ""))}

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


# Screens kept in their own files, inlined after the shared app.js / style.css (they use its helpers).
FEATURE_UI = ("campaign", "battlefield")


def _guarded(method: Callable[..., Any]) -> Callable[..., Any]:
    """Bad arguments from the page (None, text for a number) or a locked database come back as data."""
    @functools.wraps(method)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            return method(*args, **kwargs)
        except (TypeError, ValueError, LookupError, OSError, RuntimeError, sqlite3.Error) as e:
            return {"error": str(e), "kind": type(e).__name__}
    return wrapper


for _name in [n for n in vars(Api) if n.startswith(("campaign_", "battle_"))]:
    setattr(Api, _name, _guarded(vars(Api)[_name]))


def page_html() -> str:
    ui = resources.files("poe2c") / "ui"
    html = (ui / "index.html").read_text(encoding="utf-8")
    css = "\n".join((ui / n).read_text(encoding="utf-8") for n in ["style.css", *(f"{f}.css" for f in FEATURE_UI)])
    js = "\n".join((ui / n).read_text(encoding="utf-8") for n in ["app.js", *(f"{f}.js" for f in FEATURE_UI)])
    return html.replace("/*__CSS__*/", _inline_safe(css)).replace("/*__JS__*/", _inline_safe(js))


def _inline_safe(text: str) -> str:
    # Keep inline <script>/<style> blocks from being closed early by their own contents.
    return text.replace("</script", "<\\/script").replace("</style", "<\\/style")


def _icon() -> str | None:
    # Given as a file so the window gets every size (16 px title bar, 24-48 px taskbar). Without it
    # pywebview takes the exe's single 32 px icon and the taskbar shows a scaled copy.
    icon = resources.files("poe2c") / "ui" / "app.ico"
    return str(icon) if icon.is_file() else None


def _open_window(title: str = APP_TITLE, **kwargs: Any):
    import webview

    # Software rendering by default: the UI is text and tables, and the GPU stays with the game.
    # POE2C_GPU=1 turns hardware acceleration back on.
    if os.environ.get("POE2C_GPU") != "1":
        os.environ.setdefault("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS",
                              "--disable-gpu --disable-features=ElasticOverscroll")
    api = Api()
    window = webview.create_window(
        title, html=page_html(), js_api=api, width=1180, height=800, min_size=(860, 560),
        background_color="#101113", text_select=True, **kwargs,
    )
    api._window = window
    return webview, window


def _startup_cleanup() -> None:
    """Scan sessions and runs left open by an app that was closed abruptly are marked as such, and
    temporary files such an app left behind are removed (in the background: a browser profile can
    take a moment to delete)."""
    try:
        with closing(db.connect()) as conn:
            stash.close_stale_sessions(conn)
            optimizer.mark_interrupted(conn)
    except Exception:  # never block the window on housekeeping
        pass
    threading.Thread(target=cleanup.remove_stale_temp, daemon=True, name="temp-sweep").start()


def _browser_profile() -> str:
    """WebView2's profile folder. private_mode deletes it on a normal close; named after this
    process so that `cleanup` can remove it after a crash or a forced shutdown."""
    return tempfile.mkdtemp(prefix=cleanup.temp_prefix("webview"))


def _shutdown() -> None:
    clipboard_win.stop("app_closed")
    campaign_log.FOLLOWER.stop()
    evaluator.POOL.shutdown()


SINGLE_INSTANCE_MUTEX = "Local\\poe2c-companion-window"
ERROR_ALREADY_EXISTS = 183
_instance_handle: int | None = None  # held until the process ends; Windows releases it then


def _find_app_window() -> int | None:
    """A visible top-level window titled exactly like ours, owned by another process."""
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    own = os.getpid()
    found: list[int] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def visit(hwnd, _):
        n = user32.GetWindowTextLengthW(hwnd)
        if n == len(APP_TITLE):
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(hwnd, buf, n + 1)
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if buf.value == APP_TITLE and pid.value != own and user32.IsWindowVisible(hwnd):
                found.append(hwnd)
                return False
        return True

    user32.EnumWindows(visit, 0)
    return found[0] if found else None


def _focus_window(hwnd: int) -> None:
    import ctypes
    user32 = ctypes.windll.user32
    user32.ShowWindow(hwnd, 9 if user32.IsIconic(hwnd) else 5)  # SW_RESTORE when minimized, else SW_SHOW
    user32.SetForegroundWindow(hwnd)


def claim_single_instance(name: str = SINGLE_INSTANCE_MUTEX, find: Callable[[], int | None] = _find_app_window,
                          focus: Callable[[int], None] = _focus_window, wait: float = 5.0) -> bool:
    """True when this process may open the window. When one is already open, bring it to the front
    and return False. A first instance still starting (or closing) gets `wait` seconds to show its
    window; after that this one opens anyway rather than leave the player with nothing."""
    global _instance_handle
    if sys.platform != "win32":
        return True
    import ctypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateMutexW.restype = ctypes.c_void_p
    k32.CloseHandle.argtypes = [ctypes.c_void_p]
    deadline = time.monotonic() + wait
    while True:
        handle = k32.CreateMutexW(None, False, name)
        if handle and ctypes.get_last_error() != ERROR_ALREADY_EXISTS:
            _instance_handle = handle
            return True
        if handle:
            k32.CloseHandle(handle)  # someone else holds it; keep only theirs
        hwnd = find()
        if hwnd:
            focus(hwnd)
            return False
        if time.monotonic() >= deadline:
            return True
        time.sleep(0.2)


def main(debug: bool = False) -> None:
    if not claim_single_instance():
        return  # the open window was brought to the front
    _startup_cleanup()
    webview, _ = _open_window()
    # private_mode: WebView2's profile folder is deleted on exit; UI preferences live in the database.
    try:
        webview.start(debug=debug, private_mode=True, storage_path=_browser_profile(), icon=_icon())
    finally:
        _shutdown()


def _engine_check() -> dict[str, Any]:
    """Start PoB's engine the way this build does (in the packaged app: poe2c.exe --pob-worker) and,
    when a character save exists, calculate it. No PoB folder is not a failure: the stash works without."""
    conn = db.connect()
    try:
        eng = evaluator.engine_status(conn)
        out: dict[str, Any] = {"available": bool(eng.get("available")), "reason": eng.get("reason"), "ok": True}
        if not eng.get("available"):
            return out
        evaluator.POOL.close_all()  # time a fresh start, not the worker the Tối ưu screen left idle
        started = time.monotonic()
        try:
            with evaluator.acquire(Path(eng["pob_dir"])) as worker:
                out["lua"] = worker.ready.get("lua")
            out["start_s"] = round(time.monotonic() - started, 2)
        except evaluator.EngineError as e:
            return {**out, "ok": False, "error": str(e)}
        try:
            character.get_snapshot_row(conn, None)
        except LookupError:
            out["calculated"] = "no character save to calculate"
            return out
        setup = Api().calc_setup()
        out["calculated"] = bool(setup.get("available")) and setup.get("metrics") is not None
        out["ok"] = out["calculated"]
        if "error" in setup:
            out["error"] = setup["error"]
        return out
    finally:
        evaluator.POOL.close_all()
        conn.close()


SELF_TEST_TITLE = f"{APP_TITLE} (self-test)"


def self_test(report: Path, timeout: float = 30.0) -> int:
    """Open the window minimized, wait for the first screen, record the result, close. Exit code 0 = ok."""
    result: dict[str, Any] = {"ok": False}
    # Its own title: a real launch during a build must open its own window, not find and restore
    # this one (which then clicks through every screen and closes under the player).
    webview, window = _open_window(SELF_TEST_TITLE, minimized=True)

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
            # Every other screen opens without a script error and leaves its loading text.
            views: dict[str, Any] = {}
            for name in ("character", "stash", "optimize", "campaign", "battlefield", "tree", "guide", "settings"):
                window.evaluate_js(f"document.querySelector('.nav nav button[data-view=\"{name}\"]').click()")
                shown = ""
                end = time.monotonic() + 15
                while time.monotonic() < end:
                    shown = window.evaluate_js("document.getElementById('view').innerText") or ""
                    if shown and "Đang tải" not in shown and "Đang mở Path of Building" not in shown:
                        break
                    time.sleep(0.1)
                views[name] = {"ok": bool(shown) and "Đang tải" not in shown and "Đang mở Path of Building" not in shown,
                               "text": shown[:120]}
            result["views"] = views
            result["engine"] = _engine_check()
            result["toast"] = window.evaluate_js("""(() => {
                const notice = document.getElementById('toast');
                toast('Saved');
                const plain = notice.textContent === 'Saved';
                toast('Failed', true);
                const error = notice.textContent === 'Failed' && notice.classList.contains('error');
                let undone = false;
                toast('Deleted', false, { label: 'Undo', run: () => { undone = true; } });
                notice.querySelector('button').click();
                return { plain, error, undo: undone && notice.hidden };
            })()""")
            result["ok"] = (result["ok"] and all(v["ok"] for v in views.values())
                            and result["engine"]["ok"] and all(result["toast"].values()))
            errors = window.evaluate_js("window.__errors") or []
            result["js_errors"] = errors
            result["ok"] = result["ok"] and not errors
        except Exception as e:  # report instead of hanging the build
            result["error"] = repr(e)
        finally:
            window.destroy()

    webview.start(check, private_mode=True, storage_path=_browser_profile())
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    main()
