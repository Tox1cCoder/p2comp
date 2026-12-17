# Theo dõi chiến dịch và tối ưu đội hình PoE 2

Cập nhật 17/12/2026 · [Kế hoạch](campaign-battlefield-plan.md) · [Prompt](campaign-battlefield-prompt.md) · [Dữ liệu mẫu](battlefield-observations.json)

## Phạm vi triển khai

Tiến độ và đồng bộ quest reward với PoB đã có. [Kế hoạch hiện hành](campaign-battlefield-plan.md) quy định phạm vi bản đầu của Battle Optimizer. Chọn Act và trận, tìm chủng quân, nhập số lượng riêng cho Your Army và Reserve Troops, lưu theo nhân vật và league, rồi đề xuất đổi nhóm trước khi đặt quân. PoB 0.26.0 và mẫu API đã kiểm tra chưa có dữ liệu quân sở hữu. Có thể bổ sung nhập tự động khi tìm được nguồn chứa loại và số lượng quân thực tế.

Phần dưới mô tả cả thiết kế dài hạn. Nhập ảnh, xếp vị trí, tính phối hợp, Atlas và tuyển quân thuộc các đợt sau.

## Hai câu hỏi chính

1. Trước khi sang Act tiếp theo, còn boss, nhiệm vụ, phần thưởng hoặc trận Conquerors nào đáng quay lại kiểm tra?
2. Với trận đang xem và toàn bộ quân có sẵn, nên đổi những nhóm nào từ Reserve, đặt từng nhóm ở đâu và vì sao?

Giữ ứng dụng Windows hiện có, SQLite WAL, pywebview và MCP. Không phụ thuộc engine tính đồ PoB. Dữ liệu do người chơi nhập hoặc chọn trên máy. Không điều khiển game.

## Đọc bốn ảnh mẫu

| Ảnh | Điều nhìn thấy | Hệ quả cho thiết kế |
|---|---|---|
| A · Battlefield nền tối | Khay 578, đã đặt 0, địch 719. Tổng 91 quân trong khay. Nhãn 2 trên cùng có chân dung bị che. | Giữ số lượng dù chưa nhận dạng được loại. Chênh Power khay và địch là −141. |
| B · Battlefield nền sáng | Khay 789, đã đặt 0, địch 532. Tổng 125 quân trong khay. | Chênh +257. Độ tương phản đường viền khác ảnh A. |
| C · Your Army / Reserve Troops | Power 1.262. Tám nhóm đang chọn gồm 145 quân. Mười lăm nhóm dự bị nhìn thấy gồm 235 quân. | Tổng nhìn thấy 380 quân. Không cộng Power của Reserve vào 1.262. Không suy ra giới hạn kho từ số thẻ nhìn thấy. |
| D · Azak Shaman | 19 × 7 = 133 Power, Cost hiển thị 100. Hỗ trợ phép lửa cho đồng minh cận chiến liền kề. | Chân dung và số lượng khớp ô I-1 của C. Đề xuất liên kết để người chơi xác nhận. Không suy ra bán kính, hệ số buff hay giá cả nhóm. |

Hai ảnh A và B cho thấy cùng bố cục khay nhưng số lượng khác nhau. C có đội hình khác cả hai. Không có bằng chứng về thứ tự thời gian. Tách thành ba bản ghi. Chỉ số chênh Power không phải xác suất thắng hay điều kiện bắt đầu trận. Hai ảnh đều có nút Start Battle mờ khi chưa đặt quân.

## Luồng Tiến độ

Chọn nhân vật, league và phiên bản game → chọn Client.txt hoặc tìm từ thư mục cài game → xem trước các phiên → xác nhận phiên thuộc nhân vật nào → đối chiếu danh mục từng Act. Cho lọc Boss, Quest, Thưởng vĩnh viễn, Trận đánh và nội dung tùy chọn. Mỗi hàng có nguồn, lần thấy gần nhất, bước tiếp theo và nút sửa hoặc hoàn tác.

Ví dụ log trên máy có `Generating level 44 area "G3_town"` và mã `Conquerors_FaridunGates`. Chỉ ghi nhận game tạo khu vực. Level 44 là cấp khu vực. Không suy ra cấp nhân vật, thắng trận hoặc nhận thưởng. Tám mã Conquerors riêng biệt đã quan sát là mẫu kiểm thử cục bộ, không dùng làm tổng số trận.

