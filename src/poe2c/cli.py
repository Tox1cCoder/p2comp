"""Command line: `poe2c <command>`. Every command runs and exits; nothing stays in the background."""

from __future__ import annotations

import argparse
import json
import sys
from contextlib import closing
from pathlib import Path
from typing import Any

from . import builds, character, db, gamedata


def _print(obj: Any) -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(obj, indent=2, ensure_ascii=False))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="poe2c", description="Personal Path of Exile 2 companion")
    sub = ap.add_subparsers(dest="cmd", required=True)

    gd = sub.add_parser("gamedata", help="game data from Path of Building (PoE2)")
    gd_sub = gd.add_subparsers(dest="action", required=True)
    up = gd_sub.add_parser("update", help="download (or read locally) and rebuild the lookup tables")
    up.add_argument("--from", dest="local", type=Path, help="PoB2 install folder or repository checkout")
    up.add_argument("--ref", help="git tag/branch of PathOfBuilding-PoE2 (default: latest release)")
    gd_sub.add_parser("status")

    imp = sub.add_parser("import", help="import a .build zip / file / folder")
    imp.add_argument("path", type=Path, nargs="+", help="several .build files given together are one guide")

    sub.add_parser("builds", help="list imported builds")

    st = sub.add_parser("stage", help="guide recommendations at a level or stage")
    st.add_argument("level", type=int, nargs="?", help="default: the stage you chose (see use-stage)")
    st.add_argument("--stage", help="stage number (1 = first) or name, e.g. Midgame")
    st.add_argument("--build")

    us = sub.add_parser("use-stage", help="choose the guide stage you are at (phases such as Midgame)")
    us.add_argument("stage", help="stage number or name; auto: follow the character's level again")
    us.add_argument("--build")

    df = sub.add_parser("diff", help="changes between the stages at two levels, or two stages by name")
    df.add_argument("from_level", type=int, nargs="?")
    df.add_argument("to_level", type=int, nargs="?")
    df.add_argument("--from-stage", help="stage number (1 = first) or name, e.g. Early")
    df.add_argument("--to-stage", help="stage number or name, e.g. Midgame")
    df.add_argument("--build")

    ch = sub.add_parser("character", help="character snapshots from Path of Building (PoE2)")
    ch_sub = ch.add_subparsers(dest="action", required=True)
    use = ch_sub.add_parser("use", help="set the character to follow (and optionally the PoB builds folder)")
    use.add_argument("name", nargs="?")
    use.add_argument("--dir", type=Path, help="PoB2 builds folder (default: Documents\\Path of Building (PoE2)\\Builds)")
    show = ch_sub.add_parser("show", help="latest snapshot (syncs from the PoB folder first)")
    show.add_argument("--no-sync", action="store_true")
    ch_sub.add_parser("update", help="let PoB import the character from the game into its save (close PoB first)")
    ch_sub.add_parser("refresh", help="import new PoB saves of the character")
    chi = ch_sub.add_parser("import", help="import a PoB .xml file, PoB code, or pobb.in / poe.ninja PoB link")
    chi.add_argument("source")
    chi.add_argument("--as", dest="as_name", help="character name to record")
    ch_sub.add_parser("history", help="saved snapshots, newest first")

    cmp_ = sub.add_parser("compare", help="character vs guide stage")
    cmp_.add_argument("--build")
    cmp_.add_argument("--level", type=int, help="default: the character's level")
    cmp_.add_argument("--stage", help="stage number (1 = first) or name; default: the stage you chose")

    cl = sub.add_parser("clean", help="remove caches/temp files and compact the database")
    cl.add_argument("--dry-run", action="store_true", help="only list what would be removed")
    cl.add_argument("--keep-snapshots", type=int, metavar="N",
                    help="also delete character snapshots older than the newest N per character")

    pp = sub.add_parser("pob-patch", help="whether PoB carries this app's patch; apply or remove it")
    pp_how = pp.add_mutually_exclusive_group()
    pp_how.add_argument("--apply", action="store_true", help="apply the patch to PoB's Lua files (close PoB first)")
    pp_how.add_argument("--revert", action="store_true", help="take the patch out again")
    pp.add_argument("--pob-dir", type=Path, help="PoB program folder (default: the one the app uses)")

    sub.add_parser("mcp", help="run the MCP server on stdio (started by Claude Code)")
    app = sub.add_parser("app", help="open the desktop window")
    app.add_argument("--debug", action="store_true", help="enable WebView2 developer tools")

    args = ap.parse_args(argv)

    if args.cmd == "mcp":
        from . import mcp_server
        mcp_server.run()
        return 0
    if args.cmd == "app":
        from . import desktop
        desktop.main(debug=args.debug)
        return 0
    if args.cmd == "clean":
        from . import cleanup
        _print(cleanup.clean(args.dry_run, args.keep_snapshots))
        return 0

    with closing(db.connect()) as conn:
        try:
            if args.cmd == "gamedata":
                if args.action == "update":
                    _print(gamedata.update(conn, args.local, args.ref))
                else:
                    _print({"database": str(db.db_path()), **gamedata.status(conn)})
            elif args.cmd == "import":
                results = builds.import_paths(conn, args.path)
                if len(results) == 1 and "error" in results[0]:
                    raise ValueError(results[0]["error"])
                _print(results[0] if len(results) == 1 else results)
                if any("error" in r for r in results):
                    return 1
            elif args.cmd == "builds":
                _print(builds.list_builds(conn))
            elif args.cmd == "stage":
                _print(builds.stage_view(conn, args.level, args.build, args.stage))
            elif args.cmd == "use-stage":
                _print(builds.set_current_stage(conn, args.stage, args.build))
            elif args.cmd == "diff":
                _print(builds.stage_changes(conn, args.from_level, args.to_level, args.build,
                                            args.from_stage, args.to_stage))
            elif args.cmd == "character":
                if args.action == "use":
                    _print(character.configure(conn, args.name, args.dir) if (args.name or args.dir)
                           else character.settings(conn))
                elif args.action == "show":
                    _print(character.character_view(conn, sync=not args.no_sync))
                elif args.action == "update":
                    from . import pobimport
                    try:
                        _print({**pobimport.update_save(conn), "sync": character.refresh(conn)})
                    except pobimport.ImportFailed as e:
                        _print({"error": str(e), "code": e.code})
                        return 1
                elif args.action == "refresh":
                    _print(character.refresh(conn))
                elif args.action == "import":
                    _print(character.import_source(conn, args.source, args.as_name))
                elif args.action == "history":
                    _print(character.history(conn))
            elif args.cmd == "compare":
                _print(character.compare(conn, args.build, args.level, stage=args.stage))
            elif args.cmd == "pob-patch":
                from . import evaluator, pobpatch
                pob_dir = args.pob_dir or evaluator.find_pob_dir(conn)
                if args.apply or args.revert:
                    _print(pobpatch.apply_patch(pob_dir, reverse=args.revert))
                else:
                    _print(pobpatch.status(pob_dir))
        except (LookupError, ValueError, FileNotFoundError, OSError) as e:
            print(f"error: {e}", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
