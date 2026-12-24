# PoE2 Companion

A local companion app for **Path of Exile 2** that runs on Windows. It follows a leveling guide stage by stage,
compares your character with it, keeps a list of the gear you own, optimises gear with Path of
Building's own calculation, tracks campaign progress (quests, bosses, permanent rewards and
Conquerors of Wraeclast battles) and suggests which troop cards to swap before an army battle.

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
| **Build guides** | Imports Mobalytics "Download build" files (`.zip` or several `.build` files picked together, imported as one guide) and shows skills, supports, passives and gear for any level. Re-importing a newer download lists what changed. Endgame guides split into phases (Early, Midgame, Uber Endgame…) instead of level ranges: you choose the phase you are at. |
| **Character** | Reads your Path of Building (PoE2) saves and compares the character with the guide stage you are at (by default the one for its level): missing gems, support tiers, passives and gear. |
| **Passive tree** | Draws the full tree from PoB data, with your allocated nodes, the nodes the guide still wants, and the order to take them in. |
| **Stash (Kho đồ)** | Keeps a list of the gear, jewels, relics, Waystones and tablets you own, per league. Items come from in-game Ctrl+C while scanning is on, from pasted text, or from a PoB save. Copies wait for your review, and every change can be undone. |
| **Item appraisal** | Rates every modifier line against the tiers its base can roll (PoB data), highlights the best (★) and second (☆) tiers, says whether the item looks worth listing on the market, and suggests crafts, the 1.0 league's reforging materials included. No prices. |
| **Gear optimisation (Tối ưu đồ)** | Compares items, finds upgrades slot by slot, and optimises a whole set for DPS, balance or survival with Life/resistance thresholds. It uses Path of Building's own calculation running headless. Small searches are exhaustive; large ones are bounded and say so. |
| **Campaign progress (Tiến độ)** | Tracks quests, bosses, permanent rewards, trials, waypoints, Conquerors battles and troop unlocks per character and league, from Client.txt, your PoB save and your own entries. It lists confirmed gaps apart from items to check, and suggests where to go next. |
| **Battle Optimizer (Trận đánh)** | Pick an act and a Conquerors battle, enter your Your Army and Reserve Troops cards once per character and league, then see which whole cards to keep, bring in and send back to reach the battle's required Power with the fewest moves. Advice only, before you place troops. |

## Requirements

