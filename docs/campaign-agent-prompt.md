# Campaign Progress Tracker — standalone coding prompt

Work in the existing poe2-companion repository on Windows. You are the lead engineer. Implement the feature end to end, including production code, tests, UI, MCP and docs. Start now. Communicate in Vietnamese and use Vietnamese UI labels. Preserve English game names and original tooltip wording.

## Repository and boundaries

Read AGENTS.md where applicable, README.md, pyproject.toml, build.ps1, packaging/poe2c.spec and the relevant parts of src/poe2c and tests. Inspect git status, current branch and uncommitted work. The gear optimizer was shipped at 94a1f46 on main. Work on the current code, including newer changes. Preserve Kho đồ, Tối ưu đồ, headless PoB, existing MCP contracts and user changes. Never reset or overwrite unrelated files. Read docs/campaign-battlefield-design.md and docs/campaign-battlefield-plan.md if present. This prompt is self-contained if those local planning files are absent.

Use the existing Python, SQLite WAL, pywebview, vanilla JS/CSS, MCP and PyInstaller architecture. Reuse services across desktop and MCP. Keep each feature in dedicated modules. Only the lead edits shared entry points and shared dependencies. Register new UI assets through desktop.page_html(), which currently inlines app.js and style.css. Keep CSP, JS escaping, test and package compatibility. Add scoped styles. Register tools on the existing MCP server without replacing its other tools. Extend get_status under a dedicated key.

## Start from a fresh checkout

Use paths relative to the repository root. Inspect git worktree list and git status first. Work on feature/campaign-tracker. If the session already has a dedicated checkout or worktree for this feature, use it. Otherwise, from a clean main checkout create a sibling worktree before writing any code:

    git worktree add -b feature/campaign-tracker ../poe2c-campaign-tracker HEAD

If the branch or path already exists, locate the matching worktree and resume it without resetting. For an existing branch without a worktree, use git worktree add with that branch and a free path. Never reuse the other feature's checkout. If the environment restricts sibling folders, use an allowed isolated checkout. Keep all subsequent commands and subagent writes inside your chosen worktree. Pass the absolute worktree root to each subagent explicitly. Report its path and branch. Preserve existing changes.

In a new worktree use uv sync --locked with the dev group (included by default), then uv run --no-sync pytest -q -rs. Use a supported Windows Python version with tomllib for packaging. The original machine's .venv, POB/, downloaded guides, private DB, Client.txt and screenshots are not in Git. Run with available fixtures and report skipped tests. Do not require the original machine or previous chat. Give packaging its own temporary LOCALAPPDATA and POE2C_HOME for the build process only, and pass a unique -OutputDirectory to build.ps1 to prevent cache collisions.

Never commit or push unless explicitly requested. Use temporary POE2C_HOME and test DBs. Preserve real saves, settings, login data and the existing dist build.

## Required multi-agent workflow

First inspect the code, record baseline tests, define shared typed contracts and fixture shapes, and assign disjoint file ownership. Then actually spawn specialized subagents using available tools. Run independent tasks concurrently within capacity. With four slots, keep one lead and run at most three helpers at a time. Use waves, reusing completed agents for later roles if necessary. Pass each role the contracts, inputs, scope and acceptance tests. Do not delegate overlapping edits. Each role delivers its implementation or research data, tests, limitations and changed paths. Review work as it arrives. Continue your own database, service and integration tasks while helpers work. If delegation is unavailable, state that and execute the same roles yourself. Do not stop at planning.

Lead owns db.py integration, desktop.py, mcp_server.py, ui/index.html, ui/app.js, ui/style.css, packaging, dependency changes and final review. Prefer idempotent table creation in a feature module with a small registration hook. Respect existing db.SCHEMA_VERSION, migrations and backup logic. Never use a conflicting schema version. Use one connection per thread and short write transactions. Keep slow work off the UI thread. Do not create a permanent background service. Do not automate game input, read game process memory or use undocumented authenticated endpoints. Keep screenshots and logs local. Do not send personal data to external services or commit private fixtures.

## Verification and delivery

Run uv run --no-sync pytest -q before and after changes when the existing venv is ready. If a fresh environment is needed, create an isolated one with the locked dependencies. Do not kill an active MCP process to unblock uv sync. Add focused unit and integration tests, use the existing in-process MCP client test pattern, test the real desktop bridge, and check the packaged app with .\build.ps1 -Test -OutputDirectory <new-empty-temporary-path> and isolated POE2C_HOME. Verify the old seven screens still work and new assets are included. Review changes with git diff --check and inspect untracked files. If an external dependency is missing, implement and verify independent paths, keep a working manual fallback and explain exactly what remains untested.

Have an independent reviewer inspect the integrated changes if capacity permits. Fix reproducible defects, rerun tests and report actual results. Do not claim completion of unverified functionality. Provide changed files, data coverage, test and packaging results, limitations, steps to use the desktop feature, MCP examples and remaining work in Vietnamese. Keep a feature-specific progress document current across context resets. Do not request routine confirmation between phases.

## Feature scope

Implement only Campaign Progress Tracker. Add the Tiến độ screen. Track story and side quests, bosses, optional encounters, permanent rewards (passive points, Spirit, attributes, resistances), Ascendancy trials, waypoints, Conquerors missions and troop unlocks by character, league and patch. Answer what is known, what is still uncertain, which rewards are missing and where to go next. Leave army composition and deployment to the Battlefield feature. Keep progress in docs/campaign-progress.md.

