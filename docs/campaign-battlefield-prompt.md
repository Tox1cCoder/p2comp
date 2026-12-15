# Hai prompt để chạy trên máy mới

Mở bản clone mới nhất của `main` trong Codex. Nếu đã có repo trên máy, cập nhật `main` trước khi mở hai phiên. Dán mỗi khối vào một phiên riêng. Hai phiên có thể bắt đầu từ cùng thư mục gốc. Mỗi agent sẽ chuẩn bị worktree và môi trường riêng trước khi chỉnh code.

## 1. Campaign Progress Tracker

```text
Đọc và thực hiện đầy đủ docs/campaign-agent-prompt.md từ thư mục gốc repo.
Triển khai Campaign Progress Tracker. Hãy dùng subagent theo phân công trong file, tự chuẩn bị worktree và môi trường, viết code, kiểm thử và review. Thiếu Client.txt hoặc PoB thì tiếp tục bằng dữ liệu thử và ghi rõ giới hạn. Báo cáo bằng tiếng Việt.
```

[Prompt đầy đủ cho Campaign](campaign-agent-prompt.md) · Nhánh `feature/campaign-tracker`

## 2. Battlefield và Reserve Optimizer

```text
Đọc và thực hiện đầy đủ docs/battlefield-agent-prompt.md và đọc docs/battlefield-observations.json từ thư mục gốc repo.
Triển khai Battlefield Optimizer cho cả Your Army và Reserve Troops. Hãy dùng subagent theo phân công trong file, tự chuẩn bị worktree và môi trường, viết code, kiểm thử và review. Nếu thiếu ảnh gốc, dùng JSON cho logic và dữ liệu thử, tiếp tục triển khai và ghi rõ phần OCR chưa kiểm chứng. Báo cáo bằng tiếng Việt.
```

[Prompt đầy đủ cho Battlefield](battlefield-agent-prompt.md) · Nhánh `feature/battlefield-optimizer`

## Dữ liệu đi kèm

Repo có [thiết kế](campaign-battlefield-design.md), [kế hoạch](campaign-battlefield-plan.md) và [số liệu chép từ bốn ảnh](battlefield-observations.json). Ảnh gốc, log game, dữ liệu cá nhân, thư mục PoB và bản tải guide riêng không nằm trong Git. Có thể đính kèm ảnh gốc cho phiên Battlefield để đo độ chính xác OCR. Mỗi phiên cần báo rõ đường dẫn worktree, nhánh và các test đã bỏ qua.

## Tuỳ chọn chạy cả hai tính năng trong một phiên

Chỉ dùng khối này khi muốn giao cả hai tính năng cho một agent chính. Không chạy đồng thời với hai phiên trên.

```text
Implement Campaign Progress Tracker and Battlefield Optimizer in this existing
Windows PoE2 Companion repository. Communicate in Vietnamese. Keep the UI in
Vietnamese and retain original English game names.

Read AGENTS.md if present, README.md, pyproject.toml and these specifications:
- docs/campaign-battlefield-design.md
- docs/campaign-battlefield-plan.md
- docs/battlefield-observations.json

Inspect git status and existing code first. Preserve uncommitted work, including
any ongoing stash or PoB worker changes. Integrate with the existing Python,
SQLite WAL, pywebview, vanilla JS, MCP and PyInstaller architecture. Avoid
unrelated refactors. Work on these two features independently of the gear engine.

Implement the plan in order. Start coding after inspection and baseline tests.
Maintain docs/campaign-battlefield-progress.md with completed work, changed
files, test results, limitations and next steps. Continue through independent
tasks when evidence or external dependencies are missing.

Campaign:
Read Client.txt incrementally, read-only, with safe resume and deduplication.
Recognize structured area generation events. Exclude chat. Separate sessions
and characters. Build a versioned, sourced catalog of bosses, quests, permanent
rewards and Conquerors battles. Verify game facts against current sources.
Report gaps honestly. Preserve unknown states. Track completion, attempts and
reward collection separately. Provide manual confirmation, undo, evidence
details and prioritized missing content in the UI and MCP.

Battlefield:
Deliver usable manual entry first. Support local image import, editable
recognition, separate Your Army and Reserve Troops, troop tooltip records,
enemy markers and irregular deployment polygons with confirmed adjacency.
Use the JSON as manually transcribed test expectations only. Never seed the
live database with these values or hardcode a specific resolution or roster.
The four original images may only exist in the previous conversation.
Do not claim OCR validation from JSON. Keep working when images are missing.

Treat A, B and C as independent snapshots. Detect mismatches before linking.
Use D as a proposed tooltip match for C's first card. Validate 19 × 7 = 133.
Model Azak Shaman's adjacent melee support without inventing a numeric buff.
Search jointly over active groups, reserve substitutions and placement.
Respect ownership, locked slots, reserves to keep and confirmed game rules.
Show an actionable list of swaps, slot assignments, reasons, missing evidence,
search coverage and a comparison to the original formation. Handle uncertainty,
cancel and stale results. Do not fabricate win chances or casualties.

Implement the MCP tools listed in the design with shared application services.
Use local processing. Never automate game inputs, read game memory, upload
screenshots or logs, or alter the player's game files. Use temporary databases
and isolated fixtures for tests. Do not commit private player data.

Run uv run pytest -q before and after implementation. Add parser, storage,
solver, MCP and UI tests from the plan. Verify small searches independently
against exhaustive enumeration. Run .\build.ps1 -Test on Windows in isolation.
Fix regressions. Report completed features, actual test and packaging results,
unverified functionality and concise usage instructions in Vietnamese.
```
