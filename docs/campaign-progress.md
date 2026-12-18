# Campaign Progress Tracker (Tiến độ) — tiến độ triển khai

> **2026-12-18:** đã gỡ phần nhận ảnh chụp (OCR, `campaign_ocr.py`) theo yêu cầu: Tiến độ chỉ còn
> Client.txt, PoB và ghi nhận tay. Quan sát nguồn `screenshot` đã lưu trước đó vẫn được tính và hiển thị.
> Các mục OCR bên dưới là lịch sử.

Nhánh `feature/campaign-tracker`, worktree `../poe2c-campaign-tracker` (tách khỏi checkout chính và khỏi
`feature/battlefield-optimizer`). Không commit/push khi chưa được yêu cầu. Tài liệu này được cập nhật
liên tục để tiếp tục được sau khi mất ngữ cảnh.

## Baseline (16/12/2026, commit 614854d)

`uv sync --locked` → `uv run --no-sync pytest -q -rs`: **105 passed, 17 skipped** (4 skip vì thiếu guide
mẫu Fubgun, 13 skip vì không có PoB trong `POB/` của worktree). Python 3.13.7.

## Kiến trúc

| Module | Chủ sở hữu | Vai trò |
|---|---|---|
| `campaign_contracts.py` | lead | Từ vựng chung: category, reward type, evidence kind, state, TypedDict |
| `campaign_db.py` | lead | Bảng `campaign_*`, phiên bản riêng `meta.campaign_schema_version` (không đụng `PRAGMA user_version`) |
| `campaign.py` | lead | Service dùng chung cho desktop và MCP: scope, đọc evidence, gọi engine, view, phân trang |
| `campaign_data/` + `tests/test_campaign_catalog.py` | research | Danh mục JSON có phiên bản, loader, validator, coverage |
| `campaign_log.py` + `tests/test_campaign_log.py` | log | Tìm Client.txt, parse, import theo byte offset, session, follow |
| `campaign_progress.py` + `tests/test_campaign_progress.py` | progress | Engine thuần: evidence → state, reward, recommendation; ghi evidence/undo |
| `ui/campaign.js`, `ui/campaign.css` | frontend | Màn Tiến độ |
| `campaign_ocr.py` + `tests/test_campaign_ocr.py` | recognition | Nhận ảnh chụp, OCR cục bộ, preview sửa được |
| `campaign_mcp.py` + `tests/test_campaign_mcp.py`, `tests/test_campaign_desktop.py` | integration | `register(server)` cho 10 tool MCP, test parity |
| `desktop.py`, `mcp_server.py`, `ui/index.html`, `ui/app.js`, `ui/style.css`, `packaging/`, `pyproject.toml`, README | lead | Điểm nối chung, chỉ sửa tối thiểu |

Không sửa `db.py`: bảng tạo bằng `campaign_db.ensure(conn)` (idempotent, gọi đầu mỗi hàm service).

## Hợp đồng dữ liệu

Kiểu chung ở `src/poe2c/campaign_contracts.py`. Schema ở `src/poe2c/campaign_db.py`.

### Catalog API (`poe2c.campaign_data`)

```python
load(patch: str | None = None) -> Catalog        # bản cho patch (mới nhất nếu None); CatalogError nếu hỏng
patches() -> list[dict]                           # [{patch, catalog_version, label, current}]
validate(cat: dict) -> list[str]                  # lỗi; rỗng = hợp lệ
coverage(cat: dict) -> dict                       # theo act và category: complete|partial|unknown + số mục
map_id(cat: dict, old_id: str) -> str | None      # id cũ -> id hiện tại qua id_map (chuỗi nhiều bước)
class CatalogError(ValueError)
```

### Log API (`poe2c.campaign_log`)

```python
parse_line(line: str) -> dict | None              # thuần; None nếu không phải sự kiện tin cậy
discover() -> list[dict]                          # [{path, origin, exists, size, mtime}] origin: configured|process|steam|standalone|common
configured_path(conn) / set_path(conn, path)      # meta 'campaign_log_path'
import_file(conn, path, *, utc_offset_min=None, max_bytes=None) -> dict
    # {file_id, path, new_events, duplicates, bytes_read, offset, size, restarted: None|'replaced'|'truncated',
    #  partial_line: bool, sessions: [ids touched], error?}
list_sessions(conn, *, status=None, scope_id=None, cursor=None, limit=50) -> dict   # {items, next_cursor, total}
assign_sessions(conn, session_ids, scope_id, by='user') -> dict   # trả trạng thái cũ để undo
unassign_sessions(conn, session_ids) / ignore_sessions(conn, session_ids)
events_for_scope(conn, scope_id) -> list[sqlite3.Row]   # sự kiện của session đã gán
status(conn) -> dict                              # file đã đọc, session chưa gán, follow
class Follower: start(path, interval=2.0) / stop() / status()   # một thread, dừng sạch khi đóng app
FOLLOWER: Follower
```

### Progress API (`poe2c.campaign_progress`)

```python
compute(catalog, evidence: list[Evidence], context: Context) -> ProgressResult   # thuần, không DB
recommend(result, catalog, limit=10) -> list[Recommendation]
record(conn, scope_id, observations: list[dict], *, source, kind='record', summary=None) -> dict
    # ghi campaign_actions + campaign_evidence trong MỘT giao dịch; trả {action_id, evidence_ids}
undo(conn, scope_id, action_id=None) -> dict     # action mới nhất chưa undo nếu None; revoke evidence
stored_evidence(conn, scope_id, include_revoked=False) -> list[Evidence]
```

