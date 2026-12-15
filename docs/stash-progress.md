# Tiến độ: Kho đồ và Tối ưu trang bị

Cập nhật 15/12/2026 · [Thiết kế](stash-design.md) · [Kế hoạch](stash-plan.md)

Đã làm xong 8 bước của kế hoạch. Engine tính toán của Path of Building (PoE2) chạy được mà không cần giao diện PoB, và số liệu khớp với PoB. Vì vậy so sánh item, tìm nâng cấp, tối ưu nhiều món và so build đều dùng số do PoB tính, không dùng ước lượng. Nếu máy không có PoB, kho đồ và phần so dòng mod vẫn dùng được.

## Checklist theo bước

### 01 · Mẫu và parser: xong

- [x] `itemtext.py` đọc văn bản Ctrl+C của PoE2 và item trong XML của PoB. Hỗ trợ:
  - Normal, Magic, Rare, Unique.
  - Requirements, properties, sockets, rune, implicit, explicit, enchant.
  - Corrupted, Unidentified, Mirrored, Sanctified.
- [x] Phân biệt item level với level yêu cầu. Giữ nguyên văn bản gốc. Dòng mod không nhận ra được giữ nguyên, không đoán nghĩa.
- [x] `pobfile.list_items` liệt kê item trong XML và phân loại: đang mặc, set vũ khí phụ, đặt trong socket, không dùng.
- [x] `character.snapshot_xml` / `get_snapshot_row` tách phần đọc XML. Kết quả của `get_character` cũ không đổi.
- [x] Mẫu trong `tests/fixtures/stash/` đã lược thông tin riêng. Có cả CRLF, tiếng Pháp, tin nhắn chat, currency, flask.
- Kiểm thử: `tests/test_itemtext.py` (14).

### 02 · Thử engine PoB: đạt

- [x] `src/poe2c/lua/pob_headless.lua` chạy mã Lua của PoB trong LuaJIT (`lua51.dll` của chính bản PoB đã cài), qua `pobworker.py` (ctypes). Tiến trình riêng, nói chuyện bằng JSON lines.
  - Không mở giao diện.
  - Thư mục người dùng của PoB được chuyển sang thư mục tạm, nên `Settings.xml` (chứa token đăng nhập) không bao giờ được đọc.
  - Mọi lệnh ghi file ra ngoài thư mục tạm đều bị chặn.
- [x] `evaluator.py`:
  - Worker có timeout, hủy được và tự khởi động lại khi chết.
  - Pool mỗi tiến trình giữ một worker, tự đóng sau 2 phút không dùng.
  - Cache kết quả trong bảng `calc_cache`. Khoá cache gồm phiên bản PoB, hash adapter, hash XML, cấu hình và các món thay.
- [x] Chọn skill chính (socket group), phạt kháng, bộ vũ khí 1/2.
- [x] PoB không lắp được món (sai ô, không đọc được, ô không hợp lệ với đồ đang mặc) thì báo lỗi, không tính bừa. Ví dụ PoB bị crash khi đặt nhẫn vào ô mũ; trường hợp này nay bị chặn trước khi tính.
- [x] `tools/pob_probe.py` kiểm tra trên bản sao file Save. Kết quả với PoB 0.25.0 và adapter cuối:

| Kiểm tra | Kết quả |
|---|---|
| 117 chỉ số `PlayerStat` mà giao diện PoB đã lưu, so với engine chạy ngầm (cả lượt tính chính lẫn lượt tính dùng để so sánh) | 117/117 khớp, sai lệch 0 |
| A → B → A (đổi quiver rồi đổi lại) | trở về đúng số ban đầu |
| Thay một món so với nạp XML mới trong tiến trình mới | giống hệt |
| Nhẫn trái và phải, item Ctrl+C so với cùng item ở định dạng PoB | đạt |
| Thiếu thuộc tính, thiếu level, sai ô, item không đọc được | đều được báo |
| 8 socket group làm skill chính, phạt kháng 0 / -60 | đạt (kháng lửa 49 → -11, chỉ trừ một lần) |
| Ép timeout, hủy giữa chừng | worker bị dừng ngay; sau khi hủy vẫn dùng tiếp được |
| Hash thư mục PoB, thư mục Builds và file Save trước/sau | không đổi |
| Thời gian | khởi động 1,95 s, nạp build 0,31 s, 100 lần thay: trung vị 4,8 ms, p95 10,4 ms, 0 lỗi |
| Bộ nhớ worker | khoảng 540 MB |

