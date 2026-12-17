"""`python -m poe2c ...`, the same as the poe2c command.

The MCP server is started this way (see .mcp.json) so that it does not keep .venv\\Scripts\\poe2c.exe
open: `uv sync` rewrites that launcher, which Windows refuses while it runs.
"""

import sys

from poe2c.cli import main

sys.exit(main())
