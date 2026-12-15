# Kế hoạch triển khai Tiến độ và Battlefield

[Thiết kế](campaign-battlefield-design.md) · [Mẫu số liệu](battlefield-observations.json) · [Prompt](campaign-battlefield-prompt.md)

## Các bước có thể nghiệm thu riêng

| Bước | Thay đổi | Kiểm tra trước khi chuyển bước |
|---|---|---|
| 01 · Chuẩn bị | Đọc thay đổi đang có, ghi baseline pytest, tạo DB tạm và mẫu log ẩn danh. Thêm bảng bằng db.SCHEMA, migration nếu cần. | Mở lại DB cũ hai lần. Dữ liệu guide, stash nếu có và snapshot không đổi. |
| 02 · Đọc tiến độ | Thêm campaign_log.py, campaign.py, danh mục có phiên bản và nguồn. Tách log theo phiên, cho gán nhân vật. | Đọc log lần hai không tăng số sự kiện. File bị thay, dòng bị cắt đôi và nhiều nhân vật đều có test. Một sự kiện tạo vùng không hoàn tất boss. |
| 03 · Tab Tiến độ | Nối desktop.Api, ui/index.html, app.js, style.css và MCP. Thêm bộ lọc theo Act, nguồn bằng chứng, sửa, hoàn tác và danh sách cần kiểm tra. | Phân biệt đã thắng, đã nhận thưởng, đã thấy vùng và chưa rõ. Danh mục một phần không hiện phần trăm toàn chiến dịch. |
| 04 · Nhập quân thủ công | Thêm army.py, battlefield.py và hai màn Quân đội, Trận đánh. Nhập thẻ, tooltip, địch, ô và cạnh. Kiểm tra liên kết giữa các ảnh. | Nhập được A–D từ JSON mẫu qua bộ chuyển đổi trong test. Không ghép A hoặc B với C. Cho sửa và tính lại. |
| 05 · Bộ giải | Thêm formation.py. Viết bộ giải vét cạn cho mẫu nhỏ trước, sau đó thêm giới hạn tìm kiếm, hủy và giải thích. | Mẫu có nhóm dự bị tốt hơn phải tìm được phương án đổi. Phương án luôn bảo toàn quân, khóa và mức dự phòng. |
| 06 · Đọc ảnh | Thử OCR số cục bộ và đối chiếu chân dung. Tách bộ nhận dạng theo từng màn hình. Đo độ chính xác trên ảnh thật trước khi tự điền. | Khi ảnh thiếu, nền thay đổi hoặc cắt mất thẻ, cho sửa từng ô. Không có OCR vẫn nhập tay và dùng bộ giải được. |
| 07 · Hoàn thiện | Nối các công cụ MCP còn lại, giao diện sơ đồ, trạng thái đang tính, hủy và dữ liệu cũ. Cập nhật README, hướng dẫn và đóng gói. | Chạy test tích hợp desktop/MCP, pytest toàn bộ và build.ps1 -Test trên Windows với dữ liệu thử. |

## Ca nghiệm thu dùng bốn ảnh

| Mẫu | Kết quả cần có |
|---|---|
| A | Khay gồm 89 quân. Power 578, 0 và 719 ở ba vị trí riêng. Nhãn 2 được giữ dù chân dung bị che. |
| B | Khay gồm 125 quân. Power 789, 0 và 532. Không ghi đè A. |
| C | 8 nhóm gồm 145 quân. Reserve có 15 nhóm nhìn thấy gồm 235 quân. Ô cuối trống. Tổng 380 quân nhìn thấy. Power 1.262 gắn với Your Army. |
| D | Đọc Azak Shaman, 19, 7, 133 và 100. Thử đổi 133 thành 138 để kiểm tra cảnh báo. Chưa áp hệ số buff. |
| A hoặc B cùng C | Trả trạng thái cần đối chiếu. Không đưa quân C vào đề xuất thực cho A hoặc B khi chưa có bằng chứng cùng phiên. |

JSON chỉ kiểm tra logic sau nhận dạng. Để nghiệm thu OCR cần file ảnh gốc người chơi cung cấp riêng. Ghi tỷ lệ đúng từng trường, số ô bị bỏ sót và số lần nhận nhầm. Tách ảnh dùng để chỉnh thuật toán và ảnh kiểm tra. Không đưa ảnh riêng vào Git.

## Các ca kiểm thử bổ sung

- Nhật ký có chat trông giống sự kiện, khu vực lặp lại, thiếu thời gian hoặc múi giờ, log rỗng, file đổi trong khi đọc. Không lưu nội dung chat.
- Hai nhánh quest loại trừ nhau, cùng boss có nhiều lần thử, nhận thưởng sau khi thắng, sửa nhầm rồi hoàn tác. Kiểm tra không gắn nhầm nhân vật.
- Tạo bộ mẫu tổng hợp cùng phiên gồm ba ô, cạnh 1–2 và 2–3, hai nhóm melee và một Azak Shaman dự bị. Khi ưu tiên phối hợp và không có buff khác, đặt Shaman ở giữa hỗ trợ hai nhóm. Khóa ô giữa cho melee thì chỉ còn một nhóm nhận hỗ trợ từ Shaman ở đầu. Khi chưa xác định cạnh, không tính buff.
- Hai nhóm cùng chân dung nhưng khác số lượng, nhóm hết quân, Power chưa rõ, kho dự bị thiếu, không đủ ô, ràng buộc xung đột, hủy giữa chừng. Đổi revision khi đang tính phải đánh dấu kết quả cũ.
- MCP và desktop trả cùng ID, số lượng và lý do cho cùng đầu vào. Kiểm tra bản đóng gói khi thiếu thư viện nhận diện ảnh.

## Mốc bàn giao

Sau 03 có thể dùng checklist cùng bằng chứng log. Sau 05 có thể nhập tay để tối ưu cả Reserve. Sau 07 chỉ bật tự nhận dạng cho trường đã kiểm chứng. Ghi kết quả kiểm thử, phạm vi danh mục và giới hạn thực tế vào docs/campaign-battlefield-progress.md trong quá trình triển khai.
