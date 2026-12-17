# Battle Optimizer (Trận đánh) — trạng thái triển khai

Cập nhật 17/12/2026 · Phạm vi: bước 1–5 của [kế hoạch](campaign-battlefield-plan.md) · [Prompt](battlefield-agent-prompt.md) · [Mẫu A–D](battlefield-observations.json)

## Đã làm

| Bước | Kết quả | File |
|---|---|---|
| 1 · Danh mục và chọn trận | 22 trận dùng quân (Act 1–5: 5/5/4/4/4), 77 loại quân, nguồn PoE2DB kiểm tra 17/12/2026, đóng gói offline. Bộ chọn Act → trận, tìm theo tên, “Trận khác…” ở mọi Act, mở từ Tiến độ bằng nút *Chuẩn bị trận*. Năm quest Blood Basin bị loại khỏi bộ chọn, vẫn nằm trong Tiến độ. | `campaign_data/battlefield-1.0.json`, `tools/make_battlefield_catalog.py`, `battlefield.py` |
| 2 · Nhập và lưu quân | Hai bảng Your Army / Reserve Troops: tìm loại, biến thể, số lượng, Power đơn vị, Power tooltip, khóa, chuyển ngăn, xóa, tên tùy chỉnh, Enter để thêm dòng. Lưu theo nhân vật + league, mỗi lần lưu là một revision, `stack_id` giữ nguyên qua các revision. Đổi số lượng thì bỏ Power tooltip cũ. Cảnh báo khi số lượng × Power đơn vị lệch tooltip. | `army.py`, `battlefield_db.py` |
| 3 · Điều kiện trước khi đặt quân | Lần chuẩn bị có ID và revision, liên kết bản quân do người chơi xác nhận, các trường `required_power`, `enemy_power`, `tray_power`, `deployed_power`, Supplies, Siege, sân trống, số ô, khay, tối thiểu Reserve. Null = chưa biết. Trạng thái `ready` / `draft` / `blocked` kèm `needs` và `blockers`. | `battlefield.py` |
| 4 · Tìm phương án đổi nhóm | Hàm thuần, xét theo số thẻ đổi ngăn tăng dần, xếp hạng `(len(old ^ new), -verified_power, tuple(sorted(new)))`, chặn trên theo khối và branch-and-bound, giới hạn trạng thái, thời gian, hủy. | `formation.py` |
| 5 · Tích hợp | `desktop.Api.battle_*`, `FEATURE_UI`, tab *Trận đánh*, MCP `get_army`, `get_battlefield`, `recommend_army_changes` (chỉ đọc, không lưu kết quả). Desktop và MCP gọi cùng `battlefield.recommend`. | `desktop.py`, `ui/battlefield.js`, `ui/battlefield.css`, `battlefield_mcp.py`, `mcp_server.py` |

Lưu trữ: 5 bảng mới (`army_rosters`, `army_revisions`, `army_stacks`, `battle_preps`, `battle_recommendations`) với khóa `meta.battlefield_schema_version = 1`. Không đổi `PRAGMA user_version`, không đổi `campaign_schema_version`, không ghi vào `campaign_evidence`. Tính đề xuất không sửa bảng quân.

## Quy ước dữ liệu

- `catalog_supply`, `catalog_power` giữ nhãn Supply/Power của PoE2DB. Trang không định nghĩa hai số này nên chỉ hiển thị để tham khảo. Hệ thống không bao giờ chép chúng vào ngưỡng Attack hoặc Power địch.
- Power của thẻ: Power tooltip nếu có, nếu không thì số lượng × Power đơn vị. Power đơn vị lấy từ DB mang nhãn `catalog` (chưa xác minh). Khi phương án dùng thẻ như vậy, kết quả là `draft` với `confirm_power`.
- Power chưa biết không bị tính là 0 để loại phương án. Tổng đã biết là cận dưới. Nếu chỉ thẻ chưa biết Power mới có thể giúp đạt ngưỡng thì kết quả là `unknown_power`, không phải “vô nghiệm”.
- `no_plan` (blocked) chỉ xuất hiện khi đã duyệt hết, Reserve được xác nhận đầy đủ, hoặc mọi ô Your Army đều bị khóa nên thẻ ngoài kho đã khai báo cũng không đưa vào được.
- PoE2DB có 5 cặp dòng quân trùng tên, Power và mô tả, chỉ khác giá. Danh mục gộp mỗi cặp thành một loại (`poe2db_rows: 2`). PoE2DB không có cấp hay biến thể nên mọi loại có một khóa biến thể `""`. Người chơi có thể ghi biến thể tự do.

## Kiểm thử (17/12/2026, Windows 11, Python 3.13.7)

