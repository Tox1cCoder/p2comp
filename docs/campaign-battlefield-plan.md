# Battle Optimizer cho campaign PoE 2

Cập nhật 17/12/2026 · [Prompt triển khai](battlefield-agent-prompt.md) · [Thiết kế dài hạn](campaign-battlefield-design.md) · [Mẫu A–D](battlefield-observations.json)

**Mục tiêu bản đầu** — Chọn Act và trận, khai báo từng thẻ Your Army và Reserve Troops một lần, cập nhật số còn lại sau trận, xem cần đổi nhóm nào để đạt điều kiện Attack với ít thay đổi nhất. Chỉ tư vấn trước khi đặt quân. Người chơi tự thao tác trong game.

Tiến độ và đồng bộ quest reward PoB đã có tại `88be83e`. Dùng lại nhân vật, league, danh mục và lịch sử. Giữ nguyên xử lý log, quest reward và bộ tối ưu trang bị. Chỉ triển khai các bước 1–5 trong đợt này.

## Tiến độ triển khai

**17/12/2026 · Bước 1–5 đã xong** trên nhánh `feature/battle-optimizer`. Chi tiết, các ca kiểm thử và giới hạn ở [battlefield-progress.md](battlefield-progress.md).

| Hạng mục | Trạng thái |
|---|---|
| Danh mục | `campaign_data/battlefield-1.0.json`: 22 trận (5/5/4/4/4), 77 loại quân từ PoE2DB, kiểm tra 17/12/2026, dùng offline. Tạo lại bằng `tools/make_battlefield_catalog.py`. |
| Code | `battlefield_db.py`, `army.py`, `formation.py`, `battlefield.py`, `battlefield_mcp.py`, `ui/battlefield.js`, `ui/battlefield.css`, tab **Trận đánh**, nút *Chuẩn bị trận* trong Tiến độ. |
| MCP | `get_army`, `get_battlefield`, `recommend_army_changes` (chỉ đọc, dùng chung service với desktop). |
| Kiểm thử | Trước: 390 passed. Sau: 511 passed, 0 skipped. `build.ps1 -Test` với thư mục tạm: ok, `js_errors: []`. `poe2c.exe mcp` đóng gói trả đúng ca bắt buộc khi không có PoB. |
| Chưa kiểm chứng | Cách game tính ngưỡng Attack, Supplies và số ô trên dữ liệu thật. Hai nguồn MetaRoad và Ninth Sky chưa được tải lại (`verified: null`). |
| Đợt sau | Xếp vị trí, nhập từ ảnh, Atlas và tuyển quân (mục cuối tài liệu). |

## Nguồn quân và trận

