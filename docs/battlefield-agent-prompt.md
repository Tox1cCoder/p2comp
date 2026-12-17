# Prompt triển khai Battle Optimizer

Dán toàn bộ khối bên dưới cho coding agent. [Kế hoạch và danh sách trận](campaign-battlefield-plan.md) · [Mẫu A–D](battlefield-observations.json)

```text
Triển khai Battle Optimizer cho campaign PoE 2 trong repo p2comp hiện tại. Viết code, test, kiểm tra bản đóng gói và báo cáo bằng tiếng Việt. UI tiếng Việt, giữ tên quân và trận tiếng Anh. Đọc AGENTS.md nếu có, README, docs/campaign-battlefield-plan.md bản 17/12/2026 và docs/battlefield-observations.json. Chỉ làm bước 1–5 của bản đầu. Nếu gặp tài liệu cũ thì ưu tiên phạm vi dưới đây.

Kiểm tra git status và code hiện tại, giữ thay đổi đang có. Dùng bản đã có Tiến độ và đồng bộ quest reward PoB (88be83e hoặc mới hơn có cùng tính năng). Tận dụng campaign.get_scope, danh mục campaign_data/catalog-1.0.json và lịch sử hiện có. Không làm lại tracker. Không reset, commit hay push.

1. Tab Trận đánh cho chọn Act → trận và tìm theo tên. Đối chiếu https://poe2db.tw/us/Conquerors_of_Wraeclast_league với ID trong catalog. Có 22 trận dùng quân theo Act 1–5 (5/5/4/4/4), loại 5 quest Blood Basin khỏi bộ chọn, giữ trong Tiến độ. Có Trận khác cho mọi Act. Đóng gói danh mục trận và loại quân có nguồn, phiên bản, dùng offline. Power trong DB chỉ là tham khảo.

2. PoB 0.26.0 và API nhân vật đã kiểm tra chưa có dữ liệu quân sở hữu. Không sửa PoB khi thiếu nguồn thật. Làm hai bảng Your Army và Reserve Troops cho tìm chọn loại/biến thể, nhập số lượng, chỉnh Power, thêm loại tùy chỉnh, khóa và chuyển từng nhóm. Tự tính số lượng × Power đơn vị khi đủ dữ liệu. Lưu theo nhân vật và league, mở lại sửa nhanh sau trận, giữ ID riêng cho thẻ trùng loại và revision. Không tự coi quân mở khóa là quân đang có.

3. Chỉ đề xuất trước khi đặt quân. Xác nhận đúng lần chuẩn bị, sức chứa, ngưỡng Attack, Supplies cần/có và yêu cầu Siege Weapon. Tách Power yêu cầu, địch, khay và đã đặt. Thiếu dữ liệu bắt buộc thì nêu rõ cần xác nhận gì. Không ghép A/B/C trong JSON. A có 91 quân, B 125, C có 145 active và 235 Reserve nhìn thấy. D chỉ gợi ý ghép với C.

4. Xét cả hai ngăn, giữ nguyên từng nhóm, bảo toàn quân, tôn trọng khóa và số quân dự phòng tối thiểu theo loại. Trong các đội đủ điều kiện, ưu tiên ít thẻ đổi ngăn nhất, tiếp theo Power đã xác minh cao hơn, cuối cùng ID ổn định. Hiện giữ/lấy/trả, số lượng, Power trước/sau, Reserve còn lại và lý do. Không ghi đè quân thật khi tính. Có giới hạn tìm kiếm, hủy và báo kết quả cũ. Thiếu dữ liệu hoặc tìm chưa hết thì không khẳng định tối ưu hay vô nghiệm toàn kho.

5. Dùng chung service cho desktop và MCP get_army, get_battlefield, recommend_army_changes. Kiểm tra bằng liệt kê độc lập trên mẫu nhỏ. Ca bắt buộc gồm 2 ô, A=50 và B=40 đang dùng, C=70 và D=65 dự bị, khóa A, ngưỡng 120, địch 150, đủ Supplies, sân trống, không cần Siege. Phải đổi B lấy C đạt 120. Hạ ngưỡng xuống 90 thì giữ nguyên.

Dùng DB tạm, chạy uv run --no-sync pytest -q -rs trước/sau và .\build.ps1 -Test -OutputDirectory <thư-mục-tạm-riêng> trên Windows với LOCALAPPDATA và POE2C_HOME tạm cho build. Cập nhật README, báo kết quả thật, phần chưa kiểm chứng và cách dùng. Để OCR, xếp ô, Atlas và tuyển quân cho đợt sau. Không điều khiển game hay đưa dữ liệu cá nhân vào Git.
```
