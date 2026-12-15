"""PoE2Companion.exe (no console): the window. `--self-test <report.json>` is used by build.ps1.

Built separately from poe2c.exe so the window never loads the MCP libraries.
"""

import sys
from pathlib import Path

from poe2c import desktop


def main() -> int:
    args = sys.argv[1:]
    if args[:1] == ["--pob-worker"]:  # normally poe2c.exe runs the worker; this is the fallback
        from poe2c import pobworker
        return pobworker.main(args[1:])
    if args[:1] == ["--self-test"] and len(args) == 2:
        return desktop.self_test(Path(args[1]))
    desktop.main(debug="--debug" in args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
