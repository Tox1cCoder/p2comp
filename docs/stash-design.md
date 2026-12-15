# Kho đồ và Tối ưu trang bị

Đề xuất ngày 15/12/2026 · [Kế hoạch triển khai](stash-plan.md)

## Quyết định sản phẩm

Trả lời hai câu hỏi theo thứ tự. Với nhân vật đang chơi, thay món nào có lợi và cần đổi kèm món gì? Khi có nhiều cấu hình nhân vật hoàn chỉnh, cấu hình nào tận dụng kho đồ tốt nhất cho cùng một mục tiêu?

**Bản đầu** hỗ trợ nhập, kiểm kê và so sánh dòng chỉ số của trang bị. **Bản có mô phỏng** thử đổi một món, rồi nhiều món trên cùng nhân vật. **So sánh build** cần các bản PoB có skill, gem, passive và cấu hình chiến đấu cụ thể. Gợi ý gear trong guide Mobalytics là văn bản tham khảo, không chứng minh người chơi có món đó.

Theo [API Reference của GGG](https://www.pathofexile.com/developer/docs/reference), Account Stashes hiện chỉ dành cho PoE 1. Dùng thao tác sao chép chủ động và XML PoB. Không cần tài khoản, cookie, đọc bộ nhớ game hay điều khiển chuột. Chỉ xem xét nguồn API khi GGG hỗ trợ PoE 2.

## Trải nghiệm trên desktop

Thêm **Kho đồ** và **Tối ưu** dưới **Nhân vật** trong thanh bên hiện tại. Giữ tên item và mod bằng ngôn ngữ gốc. Các số dưới đây minh họa trạng thái giao diện.

```text
Kho đồ     [League ▾] [Tab tự đặt ▾]       [Dán món] [Nhập từ PoB]
● Đang quét    8 đã thêm · 2 cần xem · 1 trùng     [Dừng] [Hoàn tác]
Tìm tên hoặc mod…       [Vị trí ▾] [Có thể dùng ▾] [Nguồn ▾]

Món đồ            Vị trí   Yêu cầu   Tình trạng   │ So với món đang mặc
Glyph Flight      Quiver   Chưa rõ   Cần xác nhận │ +6% increased Attack Speed
Dire Impaler      Quiver   Lv 9      Đang mặc     │ Mất 12 Dexterity khi đổi
                                                  │ [Xem bản gốc] [Thử thay]
```

1. Chọn league theo snapshot, xác nhận nếu thiếu. Tab do người chơi đặt để dễ tìm lại. Kho mới giải thích cách dán một món hoặc bắt đầu quét. Không gợi ý kho đã đồng bộ đầy đủ.
2. Khi quét, mỗi Ctrl+C mới trong game thêm một món hợp lệ. Âm báo tùy chọn phân biệt thêm thành công và cần xem. Dừng khi đóng cửa sổ hoặc sau 5 phút không có item. Nếu bỏ lỡ lần copy, báo để copy lại. Dán thủ công luôn khả dụng.
3. Nhập từ PoB mở danh sách xem trước. Ví dụ một save có 17 item, 14 đang mặc và 3 quiver dư. Ba quiver có thể là đồ thử nghiệm. Chỉ đưa vào kho khi người chơi xác nhận còn sở hữu. Tách riêng item ở bộ vũ khí khác, socket passive hoặc bộ đồ phụ.
4. Chọn món để xem dòng được, mất và chưa hiểu. Tách item level khỏi cấp yêu cầu. Khi thiếu dữ liệu, hiển thị “Chưa rõ”. Cho phép sửa tab, đánh dấu đã bán, khôi phục, xác nhận hai món giống nhau hoặc thay bản cũ sau khi craft.

```text
Tối ưu      [Bản lưu ▾] [Ice Shot ▾] [Bộ vũ khí I ▾] [Cấu hình ▾]
Mục tiêu    [Cân bằng ▾]    Máu tối thiểu [___]   Kháng F/C/L [___/___/___]
Phạm vi     [Một món | Nhiều món]  [Khóa vị trí…]  [Chọn tab…]    [Tính]
Đã thử 84/300 · 12 bộ không hợp lệ · 3 lỗi tính                   [Hủy]

Phương án        DPS skill     Máu      EHP      F/C/L      Số món đổi
Đang mặc         …             …        …        …          0
Đề xuất 1        …             …        …        …          2
[Xem món cũ → mới và tab]  [Vì sao chọn?]  [Xem bộ bị loại]
```

Luôn hiện thời điểm lưu PoB và lần xác nhận kho gần nhất. Nếu chưa chọn skill, chưa xác định phạt kháng hoặc engine chưa sẵn sàng, nêu đúng nguyên nhân và cho xem so sánh mod. Không thay đồ tự động. Khi kết quả cũ, giữ để xem và yêu cầu tính lại trước khi đề xuất.

## Kiến trúc trong repo

```text
Windows clipboard / dán văn bản / snapshot XML
       ↓
clipboard_win.py → itemtext.py ← pobfile.py
                        ↓
desktop.Api ───────→ stash.py ←────── mcp_server.py
                        ↓
              db.py · SQLite WAL
                        ↓ đọc một phiên bản cố định
                optimizer.py → evaluator.py → tiến trình PoB riêng
                        ↓
                kết quả có nguồn và cảnh báo
```

- Giữ pywebview và UI HTML/CSS/JS trong src/poe2c/ui. Dùng desktop._call cho thao tác ngắn. Mỗi luồng có kết nối riêng. Không giữ giao dịch ghi trong khi chạy PoB.
- character._store đã lưu XML nén trong character_snapshots.data. Tách hàm đọc XML dùng chung với load_snapshot. Thêm hàm liệt kê item theo ID nội bộ XML và nơi tham chiếu. Giữ nguyên ý nghĩa của parse_xml()["items"] là đồ đang mặc.
- pobfile.parse_item_text đọc định dạng PoB. Viết bộ đọc riêng cho clipboard game tiếng Anh, kiểm thử bằng mẫu thực. Cả hai trả Item gồm tên, base, rarity, slot có thể dùng, yêu cầu, thuộc tính, sockets, rune, mod theo nhóm, flags, dòng chưa hiểu và phiên bản parser. Giữ nguyên văn bản item để phân tích lại. Không đoán base magic hoặc loại mod khi thiếu căn cứ.
- Clipboard chỉ hoạt động trong phiên quét desktop. Dùng số thứ tự clipboard Windows để bỏ qua nội dung có sẵn và sự kiện lặp. Kiểm tra game đang ở foreground trước khi đọc, giới hạn 64 KiB, kiểm tra cấu trúc item trước khi lưu. Bỏ qua văn bản khác, không ghi log nội dung, không gửi raw qua MCP mặc định. Nếu không nhận diện được game, chuyển sang dán tay. Dùng textContent khi hiển thị dữ liệu nhập.

## Dữ liệu và tính nhất quán

Mở rộng db.SCHEMA bằng bảng mới. Dùng thời gian UTC, ID cục bộ, db.pack/unpack cho payload cấu trúc. Kho dùng chung giữa các nhân vật trong cùng hồ sơ và league.

| Bảng | Trường chính và quy tắc |
|---|---|
| stash_scopes | id, profile, league, revision. Duy nhất theo profile và league. Tăng revision trong giao dịch thay đổi kho. |
| stash_sessions | id, scope_id, source, tab, started_at, ended_at. Dừng phiên còn mở sau khi ứng dụng bị tắt đột ngột. |
| stash_items | id, scope_id, tab, external_id tùy chọn, fingerprint, name, base, slot, required_level, status, raw, parsed, parser_version, last_seen, version. Chỉ mục theo scope/status/slot và scope/fingerprint. |
| stash_events | id, session_id, item_id, kind, before_data, after_version, created_at. Hoàn tác khi version còn khớp, nếu đã sửa tiếp thì báo xung đột. |
| optimization_runs | id, scope_id, revision, snapshot_hash, config_hash, engine_version, state, progress, result, created_at. Lưu tóm tắt món và số liệu đã dùng để giải thích sau khi snapshot bị dọn. |

ID của thẻ Item trong XML chỉ có nghĩa trong file đó. Chỉ dùng unique ID ổn định của item nếu có, với chỉ mục duy nhất có điều kiện trong scope. Nếu thiếu, fingerprint từ nội dung chuẩn hóa khoảng trắng và xuống dòng, giữ số roll, chất lượng và rune. Fingerprint trùng chỉ báo nghi trùng. Không tự gộp hoặc đếm thêm. So với cả đồ đang mặc để tránh dùng cùng chiếc nhẫn hai lần. Không tự suy ra món đã bán vì một lần quét thiếu.

Chỉ dùng món trạng thái available đã xác nhận. pending, archived và món trùng đồ đang mặc chưa phân giải bị loại kèm lý do. Món đang mặc lấy từ snapshot. Khóa và danh sách loại trừ thuộc cấu hình lần chạy. Dọn lịch sử nhân vật không được xóa kho. Sau khi dọn, kết quả thiếu nguồn chỉ đọc được.

## Hợp đồng tính toán

1. Cố định XML gốc, bộ đồ, weapon set, nhóm skill và phần skill, mục tiêu địch, buff, phạt kháng và phiên bản engine. Giữ nguyên cây và gem khi so đồ. Không mặc định chỉ số TotalDPS đã lưu là DPS của Ice Shot. Không trừ phạt kháng hai lần.
2. Evaluator nhận bản sao XML và danh sách thay thế theo slot. Trả validity, reasons, warnings, DPS của skill đã chọn, Life, EHP, kháng sau phạt, thuộc tính và yêu cầu chưa đạt. Tính lại cả bộ đang mặc bằng cùng engine. Giá trị thiếu trả null. Không dùng chỉ số lưu sẵn để suy ra mức tăng.
3. Thử chạy Lua của PoB trong tiến trình riêng với bộ điều hợp tối thiểu, giao tiếp JSON từng dòng qua stdin/stdout, có giới hạn thời gian và nút hủy. POB/LaunchServer.lua phục vụ xác thực. Chưa xác minh khả năng chạy tính toán độc lập. Không chỉnh thư mục cài đặt, không ghi vào Builds đang theo dõi.
4. Nếu chưa chạy được engine, xuất bản sao XML để người chơi mở, tính và lưu bằng PoB. Ghép kết quả với mã phương án, kiểm tra lại skill, cấu hình và item trước khi so. Nếu chưa chuyển đổi được item, cho sao chép text vào PoB thủ công. Ẩn tối ưu tự động khi chưa kiểm chứng.

## Tìm kiếm và xếp hạng

- Bắt đầu với cung, quiver, hai nhẫn, amulet, mũ, giáp, găng, giày và belt. Các vị trí khác giữ nguyên. Lọc league, slot, cấp yêu cầu, món bị khóa. Không loại sớm vì thiếu Dex, Str, Int hoặc kháng mà món khác có thể bù.
- Thử mọi thay thế đơn hợp lệ, kể cả nhẫn ở cả hai tay. Với nhiều món, duyệt hết khi số tổ hợp nằm trong ngân sách. Nếu lớn, giữ nhóm ứng viên đa dạng theo sát thương, phòng thủ và thuộc tính, thử cặp bù trừ trước khi giới hạn độ rộng tìm kiếm. Luôn giữ bộ gốc để đối chiếu. Một ID vật lý chỉ xuất hiện một lần.
- Kiểm tra trên bộ hoàn chỉnh gồm yêu cầu trang bị và gem, giới hạn unique, tương thích vũ khí, Spirit và ngưỡng người chơi chọn. Khi không xác minh được điều kiện, đánh dấu cần kiểm tra. Không gợi ý bộ phụ thuộc vòng vào thuộc tính của chính nó như một bộ chắc chắn mặc được.
- DPS ưu tiên sát thương skill. Sinh tồn ưu tiên EHP theo cùng cấu hình địch. Cân bằng mặc định xếp theo căn bậc hai của tích hai tỷ lệ DPS và EHP so với bộ gốc, sau khi đạt ngưỡng. Khi thiếu hoặc có mẫu số bằng 0, tắt điểm cân bằng. Hòa điểm ưu tiên ít món đổi rồi ID ổn định. Hiển thị riêng từng chỉ số và phương án đánh đổi. Nếu không đạt ngưỡng, báo mức thiếu, không tự hạ mục tiêu.
- Lưu cache theo hash XML, nội dung item theo slot, phiên bản parser, engine, game data và cấu hình tính. Kết quả tìm kiếm còn phụ thuộc revision, khóa, mục tiêu và ngân sách. Chỉ tuyên bố tối ưu trong phạm vi đã duyệt hết và không lỗi. Nếu bị giới hạn, ghi “Tốt nhất trong các bộ đã thử”, số bộ đã thử và lý do dừng.
- So nhiều build bằng cùng kho, cấp, mục tiêu địch, giả định buff và ngân sách tìm kiếm. Tối ưu độc lập từng build, không cộng đồ mẫu vào kho. Tách chi phí đổi gem, passive, món thiếu và điều kiện chưa xác minh. Chỉ xếp hạng chung khi thước đo tương đương. Mapping và bossing cần cấu hình riêng có kiểm chứng.

## Giao diện lập trình dự kiến

Desktop quản lý start_scan, stop_scan, import_preview, confirm_import, undo_event, set_item_status. MCP không tự bật clipboard. Desktop và MCP dùng chung các hàm đọc và tính sau.

| Hàm | Kết quả |
|---|---|
| list_stash(scope_id, filters, cursor, limit) | Trang item, revision, nguồn, lần xác nhận, cursor tiếp theo |
| evaluate_loot(text, snapshot_id) | Xem thử không lưu, cảnh báo parser và slot so được |
| compare_item(snapshot_id, item_id, slot, config) | Mod chênh lệch, trạng thái mô phỏng, số liệu trước/sau nếu có |
| find_upgrades(request) | Xếp hạng thay đơn và lý do loại |
| optimize_gear(request), get_run(id), cancel_run(id) | Mã tác vụ, tiến độ, kết quả hoặc lý do dừng |
| compare_builds(snapshot_ids, request) | So các cấu hình đã kiểm chứng, tách riêng guide chưa đủ dữ liệu |

Request gồm scope_id, revision, snapshot_id, config, objective, constraints, locked_slots và budget. Tiến trình khởi tạo sở hữu worker, ghi tiến độ vào SQLite. Tiến trình khác yêu cầu hủy qua DB. Dùng heartbeat để phát hiện phiên bị ngắt. Không cần dịch vụ chạy thường trực. Trả trạng thái rõ ràng khi thiếu snapshot, sai league, dữ liệu cũ, engine không khả dụng hoặc không có bộ hợp lệ.
