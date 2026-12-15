# Kế hoạch triển khai Kho đồ và Tối ưu trang bị

Đề xuất ngày 15/12/2026 · [Thiết kế và hợp đồng dữ liệu](stash-design.md)

## Thứ tự thực hiện

Mỗi dòng là một thay đổi có thể review và kiểm thử riêng. Thực hiện 01 và 02 trước để xác định độ tin cậy của dữ liệu và khả năng chạy PoB. Có thể phát hành kho đồ dù thử nghiệm engine chưa đạt.

| Bước | Phụ thuộc | Việc cần làm | Điều kiện hoàn thành |
|---|---|---|---|
| 01 · Mẫu và parser | — | Tạo tests/fixtures/stash với mẫu Ctrl+C đã ẩn thông tin riêng và XML tối giản. Tách đọc XML trong character.py, liệt kê item trong pobfile.py, thêm itemtext.py. | Phân biệt đang mặc, set phụ, socket và item dư. Giữ dòng lạ. Kết quả get_character cũ không đổi. |
| 02 · Thử engine | 01 | Tạo tools/pob_probe và evaluator.py. Kiểm tra runtime, thư viện Lua, cách nạp build và thay item. Ghi phiên bản, lệnh chạy, sai lệch, thời gian khởi động và thời gian mỗi lần thay. | Đạt tiêu chí đối chiếu bên dưới hoặc ghi rõ trở ngại và chuyển sang nhánh thủ công. |
| 03 · Lưu kho | 01 | Thêm bảng và chỉ mục trong db.py, service stash.py, import_preview và confirm_import. Dùng giao dịch cho item, event và revision. | Mở được DB cũ, chạy migration hai lần, không mất guide và snapshot. Hoàn tác không ghi đè lần sửa mới hơn. |
| 04 · Bản đầu dùng được | 03 | Nối desktop.Api và ui/index.html, app.js, style.css. Thêm Kho đồ, dán từng món, xem trước XML, tìm kiếm, lọc, lưu trữ, so mod. Thêm list_stash, evaluate_loot, compare_item vào mcp_server.py. | Dán một quiver, xác nhận, so với món đang mặc, đọc cùng item qua MCP sau khi khởi động lại. Không yêu cầu engine. |
| 05 · Quét Windows | 04 | Thêm clipboard_win.py, vòng đời start/stop, bộ đếm, âm báo tùy chọn, xử lý clipboard bận và tự dừng. | Qua kiểm thử quyền riêng tư và thử thật trong game. Dán thủ công vẫn hoạt động khi quét bị tắt. |
| 06 · So một món | 02, 04 | Nếu engine đạt, tích hợp worker, đổi slot trên bản sao, tính lại baseline, thêm find_upgrades. Nếu chưa đạt, làm luồng xuất và nhập kết quả PoB thủ công. | Thấy rõ skill, cấu hình, chỉ số thay đổi, nguồn và cảnh báo. Không có số mô phỏng cho item chưa được tính. |
| 07 · Tổ hợp | 06 tự động | Thêm optimizer.py, bảng optimization_runs, cache, giới hạn thời gian, hủy, kiểm tra dữ liệu cũ. Thêm màn Tối ưu và công cụ MCP cho tác vụ. | Khớp nghiệm duyệt hết trên bộ nhỏ. Bộ lớn báo phạm vi, lỗi và thời gian. Desktop và MCP trả cùng thứ hạng. |
| 08 · So build | 07 | Chuẩn hóa kịch bản, liên kết guide với snapshot đích, so tài nguyên thiếu, thêm compare_builds. | Hai build dùng cùng kho và kịch bản so được. Guide thiếu PoB chỉ hiện phần chênh lệch và yêu cầu còn thiếu. |

## Kiểm chứng rủi ro trước khi mở tối ưu tự động

**Đầu vào** dùng bản sao PoB đã lược thông tin riêng, có Ice Shot và Snipe để phát hiện tính nhầm skill. Chọn rõ nhóm skill, bộ vũ khí, phạt kháng, mục tiêu địch và trạng thái buff. Lưu cấu hình cùng kết quả tham chiếu từ giao diện PoB đúng phiên bản.