## Roles

Wave 1
1. Research agent owns campaign_data/ and test_campaign_catalog.py. Build and validate the versioned campaign catalog, dependencies, sources and coverage report.
2. Log agent owns campaign_log.py and test_campaign_log.py. Investigate actual log grammar read-only and implement history import, follow mode, session boundaries and deduplication.
3. Progress agent owns campaign_progress.py and test_campaign_progress.py. Implement the evidence model, objective state transitions, reward logic, undo and prioritized recommendations against the lead's service contract.

Wave 2
4. Frontend agent owns ui/campaign.js and ui/campaign.css. Implement dashboard, Act details, timeline, correction and filters. Test UI states.
5. Recognition agent owns campaign_ocr.py and recognition tests. Implement local screenshot intake and review, with manual fallback for unsupported screens.
6. Integration agent owns campaign_mcp.py and dedicated test_campaign_mcp.py and test_campaign_desktop.py. Register tools through a function invoked by the lead. Test service parity, errors and migrations.

Lead owns campaign_db.py, campaign.py, contracts, shared hooks, version handling, feature documentation and cross-module acceptance. Implement service stubs early so roles can work in parallel.

## Catalog and sources

Research the current full-release PoE2 campaign, Act by Act. Prefer GGG patch notes, official documentation and confirmed game UI. Cross-check PoE2DB, PoE2 Wiki and community claims. Follow source usage terms. Distinguish older Early Access routes from the current game. Record stable objective ID, patch range, Act, internal area IDs and aliases, display name, category, mandatory/optional status, location, prerequisites, mutually exclusive choices, reward ID/type/amount, troop unlock conditions, evidence requirements, source URL, verification date and confidence. Unknown fields stay unknown. Validate unique IDs, dependencies, choice groups, cycles and cross-patch mappings. Keep old progress when upgrading. Report actual coverage by Act and category. Avoid misleading percentages on incomplete catalogs.

## Read-only log pipeline

Look for logs\Client.txt next to the running PoE2 executable, in common install directories or a path selected by the user. Discover the local install dynamically, including Steam and standalone variants. Support missing or locked files and manual configuration. Inspect only relevant event patterns. An example is Generating level 44 area "G3_town" with seed 1. Prior observations include Conquerors_Caravan, Conquerors_FaridunGates, Conquerors_FaridunQimah, Conquerors_ForestCamp, Conquerors_NobleCemetery, Conquerors_Prison, Conquerors_Village_Defence and Conquerors_Village_Offense. These examples are not a complete mission catalog.

Parse only recognized structured event lines with trusted prefixes. Reject chat lookalikes. Do not retain raw log lines, seeds or chat. Use byte offsets, atomic event and cursor commits, file identity and checkpoint fingerprints. Handle partial lines, CRLF, repeated visits, rotation, truncation, restarts and re-import. Keep original event time and timezone certainty. Allow optional incremental monitoring while the app runs with clean shutdown. Separate sessions and leave ambiguous events unassigned until user confirmation. Do not attribute all history to the current character.

## Evidence and UI

Area generation is evidence that an area loaded. It cannot alone establish boss defeat, quest completion, troop unlock, waypoint discovery, victory, reward collection or character level. Track attempts, outcomes and rewards independently. Retain evidence and corrections with timestamps, source, confidence and reversible history. A later defeat cannot erase a prior win. Conflicting evidence requires review. Use PoB snapshot saved_at and stats for corroboration only. Distinguish unknown, locked, available, detected, attempted, in progress, completed, reward pending, reward claimed, confirmed missing and needs verification. Absence of a log entry never establishes missing content.

Add screenshot paste/file selection for campaign maps, quest journal, permanent rewards and battle results. Recognize only supported fields, show editable previews and confidence, require confirmation for ambiguous observations, and support complete manual entry without OCR. Do not retain original images by default.

Dashboard shows character, league, patch, last detected Act/area, progress denominator, important missing rewards and next actions. Provide Act drilldown, timeline, filters, evidence inspection, corrections and undo. Separate confirmed gaps from checks. Show precise destinations, prerequisites, reward and reason. Prioritize permanent rewards, progression blockers and troop unlocks. Respect optional objectives and mutually exclusive rewards. Do not double-count rewards.

## MCP contract

Implement get_campaign_progress, get_act_progress, find_missed_content, get_missing_rewards, get_boss_progress, get_quest_progress, get_battle_history, get_missing_troop_unlocks, get_progress_timeline and recommend_next_actions. Add get_status.campaign. Accept character, league, patch and relevant filters. Paginate long results. Return source timestamps, evidence and coverage gaps, with no raw logs. Make these tools read-only by default. Keep campaign mission history separate from formation history.

## Acceptance

Test clean and legacy DBs, repeated imports, partial lines, chat spoofing, file replacement, multiple characters and leagues, missing files, timezone uncertainty, unknown IDs, conflicting evidence, quest choices, repeat losses, delayed reward claims, undo, catalog changes and incomplete coverage. Verify that an area-only event never marks a boss or reward complete. Check a read-only sample of real Client.txt if accessible. Verify desktop and MCP agree for the same character and observation set. Document what is automatic and what still requires confirmation.

Start now.
