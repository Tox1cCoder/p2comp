# PoE2 Companion

A local companion app for **Path of Exile 2** that runs on Windows. It follows a leveling guide stage by stage,
compares your character with it, keeps a list of the gear you own, optimises gear with Path of
Building's own calculation, and tracks campaign progress: quests, bosses, permanent rewards and
Conquerors of Wraeclast battles.

It ships as a desktop window, a command line (`poe2c`) and an MCP server for Claude Code and Codex.
Everything runs on your PC, and nothing runs in the background: commands start, do their job and exit,
and the window's helpers stop when you close it.

> Personal project, not affiliated with or endorsed by Grinding Gear Games. Path of Exile is a
> trademark of Grinding Gear Games.

## Contents

- [Features](#features)
- [Requirements](#requirements)
- [Installation](#installation)
- [Desktop app](#desktop-app)
- [Command line](#command-line)
- [Claude Code and Codex (MCP)](#claude-code-and-codex-mcp)
- [Data and privacy](#data-and-privacy)
- [Architecture](#architecture)
- [Development](#development)
- [Documentation](#documentation)

## Features

| Area | What it does |
|---|---|
| **Build guides** | Imports Mobalytics "Download build" files (`.zip` or several `.build` files picked together, imported as one guide) and shows skills, supports, passives and gear for any level. Re-importing a newer download lists what changed. |
| **Character** | Reads your Path of Building (PoE2) saves and compares the character with the guide stage for its level: missing gems, support tiers, passives and gear. |
| **Passive tree** | Draws the full tree from PoB data, with your allocated nodes, the nodes the guide still wants, and the order to take them in. |
| **Stash (Kho đồ)** | Keeps a list of the gear you own, per league. Items come from in-game Ctrl+C while scanning is on, from pasted text, or from a PoB save. Copies wait for your review, and every change can be undone. |
| **Gear optimisation (Tối ưu đồ)** | Compares items, finds upgrades slot by slot, and optimises a whole set for DPS, balance or survival with Life/resistance thresholds. It uses Path of Building's own calculation running headless. Small searches are exhaustive; large ones are bounded and say so. |
| **Campaign progress (Tiến độ)** | Tracks quests, bosses, permanent rewards, trials, waypoints, Conquerors battles and troop unlocks per character and league, from Client.txt, screenshots and your own entries. It lists confirmed gaps apart from items to check, and suggests where to go next. |

## Requirements

- Windows 10 or 11 with the WebView2 runtime (included in Windows 11).
- [uv](https://docs.astral.sh/uv/) to run from source. Python 3.10 or later; development uses 3.13.
- Optional: a [Path of Building (PoE2)](https://github.com/PathOfBuildingCommunity/PathOfBuilding-PoE2)
  install, used for character saves and for calculations.
- Optional: an English Windows OCR language, used to read screenshots in Tiến độ. Manual entry works without it.

## Installation

### From source

```powershell
uv sync
.venv\Scripts\poe2c gamedata update      # gem and passive names from Path of Building (PoE2)
.venv\Scripts\poe2c-app                  # open the window
```

`gamedata update` uses the latest PoB2 release and falls back to the `dev` branch when the release
data is unusable. `--from <PoB2 folder>` reads a local install, and `--ref <tag>` pins a version.

### Portable build

```powershell
.\build.ps1                              # builds dist\ (about 54 MB; no Python needed to run it)
.\build.ps1 -Test                        # also runs the command line and a window self-test
.\build.ps1 -OutputDirectory D:\apps\poe2c
```

`dist\` contains `PoE2Companion.exe` (the window), `poe2c.exe` (the command line and MCP server) and
`_internal\` (the runtime). The folder can be copied anywhere. Both executables use the same data
folder. The build stops if one of the built executables is running. PyInstaller's work files go to
`%LOCALAPPDATA%\poe2c-BuildCache`.

## Desktop app

The window has eight screens:

| Screen | Purpose |
|---|---|
| So sánh guide | The character against the guide stage for its level |
| Nhân vật | Equipment laid out like the in-game inventory, with in-game style tooltips |
| Kho đồ | Your gear list: scan, paste, import from PoB, review, archive, undo |
| Tối ưu đồ | Item comparison, upgrade search, whole-set optimisation, build comparison with your gear |
| Tiến độ | Campaign progress, missed rewards, next actions, Client.txt and screenshot intake |
| Cây passive | Passive tree map and allocation order |
| Guide | The guide's stages |
| Cài đặt | Character, PoB folder and program, imports, game data, cleanup |

The window looks for new PoB saves each time it gets focus. **Mở PoB** opens Path of Building; after
*Import* and *Save* there, the window picks up the new save.

### Shared slots and guide notes

In **Nhân vật → Trang bị → Dùng chung**, choose the main hand, off hand or both. Tick the skills
you also use in set II. Companion remembers these choices by character and league across imports.
If either identifier is missing, they apply only to the current snapshot. An occupied set II slot
always keeps its own item. The skill choices apply while at least one slot is shared.

Comparisons and simulations use a private copy. The original PoB save and its displayed saved stats
stay unchanged. **Lấy mã PoB** gives you a code to import the adjusted copy into Path of Building.

In **Guide**, select a level range and choose **+ Giai đoạn này** or **+ Ghi chú chung**. Paste text
from the guide or choose a saved HTML, TXT or Markdown file. Review the text before saving. HTML
import only reads text present in the file. If the page loads tips dynamically, copy those paragraphs
from the browser. Notes appear in Guide and So sánh guide and survive a guide update with the same
level ranges. Saving an empty note removes it.

### Stash scanning

Press **Bắt đầu quét**, then in PoE2 hover an item and press Ctrl+C.

- Clipboard text is read only while the game window is in front, and only item text is stored.
- Scanning stops when you press stop, after 5 minutes without a new item, or when the window closes.
- The app sends no input to the game and never reads its memory.

### Gear optimisation

When a PoB (PoE2) folder is found (the one with `Launch.lua` and `lua51.dll`), comparisons are calculated by
PoB's own Lua code in a separate headless process. PoB's window does not open, its login is never used,
and its folder and saves are only read. Without PoB, the stash still works and items are compared line by
line. The output is labelled as a text comparison, never as calculated numbers.

The PoB worker uses about 540 MB while it calculates and exits after 2 minutes unused. To check the
engine against the PoB app after a PoB update:

```powershell
.venv\Scripts\python tools\pob_probe.py "POB\Builds\<save>.xml" --record
```

For a portable PoB 0.26.0 install in `POB\`, this patch preserves quest rewards when the API omits
them and keeps a skill's weapon set when its supports change. Apply it from the repo root and reopen PoB.

```powershell
git apply tools/patches/pob-0.26.0-import-and-spirit.patch
```

### Campaign progress

Progress is compared with a versioned catalog in `src/poe2c/campaign_data/`. The catalog describes patch
1.0, and every entry has sources, a verification date and a confidence level. Coverage is shown per act
and category; percentages appear only where the catalog is complete.

| Evidence | What it can prove |
|---|---|
| **Client.txt**, read only when you press *Đọc log* or while *Theo dõi* is on | That an area loaded (shown as "seen, needs confirmation"), and the character level from level-up lines. It never proves that a boss, quest, battle or reward is done. |
| **Screenshots**, pasted or picked; read with Windows OCR on your PC | Whatever fields you confirm. Every field can be edited, uncertain ones need a tick, and images are not kept unless you ask. |
| **Your entries and corrections** | Anything. Each one can be undone. |
| **PoB save** | In **Tiến độ → Phần thưởng → Quest Rewards trong PoB**, review the active configuration of the matching character and league. Select the bonuses you have collected and record them together as one action you can undo. |

The log is split into play sessions. **You assign each session to a character**; names from level-up lines
appear as hints. Attempts, completion and reward claims are tracked separately, so a later defeat never
erases a victory. Contradicting evidence goes to review. **Confirmed gaps** (evidence says the reward was
not taken) are listed apart from **checks** (status unknown in an act you have already passed). Army
composition and formations are out of scope for this screen.

## Command line

```powershell
poe2c import "samples\<guide>.zip"           # import or refresh a guide
poe2c builds                                 # list guides
poe2c stage 35                               # skills, supports, passives and gear at level 35
poe2c diff 41 42                             # what changes between two stages
poe2c character use xarcstark                # follow a character (PoB saves)
poe2c character show                         # latest snapshot
poe2c character import <PoB code or link>    # pobb.in / poe.ninja links work too
poe2c compare                                # character vs the guide stage for its level
poe2c app [--debug]                          # open the window
poe2c mcp                                    # MCP server over stdio
poe2c clean [--dry-run] [--keep-snapshots N] # caches, temp files, database compaction
```

PoB saves are found in `Documents\Path of Building (PoE2)\Builds` by default; change the folder with
`character use --dir <folder>`. Only saves whose import hash matches the followed character are imported.

## Claude Code and Codex (MCP)

`.mcp.json` registers the server for sessions started inside this repository. It contains no machine
path, because `uv run --no-sync` resolves the project, so any clone works after `uv sync`. To make the
server available in every folder:

```powershell
claude mcp add --scope user poe2 -- <repo>\.venv\Scripts\poe2c.exe mcp
codex mcp add poe2 -- <repo>\.venv\Scripts\poe2c.exe mcp
```

| Group | Tools |
|---|---|
| Guides and character | `list_builds`, `get_build_stage`, `compare_build_stages`, `import_build`, `get_character`, `compare_to_build`, `get_passive_path`, `get_character_history`, `import_character`, `get_status` |
| Stash | `list_stash`, `get_stash_item`, `evaluate_loot`, `compare_item` |
| Calculations (background runs) | `find_upgrades`, `optimize_gear`, `compare_builds`, `get_run`, `cancel_run` |
| Campaign progress (read only) | `get_campaign_progress`, `get_act_progress`, `find_missed_content`, `get_missing_rewards`, `get_boss_progress`, `get_quest_progress`, `get_battle_history`, `get_missing_troop_unlocks`, `get_progress_timeline`, `recommend_next_actions` |

Example prompts:

- "Which permanent rewards did I miss before Act 3?"
- "Where should I go next?"
- "Check my stash for upgrades."
- "Best gear keeping 75% resistances."
- "Compare these two builds with my gear."

The assistant cannot start clipboard scanning, import Client.txt or record campaign evidence; those
actions stay in the window.

## Data and privacy

- **Storage:** everything is in one SQLite database (WAL mode), `%LOCALAPPDATA%\poe2-companion\poe2c.db`.
  Set `POE2C_HOME` to use another folder. Before new tables are added for the first time, a copy is
  saved in `backups\`.
- **Network:** nothing is uploaded. The app has no web server and no open port; the page is served to
  WebView2 in memory. The only outgoing requests are game data updates from the PoB repository and PoB
  links you import.
- **Client.txt:** only parsed fields are stored (area id, area level, area name, level-ups, deaths, times).
  Chat, seeds and raw lines are never stored.
- **Screenshots:** read on your PC and deleted after recognition unless you choose to keep them.
- **Display:** the WebView2 profile is temporary. GPU acceleration is off to save memory; set
  `POE2C_GPU=1` to turn it on.
- **Temporary files:** the PoB worker folder, a screenshot being read and the WebView2 profile go to
  the system temp folder as `poe2c-<kind>-<process id>-*` and are deleted when they are done with. If
  the app is killed or Windows shuts down with it open, the next start of the window (or
  `poe2c clean`) removes the ones whose process has ended.

## Architecture

```
src/poe2c/
  cli.py, desktop.py, mcp_server.py   entry points (command line, window bridge, MCP tools)
  db.py                               SQLite connection, core schema, migrations
  builds.py, buildfile.py             guide import and stages
  character.py, pobfile.py            PoB saves and snapshots
  gamedata.py, luadata.py, passivemap.py   PoB game data and the passive tree
  stash.py, itemtext.py, clipboard_win.py  gear list, item text parser, clipboard scanning
  evaluator.py, pobworker.py, optimizer.py, compare.py, lua/   headless PoB calculation and search
  campaign.py                         campaign service shared by the window and MCP
  campaign_db.py, campaign_contracts.py    campaign tables (own schema version) and shared types
  campaign_data/                      versioned campaign catalog (JSON) with loader and validator
  campaign_log.py                     Client.txt discovery, incremental import, play sessions
  campaign_progress.py                evidence -> objective states, rewards, recommendations
  campaign_ocr.py, campaign_mcp.py    screenshot recognition, campaign MCP tools
  ui/                                 index.html, app.js, style.css, campaign.js, campaign.css
```

The window and the MCP server call the same service functions. Each call opens its own database connection.
Long work runs outside the UI thread, either in pywebview bridge threads or in the PoB worker process.

## Development

```powershell
uv sync                     # includes the dev group (pytest, PyInstaller)
uv run pytest -q -rs        # 347 passed, 17 skipped on a clean checkout
.\build.ps1 -Test
```

- **Skipped tests:** tests that need the third-party sample guide (see `samples/README.md`) or a local
  PoB install in `POB\` are skipped when those are missing. The rest use a stand-in engine
  (`tests/fakepob.py`) and synthetic campaign data (`tests/campaign_fixtures.py`).
- **Test isolation:** tests run against a temporary `POE2C_HOME` and never touch your data. pytest
  keeps its temp folders only after a run with failures (`pyproject.toml`): the PoB tests copy
  about 80 MB.
- **Icon:** `tools\make_icon.py` redraws `src\poe2c\ui\app.ico`.

## Documentation

| Topic | Documents |
|---|---|
| Stash and gear optimisation | [Design](docs/stash-design.md) · [Plan](docs/stash-plan.md) · [Progress and test results](docs/stash-progress.md) |
| Campaign progress | [Implementation status, limits, contracts](docs/campaign-progress.md) · [Agent prompt](docs/campaign-agent-prompt.md) |
| Campaign and Battlefield design | [Design](docs/campaign-battlefield-design.md) · [Plan](docs/campaign-battlefield-plan.md) · [Prompt](docs/campaign-battlefield-prompt.md) |
| Battlefield optimiser (planned) | [Agent prompt](docs/battlefield-agent-prompt.md) · [Sample observations](docs/battlefield-observations.json) |