- Ghi kết quả đối chiếu vào DB để app hiển thị "đã đối chiếu": `.venv\Scripts\python tools\pob_probe.py "<file Save>.xml" --record`. App chỉ coi là đã đối chiếu khi đúng phiên bản PoB và adapter đó; khi PoB cập nhật thì cần chạy lại.
- Kiểm thử: `tests/test_evaluator.py` (10, chạy với PoB thật trên bản sao tạm của `POB/`, bỏ qua khi không có PoB).

### 03 · Lưu kho: xong

- [x] Thêm các bảng `item_bases`, `stash_scopes` (league + profile), `stash_sessions`, `stash_items`, `stash_events`, `optimization_runs`, `calc_cache`. Đặt `SCHEMA_VERSION = 1`.
- [x] Trước lần nâng cấp schema đầu tiên trên DB đã có dữ liệu, app tự sao lưu sang `backups\poe2c-schema0.db` (dùng SQLite backup).
- [x] Fingerprint: món giống hệt được đưa vào hàng chờ xem lại, không tự gộp. Copy lại cùng món trong một lượt quét được tính là trùng. Món giống đồ đang mặc được đánh dấu.
- [x] Phiên bản theo từng item (mỗi lần sửa phải đúng phiên bản đang có), revision cho mỗi kho, cất / khôi phục, hoàn tác (từ chối nếu đã có lần sửa mới hơn). Nhập theo lô trong một giao dịch, lỗi giữa lô thì không lưu gì.
- Kiểm thử: `tests/test_stash.py` (15).

### 04 · Màn Kho đồ: xong

- [x] Mục "Kho đồ" trên thanh điều hướng.
  - Tìm kiếm.
  - Lọc theo loại, ô trang bị, tab, độ hiếm, level yêu cầu (có nút "lv nhân vật").
  - Danh sách có nút "Tải thêm".
  - Chọn league.
- [x] Khung chi tiết hiện tooltip như trong game, đặt cạnh món đang mặc ở cùng ô.
  - Ngay trong khung: xử lý món trùng, đổi tab, cất / khôi phục, xem văn bản gốc.
- [x] "Dán item": xem trước rồi mới lưu. "Nhập từ PoB": xem trước các món không mặc trong bản Save, chọn món muốn lưu. Có hoàn tác.
- [x] Có trạng thái trống, đang tải và lỗi. Nhãn tiếng Việt; tên item, skill và mod giữ tiếng Anh.

### 05 · Quét Windows: xong

- [x] `clipboard_win.py`: bấm "Bắt đầu quét", vào PoE2, rê chuột lên món đồ rồi bấm Ctrl+C.
- [x] Chỉ đọc clipboard khi cửa sổ đang ở trước là PoE2. App nhận biết qua tên tiến trình `PathOfExile*` hoặc lớp cửa sổ `POEWindowClass`, dùng `QueryFullProcessImageNameW`; không đọc bộ nhớ game.
- [x] Bỏ qua nội dung đã có trước khi bật quét. Không lưu và không ghi log văn bản không phải item.
- [x] Clipboard bị khóa thì thử lại tối đa 6 lần. Văn bản dài quá 64 KiB thì bỏ qua.
- [x] Cùng một văn bản copy hai lần trong 1,5 s chỉ tính một lần.
- [x] Âm báo tùy chọn. Tự dừng sau 5 phút không có item mới. Mỗi tiến trình chỉ có một lượt quét; đóng app là dừng quét.
- [x] Không tự động hóa thao tác trong game. MCP không bật được chức năng quét.
- Kiểm thử: `tests/test_clipboard_win.py` (6, gồm cả một lần đọc clipboard Windows thật).

### 06 · So một món: xong

- [x] `compare.compare_item` so trước / sau theo số tuyệt đối và %:
  - DPS của skill đang chọn, Life, ES, EHP, Armour, Evasion.
  - Các kháng (kháng chỉ hiện số tuyệt đối), thuộc tính, Spirit, cùng các chỉ số khác.
- [x] Kiểm tra level và thuộc tính từng món. Chỉ báo những yêu cầu mà lần đổi đồ làm hỏng; yêu cầu đã thiếu từ trước không bị đổ cho món mới. Có cảnh báo khi tổng yêu cầu của gem tăng thêm.
- [x] Hai khối tách riêng:
  - "PoB tính" (đã kiểm chứng).
  - "So sánh dòng mod (chỉ là văn bản, không phải tính toán)".
  - Khi không có PoB hoặc item chưa giám định thì chỉ có khối so mod.
- [x] `find_upgrades` thử từng món ở mọi ô hợp lệ. Món cần level cao hơn được liệt kê vào "để dành cho sau".

### 07 · Tối ưu nhiều món: xong

