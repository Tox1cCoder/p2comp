# Battlefield and Reserve Optimizer — standalone coding prompt

Work in the existing poe2-companion repository on Windows. You are the lead engineer. Implement the feature end to end, including production code, tests, UI, MCP and docs. Start now. Communicate in Vietnamese and use Vietnamese UI labels. Preserve English game names and original tooltip wording.

## Repository and boundaries

Read AGENTS.md where applicable, README.md, pyproject.toml, build.ps1, packaging/poe2c.spec and the relevant parts of src/poe2c and tests. Inspect git status, current branch and uncommitted work. The gear optimizer was shipped at 94a1f46 on main. Work on the current code, including newer changes. Preserve Kho đồ, Tối ưu đồ, headless PoB, existing MCP contracts and user changes. Never reset or overwrite unrelated files. Read docs/campaign-battlefield-design.md and docs/campaign-battlefield-plan.md if present. This prompt is self-contained if those local planning files are absent.

Use the existing Python, SQLite WAL, pywebview, vanilla JS/CSS, MCP and PyInstaller architecture. Reuse services across desktop and MCP. Keep each feature in dedicated modules. Only the lead edits shared entry points and shared dependencies. Register new UI assets through desktop.page_html(), which currently inlines app.js and style.css. Keep CSP, JS escaping, test and package compatibility. Add scoped styles. Register tools on the existing MCP server without replacing its other tools. Extend get_status under a dedicated key.

## Start from a fresh checkout

Use paths relative to the repository root. Inspect git worktree list and git status first. Work on feature/battlefield-optimizer. If the session already has a dedicated checkout or worktree for this feature, use it. Otherwise, from a clean main checkout create a sibling worktree before writing any code:

    git worktree add -b feature/battlefield-optimizer ../poe2c-battlefield-optimizer HEAD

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

Build Quân đội and Battlefield for PoE2 Conquerors of Wraeclast. Implement only army management, screenshot recognition, formation search, swap recommendations and visualization. Leave quest and battle completion tracking to the Campaign feature. Keep docs/battlefield-progress.md current.

## Roles

Wave 1
1. Mechanics agent owns troop_data.py, troop_data/ and catalog tests. Research current game rules and publish a sourced, versioned troop and mission catalog.
2. Army recognition agent owns troop_recognition.py and dedicated tests. Implement active and reserve card detection, quantity OCR, tooltip extraction and portrait matching.
3. Solver agent owns formation.py, formation_solver.py, solver tests and benchmarks. Implement joint roster selection and placement, transparent scoring and independent exhaustive checks.

Wave 2
4. Battlefield vision agent owns battlefield_vision.py and vision tests. Detect deployment polygons, occupied slots, enemy markers, quantities and candidate adjacency.
5. Frontend agent owns ui/army.js, ui/battlefield.js and ui/battlefield.css. Build editable inventory and interactive formation views with manual input and image review.
6. Integration agent owns battlefield_mcp.py and dedicated test_battlefield_mcp.py and test_battlefield_desktop.py. Implement tool registration, end-to-end parity, invalid inputs and regression checks.

Lead owns army_db.py, army.py, battlefield.py, shared contracts, image access coordination, dependency decisions and integration. Start by delivering the manual data model and basic service API so roles need not wait for computer vision. Never make OCR a prerequisite for using the solver.

## Sources and knowledge base

Consult current GGG release notes and game UI first. Cross-check PoE2DB, PoE2 Wiki and reliable community sources. Verify patch compatibility. Store stable ID, name, faction, rank, portrait references, role, unit Power, cost semantics, abilities, tags, limitations, recruitment sources, strengths, weaknesses, counters, support relationships, mission requirements, source URL, patch and verification status. Distinguish verified numeric effects from qualitative descriptions. Record unknowns explicitly. Investigate limits, stack splitting, adjacency, resource requirements, victory and troop loss rules. Do not invent missing information. Allow manual edits and confirmed tooltip updates.

## Visual reference data

Use the four user screenshots if attached. Make them available to the relevant helpers through supported local references, outside Git. If present read docs/battlefield-observations.json. The following transcriptions are sufficient for service and solver fixtures. They cannot establish OCR accuracy.

A. Dark Battlefield. Tray rows [18,20,16,2] and [17,3,3,12]. Total 91. Tray Power 578, deployed 0, enemy 719. Visible enemy labels top to bottom [2,15,7,19,14,26,6]. Top portrait partially hidden.
B. Bright Battlefield. Tray rows [18,22,16,2] and [33,12,10,12]. Total 125. Tray Power 789, deployed 0, enemy 532. Enemy labels [9,15,10,15,9,7,9].
C. Your Army rows [19,26,21,7] and [14,30,17,11], eight groups, 145 soldiers, displayed active Power 1262. Reserve Troops rows [17,16,8,3], [2,12,3,20], [16,23,34,36], [9,13,23,empty]. Fifteen visible reserve groups, 235 soldiers. Total visible 380. Completeness of reserves unknown.
D. Azak Shaman tooltip shows 19 soldiers, unit Power 7, stack Power 133, Cost 100. Fiery support caster. Empowers adjacent melee allies with fire magic. Check 19 × 7 = 133. Portrait and quantity suggest C row I column 1. Require confirmation of uncertain matches. Do not infer buff magnitude, stacking, diagonal reach or total recruitment price.