1. Đo bộ gốc A, đổi quiver thành B, trở về A, đổi nhẫn trái và phải riêng, rồi thử một bộ thiếu thuộc tính. Chạy lại bằng tiến trình mới để phát hiện cache sai. Kiểm tra thêm một item từ Ctrl+C thay vì chỉ dùng item đã có trong XML.
2. So trực tiếp với PoB. Ngưỡng đề xuất cho DPS và EHP là sai lệch tối đa 0,5% trên số liệu chưa làm tròn. Life, kháng và yêu cầu phải khớp theo độ chính xác hiển thị. Với mốc 0 phải xác nhận đúng 0. Thiếu số liệu, bỏ sót mod có ảnh hưởng hoặc chọn sai skill đều chưa đạt.
3. Chạy 100 lượt thay, ghi trung vị, p95, số lỗi và mức dùng bộ nhớ. Chọn ngân sách tìm kiếm từ kết quả đo. Thử hủy giữa chừng và ép worker hết thời gian. Xác nhận hash file gốc không đổi, không phát sinh snapshot thử trong lịch sử.
4. Nếu chưa đạt, không bật xếp hạng tự động. Giao bản so mod và phương án thủ công ở bước 06. Chỉ tiếp tục 07 khi chạy lại được phép thử đạt trên phiên bản được hỗ trợ.

## Bộ kiểm thử bắt buộc theo thiết kế

| Tệp dự kiến | Trường hợp cần bao phủ |
|---|---|
| tests/test_itemtext.py | Normal, Magic, Rare, Unique, rune, corrupted, unidentified, dòng nhiều ngôn ngữ chưa hỗ trợ, CRLF, item level khác required level, văn bản ngoài game. |
| tests/test_stash.py | Hai món giống hệt nhưng có thật, copy lại cùng món, craft lại, trùng với đồ đang mặc, chuyển tab, khác league, rollback khi lỗi giữa lô, dọn snapshot vẫn còn kho. |
| tests/test_clipboard_win.py | Nguồn sự kiện giả lập, bỏ nội dung trước lúc bật, app khác ở foreground, clipboard bị khóa, số thứ tự nhảy, quá kích thước, dừng và đóng app. Kiểm tra chuỗi ngoài game không nằm trong DB hoặc log. |
| tests/test_evaluator.py | Worker giả cho CI, chạy đối chiếu PoB thật riêng trên Windows. Bao gồm A → B → A, sai skill, thiếu engine, đổi phiên bản, timeout và phạt kháng campaign. |
| tests/test_optimizer.py | Hai nhẫn không dùng lại một ID, món A mất Dex được B bù, món khóa, vi phạm ngưỡng, không có nâng cấp, hòa điểm, DPS gốc bằng 0, so kết quả với duyệt hết độc lập. |
| tests/test_desktop.py và tests/test_stash_mcp.py | Dữ liệu giống nhau qua hai giao diện, phân trang, raw ẩn mặc định, thay kho trong khi tính, hủy từ giao diện khác, worker chết, chế độ không có PoB. |

## Nghiệm thu mỗi bản phát hành

- Dùng POE2C_HOME trỏ đến thư mục thử riêng và thư mục Builds mẫu. Chạy `uv run pytest -q`. Trước khi đóng gói Windows, chạy `.\build.ps1 -Test`. Kiểm tra cả bản đóng gói trên máy có và không có PoB.
- **Kho đồ, sau 05**. Từ DB trống, dán một món, quét thêm hai món, xử lý trùng, dừng, mở lại, lọc theo tab và hỏi MCP. So kết quả với danh sách đã xác nhận. Không có tiến trình quét sau khi thoát.
- **Tối ưu, sau 07**. Chọn Ice Shot, khóa cung, đặt ngưỡng máu và kháng, thử bộ cần thay hai món. Đối chiếu phương án đầu trong PoB. Thay một món trong kho và kiểm tra kết quả cũ được đánh dấu. Hủy lần chạy khác mà không mất kết quả đã hoàn tất.
- **So build, sau 08**. So hai cấu hình cùng cấp với cùng dữ liệu kho. Thay tình trạng buff hoặc bỏ một gem bắt buộc để kiểm tra cảnh báo. Không quảng bá build thắng khi khác điều kiện hoặc thiếu dữ liệu.

Nếu bản mới gặp lỗi, tắt riêng scanner hoặc worker, giữ chức năng đọc kho. Sao lưu DB bằng SQLite backup trước migration trên dữ liệu thật. Không xóa bảng để hạ phiên bản. Không đưa XML cá nhân hoặc bản cài PoB vào Git.