| Bằng chứng | Hiển thị |
|---|---|
| Thiếu log, chưa rõ nhân vật hoặc thiếu danh mục | Chưa rõ |
| Có sự kiện tạo khu vực khớp | Đã thấy khu vực · cần xác nhận |
| Ảnh màn hình kết quả hoặc người chơi xác nhận | Đã thắng, đã thua hoặc đã hoàn thành theo đúng nội dung xác nhận |
| Đã hoàn thành nhưng chưa có bằng chứng nhận thưởng | Kiểm tra phần thưởng |
| Có bằng chứng chưa xong, đã qua mốc liên quan và đủ điều kiện | Còn thiếu |
| Chưa đủ điều kiện đã biết | Chưa mở |

Tách trạng thái lần thử, hoàn thành mục tiêu và nhận thưởng. Thua khi chơi lại không xóa chiến thắng cũ. Khi bằng chứng xung đột, đưa vào danh sách cần xác nhận. Tính tỷ lệ trên mục tiêu bắt buộc đã xác định trong danh mục đầy đủ của phiên bản. Khi thiếu danh mục chỉ báo số đã xác nhận và số chưa rõ. Mỗi mục có ID ổn định, Act, loại, điều kiện, nhánh loại trừ, phần thưởng, mã vùng, nguồn và phiên bản. Ưu tiên thưởng vĩnh viễn còn thiếu, tiếp theo là mở khóa quân và mục tiêu tùy chọn. Không gán thưởng chỉ dựa vào tổng chỉ số PoB.

Đọc log theo byte offset, lưu phần dòng chưa hoàn tất bằng cách chưa tăng offset qua dòng đó. Ghi sự kiện và offset cùng giao dịch. Nhận biết thay file và cắt ngắn bằng định danh file, kích thước và dấu vân tay đoạn trước offset. Chỉ lưu trường sự kiện hợp lệ, bỏ chat và seed. Lưu thời gian gốc và múi giờ nếu xác minh được. Cho nhập lại log mà không nhân đôi sự kiện. Không ghép các phiên chưa rõ chủ nhân vào nhân vật mặc định.

## Luồng Quân đội và Battlefield khi có nhập ảnh

1. **Quân đội** nhận ảnh C bằng dán hoặc chọn file. Hiện hai bảng Your Army và Reserve Troops. Đánh số hàng/cột như ảnh, ví dụ I-1 và R3-2. Bấm thẻ để sửa số, tên, cấp, vai trò hoặc liên kết tooltip. Có thể nhập tay toàn bộ khi OCR chưa sẵn sàng.
2. **Thư viện quân** nhận ảnh D. Lưu riêng chân dung thẻ, chân dung tròn của địch và tooltip theo loại, biến thể và phiên bản. Hiển thị khớp dự kiến, không tự gán loại theo màu nền. Chưa biết vai trò thì để trống. Dùng kiểm tra số lượng × Power đơn vị để phát hiện lỗi OCR khi cả ba số có mặt.
3. **Trận đánh** nhận ảnh A hoặc B. Tìm theo tiêu đề, khay góc dưới trái và thanh Power. Tách nhãn số khỏi chân dung. Lưu đa giác ô nghiêng dưới dạng tọa độ chuẩn hóa theo ảnh. Cho vẽ, kéo, xóa và đánh dấu ô bị che. Hai hàng I/II trong khay không chứng minh vị trí trước/sau trên sân. Không ép sân thành lưới cố định.
4. **Đối chiếu** so loại, số lượng, Power và quân đã đặt. Với sân trống, khay phải khớp đội hình của bản ghi kho trước khi tự liên kết. Với sân đã đặt quân, chỉ cộng quân trên sân và trong khay nếu đã xác minh cách game trừ số lượng. Nếu có lệch, cho cập nhật kho, chọn bản khác hoặc xem giả lập có nhãn riêng. Không tự chuyển Reserve giữa các lần chụp. Giữ kết quả theo phiên bản dữ liệu.
5. **Đề xuất** hiển thị sơ đồ trên chính ảnh người chơi hoặc bản vẽ ô tương ứng. Mỗi ô có mã, ảnh thẻ, số lượng, nguồn và lý do. Bên cạnh là danh sách lấy từ Reserve, trả về Reserve, giữ nguyên, Power đã biết, phần chưa tính và cảnh báo. Cho khóa nhóm, khóa ô, giữ tối thiểu một số quân dự bị, rồi tính lại. Chỉ cập nhật quân thực tế sau khi người chơi xác nhận.