- [x] `optimizer.py`, với mục tiêu DPS, Cân bằng (căn bậc hai của tích tỉ lệ DPS và tỉ lệ EHP) hoặc Sống sót. Hỗ trợ:
  - Ngưỡng Life, EHP, kháng.
  - Khoá ô, loại món, giới hạn số món đổi, ngân sách số lần tính.
- [x] Giữ đúng các ràng buộc:
  - Một món chỉ dùng một lần.
  - Ring 1 / Ring 2 hoán đổi được, trừ món ghi rõ trái/phải.
  - Unique "Limited to".
  - Thuộc tính bù chéo (món A cho Dex để mặc được món B), có gợi ý thứ tự mặc.
  - Spirit.
  - Quiver phải đi với cung.
- [x] Thử mọi tổ hợp khi không gian tìm kiếm vừa ngân sách; khi đó kết quả được ghi `optimal_in_space`. Không gian lớn hơn thì tìm có giới hạn: từng món, rồi từng cặp, rồi beam; kết quả ghi `best_tried`, kèm lý do dừng. Món tăng mục tiêu dưới 0,1% không được tính là nâng cấp.
- [x] Khi đồ đang mặc chưa đạt ngưỡng, app vẫn đề xuất các bộ đạt ngưỡng. Bộ có điểm thấp hơn hiện tại được đánh dấu "đạt ngưỡng" kèm ghi chú.
- [x] Mỗi lần chạy là một run nền, ghi vào `optimization_runs`.
  - Có tiến độ, heartbeat, và hủy được từ desktop lẫn MCP.
  - Run trùng yêu cầu với kho và bản Save chưa đổi thì dùng lại kết quả cũ.
  - Kết quả cũ được đánh dấu `stale` khi kho, bản Save hoặc PoB đã đổi.
  - Run của tiến trình đã chết được đánh dấu `interrupted`.
- [x] Màn "Tối ưu đồ":
  - Chọn skill chính và phạt kháng.
  - Đặt mục tiêu, ngưỡng, khoá ô, ngân sách.
  - Bấm "Tối ưu cả bộ" hoặc "Tìm nâng cấp từng món".
  - Xem tiến độ, hủy.
  - Kết quả hiện chênh lệch xanh/đỏ, nút loại món, cảnh báo khi kết quả đã cũ.
- Kiểm thử: `tests/test_optimizer.py` (20). Engine giả cộng chỉ số đơn giản, đủ để đối chiếu với một vòng duyệt hết viết độc lập. Riêng phần tối ưu với PoB thật nằm trong `tests/test_evaluator.py`.

### 08 · So build: xong

- [x] `compare_builds`: mỗi bản Save PoB khác được tối ưu với đồ nhân vật đang mặc cùng kho đồ, theo cùng mục tiêu, ngưỡng và cấu hình. Báo cáo gồm:
  - Bộ đồ tốt nhất và chỉ số tốt nhất của từng build.
  - Gem còn thiếu.
  - Passive cần cộng / cần tẩy.
  - Item build dùng mà người chơi chưa có.
- [x] Không xếp hạng khi điều kiện khác nhau (level, phạt kháng, cấu hình boss); khi đó kết quả nêu lý do. Guide Mobalytics không có PoB thì chỉ hiện phần chênh lệch; gợi ý đồ dạng chữ của guide không bao giờ được coi là đồ đã có.
- [x] Mục "So build bằng đồ đang có" ở cuối màn Tối ưu đồ.

## MCP

`mcp_server.py` có 19 tool. Tool mới:

- `list_stash`
- `get_stash_item`
- `evaluate_loot`
- `compare_item`
- `find_upgrades`
- `optimize_gear`
- `get_run`
- `cancel_run`
- `compare_builds`

`get_status` cho biết thêm league của kho, số món, có đang quét không, trạng thái engine (có cả `verified`) và các run gần đây.

- Kết quả là JSON rút gọn. Có phân trang. Mỗi kết quả kèm nguồn, độ mới (revision, thời điểm Save), `claim` và giới hạn.
- Văn bản gốc của item chỉ trả về khi hỏi `include_raw`. `evaluate_loot` không lưu item vào kho.
- Desktop và MCP dùng chung `compare.py` và `optimizer.py`. Yêu cầu được chuẩn hóa (`normalise_request`), nên cùng một câu hỏi từ hai giao diện dùng lại đúng một run và ra cùng thứ hạng.

## Kết quả kiểm thử

