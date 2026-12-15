# poe2c: personal Path of Exile 2 companion

[Hai prompt để chạy trên máy mới](docs/campaign-battlefield-prompt.md) · [Campaign Tracker](docs/campaign-agent-prompt.md) · [Battlefield Optimizer](docs/battlefield-agent-prompt.md)

[Thiết kế chiến dịch và xếp quân](docs/campaign-battlefield-design.md) · [Kế hoạch triển khai](docs/campaign-battlefield-plan.md) · [Dữ liệu mẫu Battlefield](docs/battlefield-observations.json) (đề xuất)

[Thiết kế Kho đồ và Tối ưu trang bị](docs/stash-design.md) · [Kế hoạch triển khai](docs/stash-plan.md) · [Tiến độ và kết quả kiểm thử](docs/stash-progress.md)

Local tool that imports build guides (Mobalytics "Download build" zips) and answers
"what should I have at level N" through a desktop window, a CLI and an MCP server for Claude Code.
It also keeps a list of the gear you own (copied from the game with Ctrl+C) and uses Path of
Building's own calculation to compare items, find upgrades and optimise whole gear sets.
Nothing runs in the background: every command starts, does its job and exits; the window's helpers
(clipboard scanning, PoB calculations) stop with it.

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

One window with seven screens: the comparison with the guide, the character (equipment laid out like
the game's inventory, with in-game style item tooltips), Kho đồ (your stash list), Tối ưu đồ (gear
optimisation and build comparison), the passive tree map, the guide's stages, and settings
(character, PoB folder and program, build imports, game data, cleanup). It checks for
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

## Stash and gear optimisation

**Kho đồ** keeps the equipment you own, per league. Three ways to add items:

- **Bắt đầu quét**, then in PoE2 hover an item and press Ctrl+C. Only text copied while the game
  window is in front is read, and only item text is stored; anything else copied is ignored and never
  logged. A sound confirms each item (optional). Scanning stops when you press stop, after 5 minutes
  without a new item, or when the window closes. Nothing is sent to the game: no key presses, no
  reading of its memory.
- **Dán item**: paste an item's text, preview it, save it.
- **Nhập từ PoB**: items kept in your PoB save but not worn; pick the ones you still own.

Copies of the same item are put aside for review instead of being merged. Items can be moved to a tab,
archived (sold, discarded…) and restored, and the last changes undone.

**Comparisons use Path of Building's own calculation** when a PoB (PoE2) install is found (the folder
with `Launch.lua` and `lua51.dll`; set it in Settings). PoB's Lua code runs headless in a separate
process: PoB's window does not open, its settings and login are never read, and its folder and your
saves are only read, never written. With the item swapped in, PoB recalculates the build with the main
skill and resistance penalty you choose. Without PoB, the stash still works and items are compared line
by line (shown as text comparison, never as calculated numbers).

- **So sánh** on an item: before / after for the main skill's DPS, Life, ES, EHP, armour, evasion,
  resistances, attributes, Spirit, and whether the character can wear it.
- **Tìm nâng cấp từng món**: every stash item alone in every slot it fits, ranked; items for a higher
  level are listed for later.
- **Tối ưu cả bộ**: several items at once, with a goal (DPS, balanced or survival), Life and resistance
  thresholds, locked slots and excluded items. Both rings, attribute requirements met by the whole set,
  one-of-a-kind uniques and bow/quiver pairs are handled. Small searches try every combination ("Tốt nhất
  với đồ trong kho"); larger ones are bounded by a budget and say so ("Tốt nhất trong các bộ đã thử").
  Runs go on in the background, can be cancelled, are reused while nothing changed, and are marked as
  outdated when the stash, the PoB save or PoB changes.
- **So build bằng đồ đang có**: other PoB saves (or imported PoB codes) calculated with the gear you own,
  with missing gems, passives and items.

The PoB worker takes about 540 MB while calculating and closes after 2 minutes unused. To check the
engine against the PoB app after a PoB update (results are copied to a temporary folder; the save is
only read):

```
.venv\Scripts\python tools\pob_probe.py "POB\Builds\<save>.xml" --record
```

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

Both start the server only while a session uses it. Tools:

- Guides and character: `list_builds`, `get_build_stage`, `compare_build_stages`, `import_build`,
  `get_character`, `compare_to_build`, `get_passive_path`, `get_character_history`, `import_character`,
  `get_status` (also stash, PoB engine and optimisation state).
- Stash: `list_stash` (filters, pages), `get_stash_item`, `evaluate_loot` (an item pasted in the chat,
  not stored), `compare_item`.
- Calculations (background runs, shared with the window): `find_upgrades`, `optimize_gear`,
  `compare_builds`, `get_run`, `cancel_run`.

Ask for example "check my stash for upgrades", "which bow should I equip?", "best gear keeping 75%
resistances", "optimise Ice Shot for damage", "compare these two builds with my gear" or "which items
should I keep for later levels?". The assistant cannot start clipboard scanning.

## Data

One SQLite file at `%LOCALAPPDATA%\poe2-companion\poe2c.db` (override with `POE2C_HOME`).
Delete it to reset. Build stages are stored compressed; game data is a compact lookup only.
Before the database gets new tables for the first time, a copy is saved in `backups\` next to it.
The stash, scan sessions, optimisation runs and cached PoB calculations live in the same file.

## Clean up

```
.venv\Scripts\poe2c clean --dry-run        # list what would go
.venv\Scripts\poe2c clean                  # remove it and compact the database
.venv\Scripts\poe2c clean --keep-snapshots 20   # also drop older character snapshots
```

Removes Python caches and build leftovers in the project (never `.venv\`, `POB\` or the built
app in `dist\`), pytest's temp folders, the packaging cache and PoB worker folders left in the temp
folder by a killed process (older than an hour), and compacts the SQLite file.
Snapshots are only deleted with `--keep-snapshots`.

## Tests

```
uv run pytest
```

Tests that need the sample guide download are skipped when it is missing (see `samples/README.md`).
Tests of PoB's calculation run on a temporary copy of `POB\` (a local PoB PoE2 install, not committed)
and are skipped without it; the others use a stand-in calculation (`tests/fakepob.py`).