**Quân sở hữu.** PoB 0.26.0 gọi API nhân vật trong `POB/Classes/PoEAPI.lua`. [Schema Character của GGG](https://www.pathofexile.com/developer/docs/reference), phản hồi nhân vật và XML kiểm tra trên máy chưa có danh sách Your Army hoặc Reserve kèm số lượng. Dùng bộ chọn thủ công ngay. Nếu phiên bản sau có nguồn thật, kiểm tra riêng từng ngăn, loại, biến thể, số lượng và độ đầy đủ trước khi thêm chức năng nhập có xem trước. Không xóa quân cũ vì nguồn thiếu trường. Không đọc token hay phụ thuộc thư mục PoB.

**Dữ liệu tham khảo.** [PoE2DB, mục Troops và Missions](https://poe2db.tw/us/Conquerors_of_Wraeclast_league) có tên quân, Power, Supply và thành phần địch. Dùng danh mục quân có nguồn, phiên bản và biến thể để tìm nhanh. Quân có trong DB, được mở khóa hay xuất hiện bên địch đều chưa chứng minh người chơi có quân đó.

**Phạm vi đã đối chiếu.** Bảng dưới khớp [danh mục trong repo](../src/poe2c/campaign_data/catalog-1.0.json), PoE2DB và [danh sách trận theo Act](https://metaroad.gg/poe2/walkthroughs/poe2-conquerors-of-wraeclast-league-guide). Có 22 trận có tên trong dữ liệu 1.0, chia 5 / 5 / 4 / 4 / 4. [9SKY](https://ninthskygames.com/en/poe2/guides/conquerors-of-wraeclast-army-battles-guide) ghi nhận chênh lệch với con số 23 trong giới thiệu. Chưa xác minh thêm trận Act 6. Để mục “Trận khác” cho mọi Act và tránh báo đã đủ 100%.

| Act | Trận | ID trong Tiến độ | Supply (DB) | Power (DB) |
|---|---|---|---:|---:|
| 1 | Corrupted Hamlet | `a1.conquerors.corrupted_hamlet` | 35 | 80 |
| 1 | Crimson Cemetery | `a1.conquerors.crimson_cemetery` | 40 | 81 |
| 1 | Forest Outpost | `a1.conquerors.forest_outpost` | 10 | 42 |
| 1 | Ogham Prison | `a1.conquerors.ogham_prison` | 75 | 220 |
| 1 | Threatened Village | `a1.conquerors.threatened_village` | 55 | 114 |
| 2 | Arid Reservoir | `a2.conquerors.arid_reservoir` | 200 | 395 |
| 2 | Bandit Caravan | `a2.conquerors.bandit_caravan` | 100 | 157 |
| 2 | Fortified Gate | `a2.conquerors.fortified_gate` | 125 | 261 |
| 2 | Sacred Temple | `a2.conquerors.sacred_temple` | 150 | 306 |
| 2 | Serpent Clan Stronghold | `a2.conquerors.serpent_clan_stronghold` | 125 | 288 |
| 3 | Azak Village | `a3.conquerors.azak_village` | 275 | 402 |
| 3 | Foreboding Village | `a3.conquerors.foreboding_village` | 375 | 549 |
| 3 | Imperilled Encampment | `a3.conquerors.imperilled_encampment` | 225 | 340 |
| 3 | Menacing Ritual Site | `a3.conquerors.menacing_ritual_site` | 325 | 412 |
| 4 | Embattled Tribe | `a4.conquerors.embattled_tribe` | 375 | 761 |
| 4 | Kinfolk Bestiary | `a4.conquerors.kinfolk_bestiary` | 375 | 769 |
| 4 | Lost Men Ritual Site | `a4.conquerors.lost_men_ritual_site` | 375 | 725 |
| 4 | Raider Village | `a4.conquerors.raider_village` | 475 | 801 |
| 5 | Enslavement Quarry | `a5.conquerors.enslavement_quarry` | 500 | 789 |
| 5 | Garrisoned Estate | `a5.conquerors.garrisoned_estate` | 600 | 873 |
| 5 | Heretical Temple | `a5.conquerors.heretical_temple` | 650 | 1231 |
| 5 | Twilight Watchtower | `a5.conquerors.twilight_watchtower` | 550 | 932 |

**Ý nghĩa số liệu.** Giữ nhãn gốc `catalog_supply` và `catalog_power`. [9SKY](https://ninthskygames.com/en/poe2/guides/conquerors-of-wraeclast-army-battles-guide) gọi cột Power là sức mạnh địch, trong khi [PoExile](https://poexile.com/factions/guide/your-army/) mô tả hai số riêng trên popup. Cho xem gợi ý và xác nhận từng trường từ game. Không tự điền Power của DB vào ngưỡng Attack hoặc Power địch. Dữ liệu người chơi xác nhận có ưu tiên trong lần đánh đó.

## Bước 1 · Danh mục và chọn trận

- [x] Thêm dữ liệu có phiên bản dưới `src/poe2c/campaign_data/` và đọc trong `battlefield.py`. Lưu chỉ số tham khảo theo ID ở bảng trên. Lấy tên, Act, area ID và tiến độ từ dữ liệu campaign. Ghi nguồn và ngày kiểm tra. Đóng gói danh mục quân tìm kiếm được, gồm tên tiếng Anh, khóa biến thể và Power đơn vị khi xác minh được. Dùng offline.
- [x] Cho chọn Act → trận, tìm theo tên và mở từ Tiến độ với đúng nhân vật. Cho chọn lại trận đã thắng. Mục tùy chỉnh không ghi vào lịch sử campaign. Không tự đánh dấu thắng từ log tạo vùng hay thao tác tính.
- [x] Kiểm tra đủ 22 ID duy nhất, phân bố theo bảng. Loại khỏi bộ chọn năm quest Blood Basin gồm Forged in Blood, What Lies Sealed, Blood Among the Filth, Blood Behind Bars và Blood Beneath the Tombs. Giữ nguyên cả năm trong Tiến độ. Kiểm tra đổi Act, Act trống và trận tùy chỉnh.

## Bước 2 · Nhập và lưu quân

- [x] Trong `army.py` và `battlefield_db.py`, dùng scope từ `campaign.get_scope`, hiển thị nhân vật và league trước khi lưu. Theo mẫu `campaign_db.ensure` với khóa `meta.battlefield_schema_version` riêng. Kiểm tra mở DB cũ hai lần, tách nhân vật và league, giữ nguyên stash và Tiến độ.
- [x] Tab **Trận đánh** có hai bảng **Your Army** và **Reserve Troops**. Mỗi dòng cho tìm loại quân, chọn biến thể, nhập số nguyên dương, chỉnh Power, khóa, chuyển ngăn hoặc xóa. Có tên tùy chỉnh khi thiếu loại. Thêm nhanh nhiều dòng bằng bàn phím. Cho mở bản gần nhất đúng scope, sửa số lượng và lưu bản mới. Phân biệt nhóm trống, chưa rõ và số đã nhập.
- [x] Lưu ID bản quân, patch, revision, thời điểm nhập, thời điểm quan sát nếu biết, nguồn, trạng thái xác nhận, `reserve_complete` và sức chứa đã xác nhận. Mỗi thẻ có `stack_id` riêng, `troop_key`, ngăn, số lượng, Power đơn vị và/hoặc Power nhóm. Tách hai thẻ trùng loại. Đổi số lượng phải tính lại hoặc bỏ xác nhận Power cũ. Cảnh báo nếu phép nhân lệch tooltip. Tách tổng từng ngăn, ghi rõ phần thiếu.

## Bước 3 · Điều kiện trước khi đặt quân

- [x] Trong `battlefield.py`, liên kết bản trận với bản quân sau xác nhận cùng scope và cùng lần chuẩn bị. Lưu ID, revision, `required_power`, `enemy_power`, `tray_power`, `deployed_power`, `supplies_required`, `supplies_available`, `requires_siege` và `siege_ready` riêng. Cho xác nhận sân trống bằng tay. Dùng null cho dữ liệu chưa biết.
- [x] Kiểm tra số thẻ, loại, số lượng và Power nếu có nguồn thứ hai. Tổng Power bằng nhau chưa đủ để ghép. Khi sân đã có quân, chưa rõ trạng thái sân hoặc dữ liệu mâu thuẫn, trả nháp kèm cách đối chiếu. Không cộng trùng quân. Enemy Power chỉ để so sánh.
- [x] Phân biệt `ready` khi phương án đã thỏa điều kiện đã xác nhận, `draft` khi còn thiếu bằng chứng và `blocked` khi chứng minh được trở ngại như thiếu Supplies hoặc bắt buộc Siege Weapon nhưng chưa có. Nêu trường cần bổ sung. “Đủ điều kiện Attack” không đảm bảo thắng.

## Bước 4 · Tìm phương án đổi nhóm

- [x] Viết hàm thuần trong `formation.py`. Xét đội hiện tại trước, rồi chọn các tập nhóm nguyên từ cả hai ngăn. Không tách, gộp hay nhân đôi. Tôn trọng sức chứa, khóa từng nhóm ở ngăn hiện tại và số quân tối thiểu giữ trong Reserve theo loại và biến thể. Bảo toàn từng thẻ và số quân.
- [x] Lọc theo ngưỡng Power bắt buộc và ràng buộc. Xếp tăng dần theo `(len(old_active ^ new_active), -verified_power, tuple(sorted(new_active)))` với tập ID. Một lần thay nhóm làm đổi ngăn hai thẻ. Giữ nguyên nếu đã đủ. Power chưa biết không được tính là 0. Tách kết luận đủ điều kiện của phương án khỏi mức bao phủ tìm kiếm.
- [x] Vét cạn mẫu nhỏ, kiểm tra độc lập bằng liệt kê tổ hợp. Với kho lớn, giới hạn số trạng thái, cho hủy, tránh chặn UI, báo số đã xét và lý do dừng. Thiếu Reserve, thiếu Power hoặc hết ngân sách tìm kiếm thì giới hạn kết luận trong phần đã kiểm tra. Không kết luận vô nghiệm toàn kho hay tối ưu tuyệt đối khi chưa chứng minh.
- [x] Trả các nhóm giữ, lấy ra và trả về kèm số lượng, Power trước/sau, phần thiếu so với ngưỡng, tồn Reserve dự kiến, lý do, nguồn và revision. Sửa quân, điều kiện hay khóa phải đánh dấu kết quả cũ. Tính toán không được ghi đè quân đã lưu.

## Bước 5 · Tích hợp và nghiệm thu

- [x] Nối `desktop.Api`, `desktop.FEATURE_UI`, `ui/index.html`, `ui/battlefield.js` và `ui/battlefield.css`. Giữ CSP và cách đóng gói hiện hành. Đăng ký `battlefield_mcp.py` tại `mcp_server.py`. Ba công cụ chỉ đọc `get_army`, `get_battlefield`, `recommend_army_changes` dùng cùng service với desktop.
- [x] Trong `tests/test_battlefield*.py` và `tests/test_formation.py`, kiểm tra các ca dưới, cả hủy, kết quả cũ, thứ tự ổn định, DB tạm, UI và MCP trả cùng ID, lý do và số lượng. Chạy `uv run --no-sync pytest -q -rs` trước và sau. Trên Windows chạy `.\build.ps1 -Test -OutputDirectory <thư-mục-tạm-riêng>` với `LOCALAPPDATA` và `POE2C_HOME` tạm cho tiến trình build. Mở bản đóng gói kiểm tra danh mục và nhập tay khi không có PoB.
- [x] Cập nhật README, ghi kết quả thực tế và giới hạn. Không đưa dữ liệu cá nhân vào Git.

| Ca | Kỳ vọng |
|---|---|
| Hai ô, active A=50 và B=40, Reserve C=70 và D=65, khóa A, ngưỡng 120, địch 150, đủ Supplies, sân trống, không cần Siege, kho đầy đủ | Đổi B lấy C, Power 90 → 120, Reserve còn B và D, đủ điều kiện dù thấp hơn địch. Hạ ngưỡng xuống 90 thì giữ nguyên. |
| Cùng ca, khóa cả A và B hoặc buộc giữ C trong Reserve | Báo không có phương án đạt 120 sau khi duyệt hết. Nếu chưa biết còn nhóm khác và chỉ buộc giữ C, chưa thể loại trừ phương án khác. |
| Thiếu ngưỡng, chưa rõ yêu cầu Siege, đổi scope, sai tổng, hết hạn tìm kiếm trước khi có ứng viên | Nêu lý do riêng, không báo đủ điều kiện. |
| A và B trong JSON | A có 91 quân, Power khay / đã đặt / địch là 578 / 0 / 719, giữ nhãn 2 bị che. B có 125 quân, 789 / 0 / 532. Hai bản độc lập. |
| C và D trong JSON | C có 8 nhóm với 145 quân, Reserve thấy 15 nhóm với 235 quân, tổng thấy 380. Power 1262 thuộc Your Army. D là Azak Shaman 19 × 7 = 133, Cost hiển thị 100. Thử nhập 138 phải cảnh báo. Chỉ gợi ý ghép D với C. Không ghép C vào A hay B. |

## Các đợt sau

1. **Xếp vị trí** — Thêm sơ đồ ô và cạnh được xác nhận. Kiểm tra ba ô 1–2–3, Azak Shaman giữa hai melee hỗ trợ cả hai. Khóa melee ở giữa thì Shaman ở đầu chỉ hỗ trợ một. Cạnh chưa rõ thì không tính hiệu ứng. Tránh duyệt toàn bộ hoán vị khi kho lớn.
2. **Nhập từ ảnh** — Đánh giá lại `campaign_ocr.windows_ocr` cho ảnh cục bộ, đối chiếu nhiều lần cuộn Reserve và cho sửa trước khi lưu. Tách ảnh hiệu chỉnh và kiểm thử. JSON chỉ kiểm tra logic sau nhận dạng. Chưa có ảnh thật để đo OCR.
3. **Atlas và tuyển quân** — Tách quy tắc theo patch, cấp quân, chi phí và tài nguyên thực có. Không suy giá hiện hành từ ảnh D. Không mô phỏng tỷ lệ thắng hoặc thương vong.