## Thuật toán xếp quân sau khi có sơ đồ

Tách bài toán chọn nhóm và đặt nhóm. Tạo đồ thị ô từ đa giác đã duyệt, quan hệ liền kề được xác nhận và hướng về phía địch do người chơi kiểm tra. Khoảng cách trên ảnh chỉ gợi ý quan hệ. Không giả định ô chéo được buff. Các quy tắc về số ô tối đa, tách nhóm, trang bị đặc biệt, loại nhiệm vụ và ngưỡng Power cần bằng chứng riêng. Mặc định bảo thủ giữ nguyên từng nhóm, không tự tách.

1. Tập ứng viên gồm cả Your Army và Reserve trong cùng bản ghi. Mỗi nhóm có ID riêng. Kiểm tra số lượng, ô hợp lệ, nhóm khóa, chi phí nếu biết và mức dự phòng. Một nhóm không được xuất hiện hai lần. Ghi lý do nếu vô nghiệm.
2. Sinh đội hình hiện tại làm mốc. Thử đổi nhóm và vị trí cùng nhau để không bỏ sót cặp hỗ trợ. Ví dụ khi đã xác nhận hai ô cạnh nhau và một nhóm melee, thử đặt Azak Shaman cạnh nhóm đó. Đếm số nhóm melee khác nhau được hỗ trợ, chưa cộng Power hoặc DPS cho hiệu ứng chưa biết. Không tự cộng dồn buff.
3. Chế độ **Power** tối đa hóa tổng Power đã xác minh khi đủ dữ liệu. **Phối hợp** ưu tiên số quan hệ hỗ trợ và khắc chế đã xác minh, rồi Power và ít lần đổi. **Giữ quân** áp dụng mức dự phòng trước khi tính. Dữ liệu thiếu phải ghi rõ phạm vi so sánh. Không mặc định nhóm chưa rõ yếu hơn nhóm đã biết. Nếu thiếu quy tắc bắt buộc, chỉ xuất phương án nháp kèm việc cần xác nhận.
4. Duyệt hết với bài toán nhỏ. Với bài toán lớn, giới hạn thời gian và số trạng thái, giữ nhiều ứng viên khác nhau ở mỗi bước, thử đổi cặp và hoán vị ô. So với bộ giải vét cạn trên mẫu nhỏ. Kết quả ghi số phương án đã xét, phạm vi, lý do dừng, nguồn quy tắc và chênh lệch so với mốc. Không công bố tỷ lệ thắng hoặc số quân chết dự kiến.

## Lưu trữ và tích hợp

- Dùng lại `campaign.get_scope`, `campaign_db.ensure`, danh mục campaign và lịch sử hiện có. Tạo bảng riêng cho Battlefield bằng `battlefield_db.ensure` với khóa phiên bản `meta.battlefield_schema_version`. Giữ nguyên phiên bản schema của các tính năng khác.
- Bản quân và trận có ID riêng, patch, thời điểm nhập, thời điểm quan sát nếu biết, revision, nguồn và trạng thái xác nhận. Cho phép lưu nháp trước khi liên kết. Đổi dữ liệu hoặc quy tắc làm kết quả cũ hết hiệu lực.
- Mỗi trường trích xuất có giá trị, nguồn, vùng ảnh, độ tin cậy nếu có và cờ đã sửa. Mặc định chỉ lưu dữ liệu cấu trúc và hash. Cho phép lưu ảnh cục bộ theo lựa chọn, xóa độc lập. Không gửi ảnh hoặc log ra dịch vụ ngoài. Không chạy OCR trên luồng giao diện.
- Desktop và MCP dùng chung service. Bản đầu bổ sung `get_army`, `get_battlefield` và `recommend_army_changes`. Trả dữ liệu thiếu, nguồn, revision và cảnh báo. Mở rộng công cụ phân tích vị trí khi đã có sơ đồ.