### Service (`poe2c.campaign`) — desktop và MCP chỉ gọi lớp này

Mọi hàm nhận `conn`, gọi `campaign_db.ensure`. Scope chọn bằng `scope_id` hoặc `character`/`league`.
Phân trang `cursor` (chuỗi số) + `limit`, trả `next_cursor`. Không bao giờ trả dòng log gốc.

## Quy tắc bằng chứng (tóm tắt)

| Bằng chứng | Trạng thái |
|---|---|
| Không có / thiếu danh mục / chưa rõ nhân vật | `unknown` |
| Chỉ có sự kiện tạo vùng khớp | `detected` (cần xác nhận) |
| attempt/defeat, chưa thắng | `attempted` |
| victory/completed, objective có thưởng vĩnh viễn, chưa có bằng chứng nhận | `reward_pending` |
| reward_claimed | `reward_claimed` |
| not_completed + đã qua mốc + đủ điều kiện | `confirmed_missing` |
| Điều kiện tiên quyết đã biết là chưa đạt | `locked` |
| Quan sát mâu thuẫn | `needs_verification` |
| Nhánh còn lại của lựa chọn loại trừ đã chọn | `excluded` |

## Tiến độ theo bước

- [x] 01 Baseline, worktree, contracts, schema
- [x] 02 Wave 1: catalog (patch 1.0, 240 mục, coverage partial), log (43 test), engine (48 test), service
- [x] 03 Wave 2: OCR (46 test, Windows OCR en-US), MCP 10 tool + test desktop/MCP parity (27 test)
- [x] 03b UI Tiến độ (`campaign.js/css`, 6 tab chính). Tổng quan có liên kết tới toàn bộ gợi ý và mục còn thiếu.
  Mở khóa quân nằm trong Conquerors. Dòng thời gian nằm trong Ghi nhận.
- [x] 04 Tích hợp desktop/MCP/get_status, packaging (`campaign_data` trong datas), README
- [x] 05 Review độc lập (11 lỗi thật: session lẫn nhân vật, confirmed_gap sai, thứ tự giờ log/UTC, undo gán
  session, bỏ gán chéo scope, reward không thuộc objective, lỗi lọt khỏi bridge, race Follower, hạ phiên bản
  schema, map reward id, liệt kê trùng nhóm lựa chọn) — đã sửa hết, có test hồi quy

## Kết quả đã xác minh

| Hạng mục | Kết quả |
|---|---|
| pytest toàn bộ (cuối) | **346 passed, 17 skipped** (skip như baseline: thiếu guide mẫu, thiếu PoB) |
| `git diff --check` | sạch |
| `build.ps1 -Test` (LOCALAPPDATA/POE2C_HOME tạm, output riêng) | 54 MB, CLI ok, 8 màn ok, `js_errors: []`, catalog JSON có trong `_internal` |
| Self-test cửa sổ từ source với DB tạm có dữ liệu | Màn Tiến độ hiện dashboard, không lỗi JS |
| Client.txt thật | **Chưa kiểm tra**: guard toàn cục chặn đọc ngoài `$HOME` (Steam ở Program Files (x86)) |
| OCR trên ảnh game thật | **Chưa đo**; chỉ thử ảnh tổng hợp "VICTORY / FARIDUN GATES" |

## Tự động và cần xác nhận

| Tự động | Cần người chơi |
|---|---|
| Tìm Client.txt, đọc theo offset, tách session, gợi ý tên nhân vật từ dòng level-up | Gán session cho nhân vật |
| Đánh dấu "đã thấy khu vực" cho mục có area id khớp | Mọi hoàn thành/thắng/nhận thưởng |
| Level nhân vật từ dòng level-up của session đã gán | Lựa chọn nhánh loại trừ |
| OCR đề xuất trường kèm độ tin cậy | Xác nhận từng trường OCR trước khi lưu |
| Xếp ưu tiên việc tiếp theo | Sửa/hoàn tác khi sai |

## Giới hạn đã biết

- Danh mục 1.0 phần lớn `partial`; `mandatory` chỉ chắc cho 10 mục (6 boss act + 4 quest) nên không có phần trăm.
- Phần thưởng `life` gộp cả +20 Life và 5% increased Life: không cộng `amount` khác đơn vị (xem `detail`).
- Thời gian log là giờ máy, không có múi giờ; so thứ tự với ghi chú thủ công (UTC) có thể lệch.
- Tên troop trong catalog là câu mô tả, nên OCR khó khớp mở khóa quân.
- Session tách khi có dòng level-up/death của nhân vật khác; vùng nhân vật khác chơi trước lần level-up đầu
  tiên trong cùng session vẫn không phân biệt được (log không ghi tên khi đăng nhập).
- Lần level-up/chết của thành viên party cũng mở session mới (người chơi gán thêm một session).
- "Bỏ qua" session chưa hoàn tác được; độ tin cậy OCR không sửa được trong preview (sửa trường → high).
- Màn chọn objective gọi `campaign_act` cho từng act (6 lần).
