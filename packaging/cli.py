"""poe2c.exe (console): the command line, including `poe2c mcp` for Claude Code.

`poe2c.exe --pob-worker <PoB folder> [<private folder>]` is the Path of Building calculation worker that the app and the
MCP server start in the background (see poe2c/evaluator.py); it is not meant to be run by hand.
"""

import sys

if __name__ == "__main__":
    if sys.argv[1:2] == ["--pob-worker"]:
        from poe2c import pobworker  # standard library only: starts fast
        sys.exit(pobworker.main(sys.argv[2:]))
    from poe2c import cli
    sys.exit(cli.main())
