# poe2c: personal Path of Exile 2 companion

Local tool that imports build guides (Mobalytics "Download build" zips) and answers
"what should I have at level N" through a desktop window, a CLI and an MCP server for Claude Code.
Nothing runs in the background: every command starts, does its job and exits.

## Setup

```
uv sync
.venv\Scripts\poe2c gamedata update      # gem / passive names from Path of Building (PoE2)
```

`gamedata update` uses the latest PoB2 release and falls back to the `dev` branch when the
release data is unusable. `--from <PoB2 folder>` reads a local install instead, `--ref <tag>` pins a version.

## Use

```
.venv\Scripts\poe2c import "samples\[1.0] Ice Shot Deadeye Leveling Guide by Fubgun.zip"
.venv\Scripts\poe2c builds
.venv\Scripts\poe2c stage 35            # skills, supports, passives, gear at level 35
.venv\Scripts\poe2c diff 41 42          # what changes between two stages
```

Re-importing a newer download of the same guide updates it and lists what changed.
Import the zip as it is. If it was extracted, give all of its `.build` files in one command (or pick
them together in the window): they are imported as one guide's stages.

## Desktop app

```
.venv\Scripts\poe2c-app          # or: .venv\Scripts\poe2c app [--debug]
```

One window with five screens: the comparison with the guide, the character (equipment laid out like
the game's inventory, with in-game style item tooltips), the passive tree map, the guide's stages,
and settings (character, PoB folder and program, build imports, game data, cleanup). It checks for
new PoB saves when the window gets focus; closing the window ends the process.

The passive tree map draws the whole tree from PoB's data: your allocated nodes, the guide stage's
nodes still to take, and the order to take them in (nearest notable first, every step reachable from
what you have). Pick any guide stage to plan ahead.

"Mở PoB" opens Path of Building (or brings it to the front); PoB reopens the build it had open. Press
Import and Save there, come back, and the window picks the save up. The app does not log in to the
game or use PoB's login itself.

- No web server and no open port: the page is built from `src/poe2c/ui/` and handed to WebView2
  (part of Windows 11), and talks to Python through pywebview's bridge.
- The WebView2 profile is temporary and deleted on exit; UI preferences live in the database.
- GPU acceleration is off to save memory (about 175 MB in total). Set `POE2C_GPU=1` to turn it on.
- `poe2c-app.exe` is created by `uv sync`. If `uv sync` fails because `poe2c.exe` is in use,
  close Claude Code (it runs the MCP server) and run it again.

## Portable build

```
.\build.ps1          # builds dist\ (about 56 MB, no Python needed to run it)
.\build.ps1 -Test    # also checks the command line and opens the window once (self-test)
```

`dist\` holds `PoE2Companion.exe` (the window, no console), `poe2c.exe` (command line and
`poe2c mcp`) and `_internal\` (Python runtime and libraries). Copy the folder anywhere; both
exes use the same data in `%LOCALAPPDATA%\poe2-companion`. The window's exe is built without the
MCP libraries, so it starts and runs lighter than the command line.

PyInstaller's work files go to `%LOCALAPPDATA%\poe2c-BuildCache`. The build stops if a dist exe is
running (close the window, or Claude Code when it uses `dist\poe2c.exe mcp`).
`tools\make_icon.py` redraws `src\poe2c\ui\app.ico`.

## Character (from Path of Building PoE2)

```
.venv\Scripts\poe2c character use xarcstark   # which character to follow
.venv\Scripts\poe2c character show            # latest snapshot
.venv\Scripts\poe2c compare                   # character vs the guide stage for its level
.venv\Scripts\poe2c character history
```

To update: in PoB2, Import/Export Build → import the character → Save. There is no watcher:
`show`, `compare` and the MCP tools check the PoB builds folder for new saves each time they run
and import saves whose import hash matches the followed character. Other builds in the folder are ignored.

The folder defaults to `Documents\Path of Building (PoE2)\Builds`; change it with
`character use --dir <folder>`. A PoB code or a pobb.in / poe.ninja PoB link also works:
`poe2c character import <code-or-link>`.

Stats (Life, resistances, DPS…) are what PoB calculated when the file was saved.

## Claude Code and Codex

`.mcp.json` registers the MCP server for sessions started in this folder or any folder inside it.
It holds no machine path: `uv run --no-sync` finds the project from the folder Claude Code starts in
and runs `.venv`'s `poe2c`, so a clone at any path works after `uv sync`. Claude Code asks once to
approve the server after `.mcp.json` changes. To use it everywhere:

```
claude mcp add --scope user poe2 -- <repo>\.venv\Scripts\poe2c.exe mcp
```

Codex (written to `~/.codex/config.toml`, available in every folder):

```
codex mcp add poe2 -- <repo>\.venv\Scripts\poe2c.exe mcp
```

Both start the server only while a session uses it. Tools: `list_builds`, `get_build_stage`,
`compare_build_stages`, `import_build`, `get_character`, `compare_to_build`, `get_passive_path`,
`get_character_history`, `import_character`, `get_status`.

## Data

One SQLite file at `%LOCALAPPDATA%\poe2-companion\poe2c.db` (override with `POE2C_HOME`).
Delete it to reset. Build stages are stored compressed; game data is a compact lookup only.

## Clean up

```
.venv\Scripts\poe2c clean --dry-run        # list what would go
.venv\Scripts\poe2c clean                  # remove it and compact the database
.venv\Scripts\poe2c clean --keep-snapshots 20   # also drop older character snapshots
```

Removes Python caches and build leftovers in the project (never `.venv\`, `POB\` or the built
app in `dist\`), pytest's temp folders and the packaging cache, and compacts the SQLite file.
Snapshots are only deleted with `--keep-snapshots`.

## Tests

```
uv run pytest
```

Tests that need the sample guide download are skipped when it is missing (see `samples/README.md`).