- Windows 10 or 11 with the WebView2 runtime (included in Windows 11).
- [uv](https://docs.astral.sh/uv/) to run from source. Python 3.10 or later; development uses 3.13.
- Optional: a [Path of Building (PoE2)](https://github.com/PathOfBuildingCommunity/PathOfBuilding-PoE2)
  install, used for character saves and for calculations.

## Installation

### Download

Each [GitHub Release](https://github.com/Tox1cCoder/p2comp/releases) has
`PoE2Companion-vX.Y.Z-win64.zip`: unzip it anywhere and run `PoE2Companion.exe`. No Python needed.
The executables are not code-signed, so Windows SmartScreen may warn on first launch
("More info" → "Run anyway"). `.sha256` next to the zip holds its checksum
(`Get-FileHash <zip>` to compare).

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

The window has nine screens:

| Screen | Purpose |
|---|---|
| So sánh guide | The character against the guide stage you are at (**Đang ở**), or the one for its level |
| Nhân vật | Equipment laid out like the in-game inventory, with in-game style tooltips |
| Kho đồ | Your item list in sections (Trang bị, Jewel, Relic, Đồ map): scan, paste, import from PoB, review, archive, undo |
| Tối ưu đồ | Item comparison, upgrade search, whole-set optimisation, build comparison with your gear |
| Tiến độ | Campaign progress, missed rewards, next actions, Client.txt and manual entries |
| Trận đánh | Battle picker by act, troop cards per character and league, card-swap recommendation |
| Cây passive | Passive tree map and allocation order |
| Guide | The guide's stages and phases |
| Cài đặt | Character, PoB folder and program, imports, game data, cleanup |

Only one window runs at a time: opening the app again brings the open window to the front (restored
if it was minimized).

**Updating the character:** **Làm mới** gets the passive tree, jewels, items and skills from the game. It runs
your own PoB program for a few seconds without its window: PoB opens the character's save, does its two
imports with its own login, saves and closes. Companion never reads the login. Before that you need, once:
PoB logged in (*Import → Authorize*) and a save of the character. The PoB window must be closed, because two
running copies would overwrite each other. The save is replaced as with a manual import; the version before
it stays in the character history.

The window also looks for new PoB saves each time it gets focus. **Mở PoB** opens Path of Building; after
*Import* and *Save* there, the window picks up the new save.

### Guide stages and phases

A Mobalytics leveling guide names its stages by level ("lvl 22-30"), and Companion follows your
character's level through them. An endgame guide names them by phase ("Early", "Midgame",
"Hybrid swap", "Uber Endgame"), with no level: you move on when your gear and goals change. Phases
are listed from early to late after any leveled stages.

Choose the stage you are at in **So sánh guide → Đang ở**, or open it in **Guide** and choose
**Tôi đang ở giai đoạn …**. The choice is kept per guide, also after a guide update, and So sánh
guide, Cây passive, Guide (●) and the MCP tools use it. **Tự động theo level** goes back to following
the level. Until you choose, a guide of phases compares with its first phase and says so. A character
past the last leveled stage of a guide that also has phases gets its first phase.

Download every phase of an endgame guide into one folder and import the folder, or pick all the
`.build` files together: importing one phase's file alone replaces the guide's other phases.

### Shared slots and guide notes

In **Nhân vật → Trang bị → Dùng chung**, choose the main hand, off hand or both. Tick the skills
you also use in set II. Companion remembers these choices by character and league across imports.
If either identifier is missing, they apply only to the current snapshot. An occupied set II slot
always keeps its own item. The skill choices apply while at least one slot is shared.

Comparisons and simulations use a private copy. The original PoB save and its displayed saved stats
stay unchanged. **Lấy mã PoB** gives you a code to import the adjusted copy into Path of Building.

In **Guide**, select a stage and choose **+ Giai đoạn này** or **+ Ghi chú chung**. Paste text
from the guide or choose a saved HTML, TXT or Markdown file. Review the text before saving. HTML
import only reads text present in the file. If the page loads tips dynamically, copy those paragraphs
from the browser. Notes appear in Guide and So sánh guide and survive a guide update with the same
level ranges or phase names. Saving an empty note removes it.

### Stash scanning

Press **Bắt đầu quét**, then in PoE2 hover an item and press Ctrl+C.

- Clipboard text is read only while the game window is in front, and only item text is stored.
- Scanning stops when you press stop, after 5 minutes without a new item, or when the window closes.
- The app sends no input to the game and never reads its memory.

Relics, Waystones and tablets are stored but take no part in gear comparisons, optimisation or
appraisal. A tablet copied again after some uses waits for review, where it can replace the old copy.

### Item appraisal

In Kho đồ (an item's details, or the preview of pasted text) lines at the best tier the base can roll
show in gold with ★, second tiers with ☆; hover a line for its tier (`T1/9` = best of 9), prefix or
suffix and roll. Below the item: a verdict (Đáng treo market / Nên check giá / Giá trị thấp), free
affixes, and craft ideas for the item's state.

- Tiers come from `Data/ModItem.lua`, `Data/ModJewel.lua` and `Data/Bases/` of the PoB folder, read
  once per session. Ctrl+Alt+C text names each affix, which settles hybrid modifiers; with plain Ctrl+C
  a pair of lines is taken as one hybrid only when a line fits no single modifier. A line that matches
  nothing is listed as unrated, and a value outside every tier is marked `approx`.
- The verdict counts top and second-tier lines, weighting a short list of groups buyers look for
  (movement speed, skill levels, Spirit, Life, ES, resistances, weapon damage, speed, crit, rarity) and
  ignoring low-value ones (light radius, stun threshold, accuracy...). It knows no prices: "sell" means
  check the trade site.
- Craft ideas cover regular currency and omens, Abyssal bones, and the Conquerors of Wraeclast
  reforging materials (Forgemarks: Crimson / Sanguine / Sovereign Iron, Scarlet / Incurable / Undying
  Hide, Vermilion / Auric / Eternal Gold; Upgrading: Sanguar Resin / Thread / Oil; Bloodvials). The facts
  are kept in `src/poe2c/crafting.py` with a confidence per fact and the guides they came from
  (checked 2026-12-18, patch 1.0.0c).

In chat, paste the item and ask: the assistant calls `appraise_item`.

### Gear optimisation

When a PoB (PoE2) folder is found (the one with `Launch.lua` and `lua51.dll`), comparisons are calculated by
PoB's own Lua code in a separate headless process. PoB's window does not open, its login is never used,
and its folder and saves are only read (the one exception is the patch below, when the player applies it). Without PoB, the stash still works and items are compared line by
line. The output is labelled as a text comparison, never as calculated numbers.

The PoB worker uses about 540 MB while it calculates and exits after 2 minutes unused. To check the
engine against the PoB app after a PoB update:

```powershell
.venv\Scripts\python tools\pob_probe.py "POB\Builds\<save>.xml" --record
```

The app ships patches for PoB 0.26.0 and 0.27.0:
- preserves quest rewards when the API omits them;
- keeps a skill's weapon set when its supports change;
- records in the save the weapon set PoB calculates stats for;
- keeps a manually selected elemental resistance penalty when reimporting a character. The
  estimated penalty can still follow the character's progress.

For a supported portable or installed PoB folder:
**Settings → Bản vá PoB → Vá PoB**, or from the command line:

```powershell
poe2c pob-patch            # which fixes the PoB folder carries
poe2c pob-patch --apply    # apply the patch (close PoB first, or restart it afterwards)
poe2c pob-patch --revert   # take it out again
```

The app selects the bundled patch using the version in PoB's `manifest.xml`. It checks each change
against the installed Lua files before writing and skips changes that are already in place.
PoB 0.27.0 stores quest rewards on the passive tree. Reimport keeps the build's reward nodes and
their choices when the API supplies no reward nodes. If the API supplies those nodes, PoB uses the
imported choices.

PoB's files are not in git, so each PC needs the patch, and a PoB update overwrites it. **Settings →
Bản vá PoB** shows which fixes the PoB folder carries. The sidebar warns when the patch is missing.
`get_status` reports the same as `pob_patch`.

PoB's update check treats the patched files as damaged and downloads the originals again, then shows
**Update Ready** even when the version is the same. Applying that update removes the patch: press
**Vá PoB** again afterwards.

The import cannot know which weapon set a skill uses in game. A new skill starts in every set, and
PoB clears only the sets where the equipped weapon cannot use it. Set the weapon sets in PoB's
Skills tab once; later imports keep them.

### Campaign progress

Progress is compared with a versioned catalog in `src/poe2c/campaign_data/`. The catalog describes patch
1.0, and every entry has sources, a verification date and a confidence level. Coverage is shown per act
and category; percentages appear only where the catalog is complete.

| Evidence | What it can prove |
|---|---|
| **Client.txt**, read only when you press *Đọc log* or while *Theo dõi* is on | That an area loaded (shown as "seen, needs confirmation"), and the character level from level-up lines. It never proves that a boss, quest, battle or reward is done. |
| **Your entries and corrections** | Anything. Each one can be undone. Observations recorded from screenshots by earlier versions still count. |
| **PoB save** | In **Tiến độ → Phần thưởng → Quest Rewards trong PoB**, review the active configuration of the matching character and league. Select the bonuses you have collected and record them together as one action you can undo. |

The log is split into play sessions. **You assign each session to a character**; names from level-up lines
appear as hints. Attempts, completion and reward claims are tracked separately, so a later defeat never
erases a victory. Contradicting evidence goes to review. **Confirmed gaps** (evidence says the reward was
not taken) are listed apart from **checks** (status unknown in an act you have already passed). Army
composition is handled by the Trận đánh screen.

### Battle Optimizer

Path of Building 0.26.0 and the GGG character API have no data on the troops you own, so you enter them
by hand. The screen uses the same character and league as Tiến độ.

1. **Pick a battle.** Choose an act, then one of the 22 army battles of the 1.0 data (Acts 1-5: 5/5/4/4/4),
   or search by name. *Trận khác…* covers a battle that is not in the list (Act 6 is not verified); it is
   never written to campaign progress. The five Blood Basin quests have no battle and are not listed.
   From Tiến độ, a Conquerors battle has a *Chuẩn bị trận* button that opens it here.
2. **Enter your troops once.** Two tables, *Your Army* and *Reserve Troops*: search a troop type (or type
   a custom name), variant, quantity, unit Power and the card Power from the tooltip; lock a card to keep
   it where it is; move or delete cards. Enter in the quantity or card Power field adds the next row.
   Power is quantity x unit Power; a tooltip total that does not match is flagged. Each save is a new
   revision, so after a battle you only change the quantities. Unit Power from the catalog is marked as
   a reference until you confirm it.
3. **Enter the battle conditions** read on the battle screen: required Power to Attack, enemy Power
   (compared only), tray and deployed Power, Supplies needed and available, Siege Weapon, whether the
   field is empty, Your Army slots, tray card quantities and the minimum troops to keep in Reserve.
   An empty field means "not known", never 0. Catalog values (PoE2DB *Supply* and *Power*) are shown as
   references and are never copied into these fields.
4. **Tính đề xuất đổi nhóm.** The result lists cards to bring in, send back and keep, with quantity,
   Power before and after, the shortfall, the Reserve left and the reasons. Status: **ready** (eligible
   under confirmed conditions), **draft** (the list says what to confirm) or **blocked** (not enough
   Supplies, Siege Weapon missing, or no plan in a complete inventory). The search can be cancelled and
   stops at a state budget; then it claims nothing beyond what it checked. A result goes **stale** when
   the army or the conditions change. Eligible to Attack does not mean the battle is won.

The troop and battle catalog (`src/poe2c/campaign_data/battlefield-1.0.json`) ships with the app and
works offline. It comes from the [PoE2DB league page](https://poe2db.tw/us/Conquerors_of_Wraeclast_league)
checked on 2026-12-17 (77 troop types, 22 battles); `tools/make_battlefield_catalog.py` regenerates it.
Not in this version: placing cards on battlefield slots, the Atlas and recruiting.

## Command line

```powershell
poe2c import "samples\<guide>.zip"           # import or refresh a guide
poe2c builds                                 # list guides
poe2c stage 35                               # skills, supports, passives and gear at level 35
poe2c stage --stage Midgame                  # ... or at a stage, by name or number
poe2c use-stage Midgame                      # the stage you are at (auto: follow the level)
poe2c diff 41 42                             # what changes between two stages
poe2c diff --from-stage Early --to-stage Midgame
poe2c character use xarcstark                # follow a character (PoB saves)
poe2c character show                         # latest snapshot
poe2c character update                       # import from the game through PoB (as Làm mới)
poe2c character import <PoB code or link>    # pobb.in / poe.ninja links work too
poe2c compare [--stage Midgame]              # character vs the guide stage you are at
poe2c app [--debug]                          # open the window
poe2c mcp                                    # MCP server over stdio
poe2c clean [--dry-run] [--keep-snapshots N] # caches, temp files, database compaction
```

PoB saves are found in `Documents\Path of Building (PoE2)\Builds` by default; change the folder with
`character use --dir <folder>`. Only saves whose import hash matches the followed character are imported.

## Claude Code and Codex (MCP)

`.mcp.json` registers the server for sessions started inside this repository. It contains no machine
path, because `uv run --no-sync` resolves the project, so any clone works after `uv sync`. The server
runs as `python -m poe2c`, not through `.venv\Scripts\poe2c.exe`: `uv sync` rewrites that launcher, and
Windows refuses while a session keeps it running. Claude Code starts the server with the session and
stops it when the session ends; it does not depend on the window. To make the server available in
every folder:

```powershell
claude mcp add --scope user poe2 -- <repo>\.venv\Scripts\python.exe -m poe2c mcp
codex mcp add poe2 -- <repo>\.venv\Scripts\python.exe -m poe2c mcp
```

| Group | Tools |
|---|---|
| Guides and character | `list_builds`, `get_build_stage`, `compare_build_stages`, `set_build_stage`, `import_build`, `get_character`, `compare_to_build`, `get_passive_path`, `get_character_history`, `import_character`, `get_status` |
| Stash | `list_stash`, `get_stash_item`, `evaluate_loot`, `compare_item` |
| Items and crafting | `appraise_item` (tiers, sell verdict, craft ideas for pasted text), `crafting_reference` (regular currency, desecration, 1.0 reforging materials) |
| Calculations (background runs) | `find_upgrades`, `optimize_gear`, `compare_builds`, `get_run`, `cancel_run` |
| Campaign progress (read only) | `get_campaign_progress`, `get_act_progress`, `find_missed_content`, `get_missing_rewards`, `get_boss_progress`, `get_quest_progress`, `get_battle_history`, `get_missing_troop_unlocks`, `get_progress_timeline`, `recommend_next_actions` |
| Battle Optimizer (read only) | `get_army`, `get_battlefield`, `recommend_army_changes` (computes like the window, never saves) |

Example prompts:

- "Which permanent rewards did I miss before Act 3?"
- "Where should I go next?"
- "Check my stash for upgrades."
- "Is this worth selling? (paste the item)"
- "Best gear keeping 75% resistances."
- "Compare these two builds with my gear."
- "Which troop cards should I swap for Forest Outpost?"

The assistant cannot start clipboard scanning, import Client.txt, record campaign evidence or edit
troops and battle conditions; those actions stay in the window.

## Data and privacy

- **Storage:** everything is in one SQLite database (WAL mode), `%LOCALAPPDATA%\poe2-companion\poe2c.db`.
  Set `POE2C_HOME` to use another folder. Before new tables are added for the first time, a copy is
  saved in `backups\`.
- **Network:** nothing is uploaded. The app has no web server and no open port; the page is served to
  WebView2 in memory. The only outgoing requests are game data updates from the PoB repository and PoB
  links you import.
- **Client.txt:** only parsed fields are stored (area id, area level, area name, level-ups, deaths, times).
  Chat, seeds and raw lines are never stored.
- **Display:** the WebView2 profile is temporary. GPU acceleration is off to save memory; set
  `POE2C_GPU=1` to turn it on.
- **Temporary files:** the PoB worker folder and the WebView2 profile go to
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
  modtiers.py, appraise.py, crafting.py    modifier tiers from PoB data, sell verdict, crafting facts
  evaluator.py, pobworker.py, optimizer.py, compare.py, lua/   headless PoB calculation and search
  campaign.py                         campaign service shared by the window and MCP
  campaign_db.py, campaign_contracts.py    campaign tables (own schema version) and shared types
  campaign_data/                      versioned campaign catalog (JSON) with loader and validator
  campaign_log.py                     Client.txt discovery, incremental import, play sessions
  campaign_progress.py                evidence -> objective states, rewards, recommendations
  campaign_mcp.py                     campaign MCP tools
  battlefield.py                      Battle Optimizer service shared by the window and MCP (catalog,
                                      preparations, recommendations)
  battlefield_db.py, army.py          battlefield tables (own schema version), troop cards and revisions
  formation.py                        pure card-swap search (fewest moves, budget, cancel)
  battlefield_mcp.py                  Battle Optimizer MCP tools
  ui/                                 index.html, app.js, style.css, campaign.js/css, battlefield.js/css
```

The window and the MCP server call the same service functions. Each call opens its own database connection.
Long work runs outside the UI thread, either in pywebview bridge threads or in the PoB worker process.

## Development

**CI/CD (GitHub Actions):**
- `ci.yml` runs the tests on Windows for every push to `main` and every pull request.
- `release.yml` runs when a tag `vX.Y.Z` is pushed. It runs the tests, `build.ps1 -Test`, and publishes the
  zip as a GitHub Release.

To release: raise `version` in `pyproject.toml` and run `uv lock` (the lock file records it too, and CI
installs with `--locked`), commit, then `git tag v0.2.0` and `git push origin v0.2.0`. The tag must match
the version, or the workflow stops. Versions follow [semver](https://semver.org): the last number for
fixes only (0.1.0 → 0.1.1), the middle one when a feature is added (0.1.1 → 0.2.0).

```powershell
uv sync                     # includes the dev group (pytest, PyInstaller)
uv run pytest -q -rs        # 546 passed with the sample guide and POB\ present (see below)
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
| Battle Optimizer | [Status, limits, test results](docs/battlefield-progress.md) · [Agent prompt](docs/battlefield-agent-prompt.md) · [Sample observations](docs/battlefield-observations.json) |
