"""poe2c.exe (console): the command line, including `poe2c mcp` for Claude Code."""

import sys

from poe2c import cli

if __name__ == "__main__":
    sys.exit(cli.main())