| Lần chạy | Kết quả |
|---|---|
| `uv run --no-sync pytest -q -rs` trước khi sửa | 390 passed |
| `uv run --no-sync pytest -q -rs` sau khi sửa | 511 passed, 0 skipped (121 test mới) |
| `.\build.ps1 -Test -OutputDirectory <tạm>` với `LOCALAPPDATA`, `POE2C_HOME` tạm | Build 54,3 MB. Command line ok. Self-test cửa sổ ok cho 8 màn hình, kể cả *Trận đánh*, `js_errors: []` |
| `poe2c.exe mcp` của bản đóng gói, DB tạm có quân nhập tay, không có PoB | Danh mục 2026.12.17-1 tải được, phân bố 5/5/4/4/4/0, ca bắt buộc trả `ready`, đổi B lấy C, 90 → 120 |
| Điều khiển cửa sổ thật (pywebview + `Api` thật, DB tạm) | Mở trận, tính đề xuất, thêm dòng bằng Enter, lưu quân → kết quả cũ hiện cảnh báo, đối chiếu tooltip 19 × 7 với 138 báo lệch, mở trận từ Tiến độ. Không có lỗi JS. |

Các ca trong kế hoạch có test tương ứng:

| Ca | Test |
|---|---|
| A=50 (khóa), B=40, C=70, D=65, 2 ô, ngưỡng 120 → đổi B lấy C, 90 → 120, Reserve còn B và D, thấp hơn địch 150 vẫn đủ điều kiện. Ngưỡng 90 thì giữ nguyên. | `test_formation.py::test_required_case_*`, `test_battlefield.py::test_required_case_is_ready_with_one_swap`, `test_lower_threshold_keeps_the_army` |
| Khóa A và B, hoặc giữ C trong Reserve → không có phương án sau khi duyệt hết. Reserve chưa xác nhận và chỉ giữ C → chưa loại trừ được. | `test_no_plan_in_a_complete_inventory_is_blocked`, `test_unknown_other_cards_prevent_ruling_out` |
| Thiếu ngưỡng, chưa rõ Siege, đổi scope, sai tổng, hết ngân sách trước khi có ứng viên | `test_missing_or_conflicting_evidence_gives_a_draft`, `test_army_of_another_scope_is_refused`, `test_search_stopped_before_a_candidate_claims_nothing` |
| A: 91 quân, 578/0/719, giữ nhãn 2 bị che. B: 125 quân, 789/0/532. Hai bản độc lập. | `test_observations_a_and_b_are_independent_preparations` |
| C: 8 nhóm 145 quân, Reserve 15 nhóm 235 quân, tổng 380, 1262 là Power Your Army. D: 19 × 7 = 133, nhập 138 bị cảnh báo, chỉ gợi ý ghép D với C.army[0][0]. Không ghép C vào A hoặc B. | `test_observation_c_*`, `test_tooltip_d_*`, `test_c_is_not_matched_to_a_or_b` |
| Kiểm tra độc lập bằng liệt kê | `test_formation.py::test_matches_direct_enumeration` (40 kho ngẫu nhiên so với `brute_force`) |
| Hủy, ngân sách, thời gian, kết quả cũ, thứ tự ổn định, DB tạm, UI và MCP cùng ID, lý do và số lượng | `test_cancel_event_stops_the_search`, `test_state_budget_stops_and_says_so`, `test_deadline_stops_the_search`, `test_recommend_never_changes_the_army_and_old_results_go_stale`, `test_ties_prefer_verified_power_then_ids`, `test_ensure_is_idempotent_and_keeps_other_data`, `test_battlefield_mcp.py::test_mcp_and_desktop_give_the_same_recommendation` |

## Giới hạn hiện tại

- Không có nguồn quân tự động. PoB 0.26.0 và API nhân vật không có Your Army/Reserve. Mọi thẻ đều do người chơi nhập.
- Chưa kiểm chứng với game thật. Chưa đối chiếu cách game tính ngưỡng Attack, Supplies hay sức chứa. Ngưỡng là tổng Power đã biết của Your Army so với `required_power` người chơi nhập. Supplies và Siege chỉ là điều kiện của trận, không phụ thuộc thẻ được chọn.
- Chưa rõ số ô thì giả định bằng số thẻ Your Army hiện có (chỉ đổi, không thêm) và báo `capacity`.
- Hai nguồn MetaRoad và Ninth Sky Games được trích từ kế hoạch, chưa tải lại khi tạo danh mục (`verified: null`). Chỉ trang PoE2DB được đọc trực tiếp.
- Kết quả trên kho lớn có giới hạn 2.000.000 trạng thái hoặc 20 giây trên desktop, 10 giây qua MCP. Khi dừng sớm, kết quả chỉ áp dụng cho phần đã xét.
- Ngoài phạm vi đợt này: OCR ảnh, xếp vị trí trên battlefield, hiệu ứng liền kề (ví dụ Azak Shaman), Atlas, tuyển quân, nhập từ PoB.