| Lệnh | Kết quả |
|---|---|
| Trước khi làm (baseline) | 40 passed |
| `uv run --no-sync pytest -q` | 122 passed, g?m ki?m tra gi?i h?n s? m?n, h?t ng?n s?ch, ng??ng khi so build v? b?o to?n th? m?c do b?n g?i cung c?p |
| `.\build.ps1 -Test` (POE2C_HOME là bản sao DB thật) | Build 56,5 MB. Dòng lệnh ok. Cửa sổ ok: 7 màn đều hiện, 0 lỗi JS. Engine trong bản đóng gói (`poe2c.exe --pob-worker`) khởi động 2,1 s và tính được bản Save |
| Bản đóng gói trên máy không có PoB (POE2C_HOME trống) | Self-test ok. Engine báo "không có", nêu lý do; các màn vẫn hiện đúng trạng thái trống |
| `dist\poe2c.exe mcp` qua stdio | 19 tool. `evaluate_loot` tính bằng PoB thật trong 2,5 s, gồm cả khởi động worker. `find_upgrades` chạy xong |

Theo tệp:
- `test_itemtext` 14.
- `test_stash` 15.
- `test_clipboard_win` 6.
- `test_evaluator` 10 (PoB thật).
- `test_optimizer` 22.
- `test_pobworker` 1.
- `test_stash_mcp` 6.
- `test_desktop` 14. Gồm các trường hợp:
  - Cùng dữ liệu và thứ hạng qua desktop và MCP.
  - Kho đổi khi đang tính.
  - Hủy từ giao diện kia.
  - Worker chết.
  - Chế độ không có PoB.

## Nghiệm thu

| Mục trong kế hoạch | Trạng thái |
|---|---|
| Kho đồ: dán, xử lý trùng, lọc tab, hỏi MCP, khởi động lại vẫn còn | Đã thử trên bản sao DB bằng cửa sổ thật (điều khiển bằng script) và bằng test |
| Quét thử thật trong game | **Chưa làm**: cần người chơi thử với PoE2 đang chạy (xem bên dưới) |
| Tối ưu: chọn Ice Shot, khoá cung, đặt ngưỡng Life và kháng, bộ đổi nhiều món | Đã thử với PoB thật trên bản sao dữ liệu thật: thử mọi tổ hợp (60/60 lần tính, 0 lỗi). Phương án đầu đổi 3 món, khi tính lại bằng worker mới không dùng cache thì ra số giống hệt |
| Thay kho thì kết quả cũ bị đánh dấu; hủy không làm mất kết quả đã xong | Có test (`test_desktop`, `test_optimizer`) |
| So hai build cùng kho; khác điều kiện thì không xếp hạng | Có test (`test_optimizer::test_compare_builds`) |
| Bản đóng gói có và không có PoB | Đạt |

## Giới hạn còn lại

- Engine chỉ chạy trên Windows x64 (`lua51.dll` của PoB), và cần một thư mục PoB (PoE2) có `Launch.lua` và `lua51.dll`. Không có thì chỉ so được dòng mod.
- Adapter gắn với cách PoB tổ chức mã bên trong. Khi PoB cập nhật:
  - Cache cũ tự hết hiệu lực.
  - Nếu PoB đổi cấu trúc thì engine báo lỗi chứ không tính sai một cách lặng lẽ.
  - Nên chạy lại `tools/pob_probe.py --record`.
- Worker tốn khoảng 540 MB khi đang tính và tự đóng sau 2 phút rảnh.
- Kết quả chỉ đúng với skill chính và cấu hình đã chọn. Mod mà PoB không hỗ trợ thì không được tính, và được liệt kê theo từng món.
- Đồ đang mặc là đồ trong bản Save PoB gần nhất, không phải trạng thái trong game lúc đang chơi.
- Item chưa giám định không được tính.
- Thứ tự mặc đồ (`equip_order`) chỉ ước lượng từ các dòng cộng thuộc tính phẳng.
- Ring 1 / Ring 2 được coi là hoán đổi được, trừ món ghi rõ trái/phải.
- So build:
  - Mỗi build được tính ở level của bản Save của build đó.
  - Flask, charm và jewel giữ theo từng build.
  - Build khác level hoặc khác cấu hình thì không xếp hạng.
- Danh sách kho chỉ gồm những gì người chơi đã thêm vào. App không đọc kho trên server (không dùng endpoint stash có đăng nhập).

## Người chơi cần tự kiểm tra

1. Thử quét thật:
   1. Mở Kho đồ, bấm "Bắt đầu quét".
   2. Vào PoE2, rê chuột lên vài món đồ, bấm Ctrl+C.
   3. Mỗi món phải hiện trong danh sách và có âm báo.
   4. Copy chữ trong cửa sổ khác: không được lưu.
   5. Bấm dừng, đóng app, mở lại: đồ vẫn còn.
2. Sau mỗi lần cập nhật PoB, chạy `tools/pob_probe.py <file Save> --record`.