Never seed production with these samples. A, B and C are independent observations of different army states. Do not infer chronology. Neither battlefield can automatically use C's reserves. Detect mismatches even when total Power matches. Allow explicit reconciliation or clearly labeled hypothetical comparisons. Keep capture time, import time, source, revision, image hash, character, league, selected roster and linkage evidence. Changes invalidate stale results. Never silently change actual inventory after a recommendation.

## Local input and recognition

Support editable manual entry, paste and file selection. Evaluate practical local image processing and OCR options against accuracy, startup cost, licensing, installed size and Windows packaging. Support crop, scale, brightness, varying aspect ratios, partial occlusion, scrolling reserve lists and overlapping screenshots. Handle images off the UI thread. Keep images transient by default. Store structured data, provenance and confidence per field. Persist cropped templates only by opt-in.

Identify active and reserve grids independently. Keep distinct physical stack IDs even when portraits match. Distinguish empty, unknown and zero. Track position, count, status, troop type, rank if known and source. Prevent double counting across screenshots while retaining genuinely identical stacks. Maintain separate portrait references for cards, reserve, enemy circles and tooltips. Link confirmed labels for future imports. Detect arithmetic inconsistencies and show low-confidence results for correction.

Detect battlefield UI anchors, tray, deployed and enemy Power separately. Identify enemy markers, quantities, special mission UI, free and occupied positions. Represent angled deployment regions as normalized editable polygons with stable IDs. Allow adding, moving, resizing and removing regions, choosing orientation and correcting adjacency. Geometry can suggest edges. Only verified relationships count for confirmed effects. Do not assume a fixed grid or use tray rows as battlefield coordinates.

## Selection and placement

Optimize all confirmed active and reserve stacks jointly. Preserve a baseline. Enforce inventory conservation, group uniqueness, available positions, locks on groups and slots, reserve minima, verified restrictions and relevant resource budgets. Keep stacks intact unless verified rules allow splitting or merging. Include already deployed units without double counting. Report infeasible constraints precisely. Unknown mandatory rules result in a draft requiring confirmation.

Offer maximum known Power, verified support synergy, counter matching, balanced selection, valuable troop preservation, budget and custom preferences where data permits. Show the objective, units, tie-breaks, assumptions and data gaps. Keep game Power and heuristic scores separate. Never invent victory odds, casualty forecasts or damage multipliers. Do not treat missing stats as zero. Recruitment recommendations require confirmed prices, quantities and resources.

For small cases enumerate legal combinations and permutations. Verify independently against a brute force oracle. For large cases benchmark bounded search, retaining complementary groups and testing pair swaps and placement changes. Keep deterministic ordering, top distinct alternatives, time or state budgets, progress, cancellation and caching keyed by input revisions, graph, rules, locks and objective. Only claim optimality when proven. Report coverage, stop reason and relevant rejected combinations.

Return exact exchanges, quantities, projected reserves after swaps, assignments by slot, activated relationships, confirmed counters, current vs proposed Power when calculable, reasons, uncertainties and alternatives. Update actual roster only after confirmation.

## Desktop and MCP

Quân đội includes active and reserve grids, counts, Power, filters, editable tooltips, screenshot import, recognition review and history. Battlefield uses interactive SVG or Canvas. Provide an optional local screenshot background, editable geometry, enemy markers, unit portraits and counts, slot IDs, highlighted support links, current/proposed toggle, locks, objectives, progress, cancellation, swap checklist and explanation panel. Preserve manual use without images.

Expose get_army, get_reserves, get_troop_details, get_troop_synergies, get_battlefield, analyze_battlefield, optimize_formation, compare_formations, recommend_army_changes, recommend_recruitment, get_formation_history, get_formation_run and cancel_formation_run. Extend get_status.battlefield. Return compact structured results with revision, freshness, evidence, confidence and limits. Separate formation jobs from gear optimizer jobs. No hidden mutations from analysis calls.

## Acceptance

Verify A–D independently. Measure actual extraction accuracy per field, missed markers, false matches and correction counts on available images. Separate tuning from held-out examples. If images are missing, report OCR unverified and continue with manual workflow, fixtures and the solver.

Test three confirmed adjacent slots in a line 1–2–3 with two melee groups and Azak Shaman in Reserve. With synergy priority and no conflicting constraints, select the Shaman at 2 supporting both allies. Lock a melee group at 2 and verify only one adjacency for the Shaman. Remove verified edges and ensure no support is claimed. Also test unknown costs, duplicate portraits, incompatible snapshots, locked reserves, empty slots, infeasible placements, revision changes, deterministic ties, timeout, cancellation and inventory conservation. Verify the same scenario via desktop and MCP. Report benchmarks and actual evidence.

Start now.
