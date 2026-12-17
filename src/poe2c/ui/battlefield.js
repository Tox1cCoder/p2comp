"use strict";
/* ================================================================ Trận đánh (Battle Optimizer)

   Inlined after app.js and campaign.js in the same <script>: uses h(), api(), toast(), section(),
   fmt(), ago(), state, render() and VIEWS. Every top-level name here starts with bf/BF. Troop and battle
   names stay in English; text from the catalog or the player only reaches the page through h(). */

const BF_STATUS_VI = { ready: "Đủ điều kiện Attack", draft: "Nháp · cần xác nhận thêm", blocked: "Bị chặn" };
const BF_STATUS_TONE = { ready: "ok", draft: "warn", blocked: "bad" };
const BF_NEED_VI = {
  required_power: "Nhập Power yêu cầu để Attack (đọc trên màn hình trận). Power trong DB không thay được số này.",
  supplies: "Xác nhận Supplies cần và Supplies đang có.",
  requires_siege: "Xác nhận trận có bắt buộc Siege Weapon không.",
  siege_ready: "Xác nhận đã có Siege Weapon chưa.",
  field_empty: "Xác nhận sân còn trống (chưa đặt quân).",
  field_not_empty: "Sân đã có quân: đề xuất chỉ là nháp. Thu quân về khay rồi tính lại để không cộng trùng.",
  field_conflict: "Sân ghi là trống nhưng Power đã đặt khác 0: kiểm tra lại.",
  capacity: "Chưa rõ số ô Your Army: đang giả định bằng số thẻ hiện có, chỉ đổi thẻ chứ không thêm.",
  army: "Chưa có bản quân: nhập Your Army và Reserve Troops rồi lưu.",
  roster_link: "Chưa xác nhận bản quân này cho lần chuẩn bị: lưu điều kiện với ô “Dùng bản quân này” đã chọn.",
  roster_confirmation: "Bản quân đang là nháp: đối chiếu với game rồi lưu ở trạng thái đã đối chiếu.",
  roster_scope: "Bản quân thuộc nhân vật hoặc league khác.",
  tray_mismatch: "Số thẻ hoặc số lượng trong khay khác Your Army đã lưu: kiểm tra bản quân trước khi dùng.",
  tray_power_mismatch: "Power khay khác tổng Power Your Army đã lưu: kiểm tra Power từng thẻ.",
  confirm_power: "Có thẻ trong phương án dùng Power từ DB hoặc Power lệch tooltip: xác nhận bằng tooltip trong game.",
  unknown_power: "Có thẻ chưa biết Power: chưa thể loại trừ phương án khác.",
  reserve_incomplete: "Reserve chưa xác nhận đầy đủ: có thể còn thẻ khác giúp đạt ngưỡng.",
  search_incomplete: "Tìm kiếm dừng sớm: kết quả chỉ trong phần đã xét.",
  min_reserve_unknown: "Có thẻ chưa rõ số lượng nên chưa chứng minh được số quân dự phòng tối thiểu.",
};
const BF_BLOCKER_VI = {
  supplies_short: "Không đủ Supplies.",
  siege_missing: "Trận bắt buộc Siege Weapon nhưng chưa có.",
  no_plan: "Đã duyệt hết kho đã khai báo: không có phương án đạt ngưỡng.",
};
const BF_REASON_VI = {
  kept: "Giữ nguyên", locked: "Đã khóa", adds_power: "Lấy ra để tăng Power", returns_to_reserve: "Trả về để nhường ô",
};
const BF_STOP_VI = {
  found: "đã tìm thấy phương án ít thay đổi nhất", exhausted: "đã duyệt hết", max_states: "hết giới hạn số trạng thái",
  timeout: "hết thời gian", cancelled: "đã hủy",
};
const BF_WARN_VI = {
  power_mismatch: "Số lượng × Power đơn vị khác Power tooltip",
  army_power_mismatch: "Tổng Power các thẻ khác Power Your Army trong game",
  power_cleared_after_quantity_change: "Đổi số lượng nên Power cũ của thẻ đã bỏ",
};
const BF_STALE_VI = {
  conditions_changed: "điều kiện trận đã sửa", army_changed: "bản quân đã sửa", other_army_linked: "đã liên kết bản quân khác",
};
const BF_SOURCE_VI = { tooltip: "Tooltip", manual: "Tự nhập", catalog: "DB · tham khảo" };
const BF_COMPARTMENTS = [["army", "Your Army"], ["reserve", "Reserve Troops"]];
const BF_TRI = [["", "Chưa rõ"], ["1", "Có"], ["0", "Không"]];

const bfState = {
  scopeId: null, ov: null, error: null, loading: null, root: null,
  act: null, battleKey: null, query: "", customName: "", view: null, viewError: null,
  rows: null, armyMeta: null, armyDirty: false, prep: null, result: null, running: null, pending: null,
};
let bfRowSeq = 0;

/* ================================================================ helpers */

function bfNum(v) {
  if (v === null || v === undefined || String(v).trim() === "") return null;
  const n = Number(v);
  return Number.isFinite(n) ? n : null;
}

function bfTri(v) { return v === "" || v === null || v === undefined ? null : v === "1" || v === true; }
function bfTriValue(v) { return v === null || v === undefined ? "" : v ? "1" : "0"; }

function bfPill(status) {
  return h("span", { class: `pill ${BF_STATUS_TONE[status] || "muted"}`, text: BF_STATUS_VI[status] || status });
}

function bfScope() { return bfState.ov && bfState.ov.battles ? bfState.ov.battles.scope : null; }

function bfTroops() { return (bfState.ov && bfState.ov.troops) || []; }

function bfTroopByName(name) {
  const n = String(name || "").trim().toLowerCase();
  return n ? bfTroops().find((t) => t.name.toLowerCase() === n) || null : null;
}

function bfTroopByKey(key) { return bfTroops().find((t) => t.key === key) || null; }

function bfSelect(pairs, current, onchange, attrs = {}) {
  return h("select", { ...attrs, onchange: (e) => onchange(e.target.value) },
    pairs.map(([v, label]) => {
      const o = h("option", { value: String(v), text: label });
      if (String(v) === String(current ?? "")) o.selected = true;
      return o;
    }));
}

function bfNumInput(value, oninput, attrs = {}) {
  return h("input", { type: "number", min: "0", step: "1", value: value ?? "", ...attrs,
    oninput: (e) => oninput(bfNum(e.target.value)) });
}

// Power of a row as the service computes it (army.card_power).
function bfRowPower(r) {
  const q = bfNum(r.quantity), u = bfNum(r.unit_power), sp = bfNum(r.stack_power);
  if (sp !== null) {
    const mismatch = q !== null && u !== null && q * u !== sp;
    return { power: sp, mismatch, expected: mismatch ? q * u : null };
  }
  if (q !== null && u !== null) return { power: q * u, mismatch: false };
  return { power: null, mismatch: false };
}

function bfToken() { return `bf${Date.now().toString(36)}${Math.random().toString(36).slice(2, 8)}`; }

/* ================================================================ loading */

async function bfLoad(scopeId) {
  const pending = bfState.loading = api("battle_overview", scopeId ?? bfState.scopeId);
  try {
    const ov = await pending;
    if (bfState.loading !== pending) return;
    bfState.ov = ov;
    bfState.error = null;
    const sid = ov.battles ? ov.battles.scope.id : null;
    if (sid !== bfState.scopeId) bfForget();
    bfState.scopeId = sid;
    if (ov.army && !bfState.armyDirty) bfTakeArmy(ov.army);
  } catch (e) {
    if (bfState.loading !== pending) return;
    bfState.error = e;
  }
  bfState.loading = null;
  const p = bfState.pending;
  if (p && bfState.ov && bfState.ov.battles) {
    bfState.pending = null;
    bfOpenBattle(p.objectiveId);
    return;
  }
  bfRedraw();
}

function bfForget() {
  Object.assign(bfState, { act: null, battleKey: null, query: "", customName: "", view: null, viewError: null,
    rows: null, armyMeta: null, armyDirty: false, prep: null, result: null });
}

function bfTakeArmy(a) {
  bfState.rows = (a.stacks || []).map((s) => ({
    uid: ++bfRowSeq, stack_id: s.stack_id, compartment: s.compartment, troop_key: s.troop_key,
    name: s.name, variant: s.variant || "", quantity: s.quantity, unit_power: s.unit_power,
    stack_power: s.stack_power, power_source: s.power_source, locked: s.locked,
  }));
  const rev = a.revision || {};
  bfState.armyMeta = {
    roster_id: a.roster ? a.roster.id : null, base_revision: a.roster ? a.roster.current_revision : null,
    reserve_complete: rev.reserve_complete ?? null, capacity: rev.capacity ?? null,
    army_power_shown: rev.army_power_shown ?? null, confirmation: rev.confirmation || "confirmed",
    entered_at: rev.entered_at || null, revision: rev.revision ?? null,
    warnings: a.warnings || [], notices: a.notices || [],
  };
  bfState.armyDirty = false;
}

function bfRedraw() {
  if (state.view !== "battlefield") return;
  const root = bfState.root;
  if (root && root.isConnected) setChildren(root, bfBody());
  else render();
}

function renderBattlefield() {
  const root = h("div", { class: "view-inner wide battlefield" });
  bfState.root = root;
  if (bfState.ov && !bfState.loading) root.append(bfBody());
  else root.append(h("div", { class: "muted small bf-loading" }, h("span", { class: "spinner" }), " Đang tải trận đánh…"));
  if (!bfState.loading && !bfState.armyDirty) bfLoad();
  return root;
}

// Called by Tiến độ: open a battle of the progress being viewed.
function bfOpenFromCampaign(scopeId, objectiveId) {
  if (bfState.armyDirty && scopeId !== bfState.scopeId) {
    toast("Bản quân đang sửa chưa lưu: lưu hoặc tải lại trước khi đổi nhân vật", true);
    return;
  }
  if (scopeId !== bfState.scopeId) bfForget();
  bfState.pending = { objectiveId };
  bfState.scopeId = scopeId;
  bfState.loading = null;
  state.view = "battlefield";
  render();
}

/* ================================================================ page */

function bfBody() {
  if (bfState.error) {
    return h("div", { class: "card error small" }, `Không tải được trận đánh: ${bfState.error.message}`,
      h("button", { class: "btn small bf-gap", onclick: () => bfLoad() }, "Thử lại"));
  }
  const ov = bfState.ov;
  if (!ov) return h("div", { class: "muted small", text: "Đang tải…" });
  if (ov.need_scope) {
    return h("div", { class: "card" },
      h("div", { class: "stage-title", text: "Trận đánh" }),
      h("div", { class: "muted small bf-line", text: "Chưa chọn nhân vật và league. Trận đánh dùng chung nhân vật với Tiến độ." }),
      h("button", { class: "btn primary bf-line", onclick: () => { state.view = "campaign"; render(); } }, "Mở Tiến độ để chọn nhân vật"));
  }
  return h("div", {},
    bfBar(ov),
    bfPicker(ov),
    bfState.view ? bfBattleCard(bfState.view) : bfState.viewError ? h("div", { class: "card error small", text: bfState.viewError }) : null,
    bfState.view ? bfPrepCard() : null,
    bfArmySection(),
    bfState.view ? bfResultSection() : null);
}

function bfBar(ov) {
  const sc = ov.battles.scope;
  const sel = bfSelect((ov.scopes || []).map((s) => [s.id, `${s.character} · ${s.league}`]), sc.id, (v) => {
    if (bfState.armyDirty) {
      sel.value = sc.id;
      toast("Bản quân có thay đổi chưa lưu: lưu hoặc bỏ thay đổi trước khi đổi nhân vật", true);
      return;
    }
    bfState.scopeId = Number(v);
    bfForget();
    bfLoad(Number(v));
  }, { "aria-label": "Nhân vật và league", class: "bf-character" });
  const cat = ov.battles.catalog;
  return h("div", { class: "bf-bar" },
    h("div", { class: "stage-title", text: "Trận đánh" }), sel,
    h("span", { class: "small muted", text: `Patch ${sc.patch}` }),
    h("span", { class: "bf-spacer" }),
    cat ? h("span", { class: "small faint", title: cat.sources.map((s) => `${s.title}: ${s.url}`).join("\n"),
      text: `Danh mục ${cat.battlefield_version} · kiểm tra ${cat.checked} · ${cat.troops} loại quân` }) : null);
}

/* ---------------------------------------------------------------- battle picker */

function bfPicker(ov) {
  const acts = ov.battles.acts || [];
  if (bfState.act === null) bfState.act = acts.find((a) => a.battles.length)?.act ?? acts[0]?.act ?? 1;
  const act = acts.find((a) => a.act === bfState.act) || { battles: [] };
  const actSel = bfSelect(acts.map((a) => [a.act, `Act ${a.act}${a.battles.length ? ` · ${a.battles.length} trận` : ""}`]), bfState.act, (v) => {
    bfState.act = Number(v);
    bfRedraw();
  }, { "aria-label": "Act" });
  const pairs = [["", act.battles.length ? "— Chọn trận —" : "— Act này chưa có trận trong danh mục —"],
    ...act.battles.map((b) => [b.objective_id, `${b.name}${b.state === "completed" || b.state === "reward_claimed" ? " ✓" : ""}`]),
    ["custom", "Trận khác…"]];
  const current = bfState.battleKey && bfState.battleKey.startsWith("custom:") ? "custom" : bfState.battleKey || "";
  const battleSel = bfSelect(pairs, act.battles.some((b) => b.objective_id === current) || current === "custom" ? current : "", (v) => {
    if (v === "custom") { bfState.battleKey = "custom:"; bfState.view = null; bfRedraw(); return; }
    if (v) bfOpenBattle(v);
  }, { "aria-label": "Trận" });
  const search = h("input", { type: "text", placeholder: "Tìm trận theo tên", value: bfState.query, class: "bf-search",
    oninput: (e) => { bfState.query = e.target.value; bfDrawMatches(matches, acts); } });
  const matches = h("div", { class: "bf-matches" });
  bfDrawMatches(matches, acts);
  const custom = bfState.battleKey && bfState.battleKey.startsWith("custom:") ? bfCustomForm() : null;
  return h("div", { class: "card bf-picker" },
    h("div", { class: "row" }, actSel, battleSel, search),
    matches, custom,
    h("div", { class: "faint small bf-line", text: bfCoverageNote(ov.battles) }));
}

function bfCoverageNote(battles) {
  const n = (battles.acts || []).reduce((s, a) => s + a.battles.length, 0);
  if (!battles.catalog) return "Chưa có danh mục trận cho patch này: dùng “Trận khác…”.";
  return `Danh mục có ${n} trận dùng quân. Trận chưa có trong danh mục (ví dụ Act 6 chưa xác minh): dùng “Trận khác…”. Quest Blood Basin không có trận nên không nằm ở đây.`;
}

function bfDrawMatches(box, acts) {
  const q = bfState.query.trim().toLowerCase();
  if (!q) { setChildren(box); return; }
  const found = acts.flatMap((a) => a.battles).filter((b) => b.name.toLowerCase().includes(q)).slice(0, 12);
  setChildren(box, found.length ? found.map((b) => h("button", { class: "chip toggle", onclick: () => { bfState.query = ""; bfOpenBattle(b.objective_id); } },
    `Act ${b.act} · ${b.name}`)) : h("span", { class: "muted small", text: "Không có trận nào khớp. Dùng “Trận khác…” nếu trận chưa có trong danh mục." }));
}

function bfCustomForm() {
  const name = h("input", { type: "text", placeholder: "Tên trận (tiếng Anh như trong game)", value: bfState.customName,
    oninput: (e) => { bfState.customName = e.target.value; } });
  return h("div", { class: "row bf-line" }, name,
    h("button", { class: "btn", onclick: () => {
      const n = bfState.customName.trim();
      if (!n) { toast("Nhập tên trận", true); return; }
      bfOpenCustom(n);
    } }, "Mở trận khác"),
    h("span", { class: "faint small", text: "Trận khác không ghi vào Tiến độ." }));
}

async function bfOpenBattle(objectiveId) {
  const sc = bfScope();
  if (!sc) return;
  const b = (bfState.ov.battles.acts || []).flatMap((a) => a.battles).find((x) => x.objective_id === objectiveId);
  if (!b) {
    toast("Mục này không phải trận dùng quân (ví dụ quest Blood Basin): không có trong bộ chọn", true);
    bfRedraw();
    return;
  }
  bfState.act = b.act;
  bfState.battleKey = objectiveId;
  await bfLoadView(() => api("battle_view", sc.id, objectiveId, null, null));
}

async function bfOpenCustom(name) {
  const sc = bfScope();
  bfState.battleKey = `custom:${name}`;
  await bfLoadView(() => api("battle_view", sc.id, null, null, name));
}

async function bfLoadView(fetcher) {
  bfState.view = null;
  bfState.viewError = null;
  bfState.result = null;
  bfRedraw();
  try {
    bfState.view = await fetcher();
    bfTakePrep(bfState.view.preparation);
    bfState.result = bfState.view.recommendation;
  } catch (e) {
    bfState.viewError = e.message;
  }
  bfRedraw();
}

/* ---------------------------------------------------------------- battle card */

function bfBattleCard(v) {
  const b = v.battle;
  if (!b) {
    return h("div", { class: "card bf-battle" },
      h("div", { class: "bf-title", text: v.custom_name }),
      h("div", { class: "small muted", text: `Trận khác · Act ${bfState.act ?? "?"} · không có số liệu DB · không ghi vào Tiến độ` }));
  }
  return h("div", { class: "card bf-battle" },
    h("div", { class: "row" }, h("div", { class: "bf-title", text: b.name }),
      b.state ? h("span", { class: `pill ${CAMP_STATE_TONE[b.state] || "muted"}`, text: campLabel(CAMP_STATE_VI, b.state) }) : null),
    h("div", { class: "small muted", text: [`Act ${b.act}`, b.areas.filter(Boolean).join(", "), b.objective_id].filter(Boolean).join(" · ") }),
    h("div", { class: "bf-ref small" },
      h("span", { class: "chip", title: "Nhãn Supply của PoE2DB, chưa định nghĩa rõ: chỉ tham khảo" }, "Supply (DB) ", h("b", { text: fmt(b.catalog_supply) })),
      h("span", { class: "chip", title: "Nhãn Power của PoE2DB: không phải ngưỡng Attack, cũng chưa chắc là Power địch" }, "Power (DB) ", h("b", { text: fmt(b.catalog_power) })),
      h("span", { class: "faint", text: "Số liệu DB chỉ để tham khảo. Nhập số đọc trên màn hình trận vào ô điều kiện." })),
    h("details", { class: "bf-sub" },
      h("summary", { class: "small", text: `Đội hình địch theo DB (${b.enemies.length} loại, ${fmt(b.enemies.reduce((s, e) => s + e.count, 0))} quân)` }),
      h("div", { class: "bf-line" }, b.enemies.map((e) => h("span", { class: "chip", title: `Power đơn vị (DB): ${e.unit_power}` }, e.name, h("b", { text: ` ×${e.count}` }))))));
}

/* ---------------------------------------------------------------- preparation */

function bfTakePrep(p) {
  bfState.prep = p ? { ...p, trayText: (p.tray || []).join(", "), link: p.roster_id !== null || !bfState.armyMeta?.roster_id }
    : { id: null, revision: null, required_power: null, enemy_power: null, tray_power: null, deployed_power: null,
        supplies_required: null, supplies_available: null, capacity: null, requires_siege: null, siege_ready: null,
        field_empty: null, trayText: "", min_reserve: [], note: "", link: true, roster_id: null };
}

function bfPrepField(label, key, hint) {
  return h("label", { class: "bf-field" }, h("span", { class: "small muted", text: label }),
    bfNumInput(bfState.prep[key], (v) => { bfState.prep[key] = v; }),
    hint ? h("span", { class: "faint small", text: hint }) : null);
}

function bfPrepTri(label, key, pairs = BF_TRI) {
  return h("label", { class: "bf-field" }, h("span", { class: "small muted", text: label }),
    bfSelect(pairs, bfTriValue(bfState.prep[key]), (v) => { bfState.prep[key] = bfTri(v); }));
}

function bfPrepCard() {
  const p = bfState.prep;
  const v = bfState.view;
  const preps = v.preparations || [];
  const prepSel = preps.length > 1 || (preps.length && p.id === null) ? bfSelect(
    [...preps.map((x) => [x.id, `Lần chuẩn bị #${x.id} · sửa ${campTime(x.updated_at)}`]), ["new", "+ Lần chuẩn bị mới"]],
    p.id ?? "new", (val) => {
      if (val === "new") { bfTakePrep(null); bfState.result = null; bfRedraw(); return; }
      const sc = bfScope();
      bfLoadView(() => api("battle_view", sc.id, null, Number(val), null));
    }, { "aria-label": "Lần chuẩn bị" }) : null;
  const roster = bfState.armyMeta && bfState.armyMeta.roster_id;
  return section("Điều kiện trước khi đặt quân", p.id ? `Lần chuẩn bị #${p.id} · revision ${p.revision}` : "chưa lưu",
    h("div", { class: "card bf-prep" },
      prepSel ? h("div", { class: "row bf-gapb" }, prepSel,
        p.id ? h("button", { class: "btn small", onclick: () => { bfTakePrep(null); bfState.result = null; bfRedraw(); } }, "Lần chuẩn bị mới") : null) : null,
      h("div", { class: "faint small bf-gapb", text: "Đọc từng số trên màn hình trận. Ô trống = chưa biết, không phải 0." }),
      h("div", { class: "bf-grid" },
        bfPrepField("Power yêu cầu để Attack", "required_power", "ngưỡng cần đạt"),
        bfPrepField("Power địch", "enemy_power", "chỉ để so sánh"),
        bfPrepField("Power khay", "tray_power"),
        bfPrepField("Power đã đặt", "deployed_power"),
        bfPrepField("Supplies cần", "supplies_required", v.battle ? `DB: ${v.battle.catalog_supply}` : null),
        bfPrepField("Supplies đang có", "supplies_available"),
        bfPrepField("Số ô Your Army", "capacity", "để trống = dùng số ô của bản quân"),
        bfPrepTri("Bắt buộc Siege Weapon", "requires_siege"),
        bfPrepTri("Đã có Siege Weapon", "siege_ready"),
        bfPrepTri("Sân trống", "field_empty", [["", "Chưa xác nhận"], ["1", "Trống"], ["0", "Đã có quân"]])),
      h("label", { class: "bf-field bf-wide" }, h("span", { class: "small muted", text: "Số lượng từng thẻ trong khay (nếu đọc được, cách nhau bằng dấu phẩy)" }),
        h("input", { type: "text", value: p.trayText, placeholder: "vd. 18, 20, 16, 2, 17, 3, 3, 12", oninput: (e) => { p.trayText = e.target.value; } })),
      bfMinReserve(p),
      h("div", { class: "row bf-line" },
        h("label", { class: "small" }, h("input", { type: "checkbox", checked: p.link && Boolean(roster), disabled: !roster,
          onchange: (e) => { p.link = e.target.checked; } }),
          roster ? ` Dùng bản quân hiện tại (revision ${bfState.armyMeta.base_revision}) cho lần chuẩn bị này` : " Chưa có bản quân để liên kết"),
        h("span", { class: "bf-spacer" }),
        h("button", { class: "btn primary", onclick: (e) => bfSavePrep(e.currentTarget) }, "Lưu điều kiện"))));
}

function bfMinReserve(p) {
  const list = h("div", { class: "bf-minres" });
  const draw = () => setChildren(list, p.min_reserve.map((m, i) => h("div", { class: "row bf-minrow" },
    h("input", { type: "text", list: "bf-troop-names", placeholder: "Loại quân", value: m.name ?? (bfTroopByKey(m.troop_key)?.name || m.custom_name || ""),
      oninput: (e) => { m.name = e.target.value; } }),
    h("input", { type: "text", placeholder: "Biến thể", value: m.variant || "", class: "bf-variant", oninput: (e) => { m.variant = e.target.value; } }),
    bfNumInput(m.quantity, (val) => { m.quantity = val; }, { min: "1", "aria-label": "Số quân tối thiểu" }),
    h("button", { class: "btn small", title: "Xóa", onclick: () => { p.min_reserve.splice(i, 1); draw(); } }, "×"))),
    h("button", { class: "btn small", onclick: () => { p.min_reserve.push({ name: "", variant: "", quantity: null }); draw(); } }, "+ Giữ tối thiểu trong Reserve"));
  draw();
  return h("div", { class: "bf-line" }, h("div", { class: "small muted", text: "Số quân tối thiểu phải giữ trong Reserve theo loại và biến thể" }), list);
}

function bfPrepPayload() {
  const p = bfState.prep;
  const tray = p.trayText.split(/[,;\s]+/).filter(Boolean).map(Number);
  if (tray.some((n) => !Number.isInteger(n) || n < 1)) throw new Error("Khay: chỉ nhập số nguyên dương, cách nhau bằng dấu phẩy");
  const minRes = p.min_reserve.filter((m) => (m.name ?? m.troop_key ?? m.custom_name) && m.quantity).map((m) => {
    const name = m.name ?? (bfTroopByKey(m.troop_key)?.name || m.custom_name || "");
    const t = bfTroopByName(name);
    return { troop_key: t ? t.key : null, custom_name: t ? null : name.trim(), variant: m.variant || "", quantity: m.quantity };
  });
  const custom = bfState.battleKey.startsWith("custom:") ? bfState.battleKey.slice(7) : null;
  const out = { prep_id: p.id, base_revision: p.revision, objective_id: custom ? null : bfState.battleKey,
    custom_name: custom, act: custom ? bfState.act : null, tray, min_reserve: minRes, note: p.note || null,
    roster_id: p.link && bfState.armyMeta?.roster_id ? bfState.armyMeta.roster_id : null };
  for (const k of ["required_power", "enemy_power", "tray_power", "deployed_power", "supplies_required", "supplies_available", "capacity",
    "requires_siege", "siege_ready", "field_empty"]) out[k] = p[k];
  return out;
}

async function bfSavePrep(btn) {
  let payload;
  try { payload = bfPrepPayload(); } catch (e) { toast(e.message, true); return null; }
  btn && (btn.disabled = true);
  try {
    const saved = await api("battle_save_prep", bfScope().id, payload);
    toast(`Đã lưu điều kiện · revision ${saved.revision}`);
    const sc = bfScope();
    await bfLoadView(() => api("battle_view", sc.id, null, saved.id, null));
    return saved;
  } catch (e) {
    toast(e.message, true);
    return null;
  } finally {
    btn && (btn.disabled = false);
  }
}

/* ---------------------------------------------------------------- army editor */

function bfArmySection() {
  const meta = bfState.armyMeta;
  if (!bfState.rows || !meta) return null;
  const sc = bfScope();
  const datalist = h("datalist", { id: "bf-troop-names" }, bfTroops().map((t) => h("option", { value: t.name })));
  const reserveSel = bfSelect([["", "Chưa rõ đã nhập đủ"], ["1", "Đã nhập đủ mọi thẻ Reserve"], ["0", "Còn thẻ Reserve chưa nhập"]],
    bfTriValue(meta.reserve_complete), (v) => { meta.reserve_complete = bfTri(v); bfDirty(); });
  const confSel = bfSelect([["confirmed", "Đã đối chiếu với game"], ["draft", "Nháp"]], meta.confirmation, (v) => { meta.confirmation = v; bfDirty(); });
  return section("Quân của bạn", meta.revision ? `${sc.character} · ${sc.league} · revision ${meta.revision} · lưu ${campTime(meta.entered_at)}` : `${sc.character} · ${sc.league} · chưa lưu`,
    datalist,
    h("div", { class: "faint small bf-gapb", text: "PoB và API nhân vật chưa có dữ liệu quân sở hữu: nhập từng thẻ một lần, sau mỗi trận chỉ sửa số lượng. Quân mở khóa chưa được coi là quân đang có." }),
    h("div", { class: "card bf-army-meta row" },
      h("label", { class: "bf-field" }, h("span", { class: "small muted", text: "Số ô Your Army" }),
        bfNumInput(meta.capacity, (v) => { meta.capacity = v; bfDirty(); })),
      h("label", { class: "bf-field" }, h("span", { class: "small muted", text: "Power Your Army trong game" }),
        bfNumInput(meta.army_power_shown, (v) => { meta.army_power_shown = v; bfDirty(); })),
      h("label", { class: "bf-field" }, h("span", { class: "small muted", text: "Reserve" }), reserveSel),
      h("label", { class: "bf-field" }, h("span", { class: "small muted", text: "Trạng thái" }), confSel)),
    bfWarnings(meta),
    BF_COMPARTMENTS.map(([c, title]) => bfStackTable(c, title)),
    h("div", { class: "row bf-line" },
      h("button", { class: "btn primary", onclick: (e) => bfSaveArmy(e.currentTarget) }, `Lưu bản quân cho ${sc.character}`),
      h("button", { class: "btn", onclick: () => { bfState.armyDirty = false; bfLoad(); } }, "Bỏ thay đổi · tải lại bản đã lưu"),
      h("span", { class: "warntext small bf-dirty-flag", hidden: !bfState.armyDirty, text: "Có thay đổi chưa lưu" })),
    bfTooltipBox());
}

function bfWarnings(meta) {
  const items = [...(meta.notices || []), ...(meta.warnings || [])];
  if (!items.length) return null;
  return h("div", { class: "card bf-warn small" }, items.map((w) => h("div", {},
    `${BF_WARN_VI[w.code] || w.code}${w.stack_id ? ` · thẻ ${w.stack_id}` : ""}: ${w.message || ""}`)));
}

function bfDirty() {
  bfState.armyDirty = true;
  const flag = bfState.root?.querySelector(".bf-dirty-flag");
  if (flag) flag.hidden = false;
}

function bfTotals(rows) {
  let quantity = 0, power = 0, unknownQ = 0, unknownP = 0;
  for (const r of rows) {
    const q = bfNum(r.quantity);
    if (q === null) unknownQ++; else quantity += q;
    const p = bfRowPower(r).power;
    if (p === null) unknownP++; else power += p;
  }
  const parts = [`${rows.length} thẻ`, `${fmt(quantity)} quân${unknownQ ? ` (+${unknownQ} thẻ chưa rõ số)` : ""}`,
    `Power đã biết ${fmt(power)}${unknownP ? ` · ${unknownP} thẻ chưa biết Power` : ""}`];
  return rows.length ? parts.join(" · ") : "Trống";
}

function bfStackTable(compartment, title) {
  const rows = bfState.rows.filter((r) => r.compartment === compartment);
  const total = h("span", { class: "meta", text: bfTotals(rows) });
  const refresh = () => { total.textContent = bfTotals(bfState.rows.filter((r) => r.compartment === compartment)); };
  const table = h("table", { class: "list compact bf-stacks" },
    h("tr", {}, ["#", "Loại quân", "Biến thể", "Số lượng", "Power đơn vị", "Power thẻ (tooltip)", "Power", "Khóa", ""].map((t) => h("th", { text: t }))),
    rows.map((r, i) => bfStackRow(r, i, compartment, refresh)));
  return h("div", { class: "section bf-compartment" },
    h("div", { class: "section-head" }, h("h2", { text: title }), total,
      compartment === "reserve" && bfState.armyMeta.reserve_complete !== true ? h("span", { class: "faint small", text: "chưa xác nhận đã nhập đủ" }) : null),
    table,
    h("button", { class: "btn small bf-line", onclick: () => bfAddRow(compartment) }, `+ Thêm thẻ vào ${title}`));
}

function bfStackRow(r, i, compartment, refresh) {
  const powerCell = h("td", { class: "small" });
  const drawPower = () => {
    const p = bfRowPower(r);
    setChildren(powerCell, p.power === null ? h("span", { class: "faint", text: "chưa biết" }) : h("span", { text: fmt(p.power) }),
      r.power_source ? h("div", { class: "faint", text: BF_SOURCE_VI[r.power_source] || r.power_source }) : null,
      p.mismatch ? h("div", { class: "warntext", text: `${fmt(r.quantity)} × ${fmt(r.unit_power)} = ${fmt(p.expected)}` }) : null);
    refresh();
  };
  const changed = () => { bfDirty(); drawPower(); };
  const unit = bfNumInput(r.unit_power, (v) => { r.unit_power = v; r.power_source = v === null && bfNum(r.stack_power) === null ? null : "manual"; changed(); }, { "aria-label": "Power đơn vị" });
  const name = h("input", { type: "text", list: "bf-troop-names", value: r.name || "", placeholder: "Tìm loại quân", class: "bf-name",
    onchange: (e) => {
      r.name = e.target.value;
      const t = bfTroopByName(r.name);
      r.troop_key = t ? t.key : null;
      if (t && (bfNum(r.unit_power) === null || r.power_source === "catalog")) {
        r.unit_power = t.unit_power;
        r.power_source = bfNum(r.stack_power) === null ? "catalog" : r.power_source;
        unit.value = t.unit_power ?? "";
      }
      nameHint.textContent = r.name && !t ? "tên tùy chỉnh" : t && t.faction ? t.faction : "";
      changed();
    } });
  const nameHint = h("div", { class: "faint small", text: r.name && !r.troop_key ? "tên tùy chỉnh" : bfTroopByKey(r.troop_key)?.faction || "" });
  const qty = bfNumInput(r.quantity, (v) => { r.quantity = v; changed(); }, { min: "1", "aria-label": "Số lượng",
    onkeydown: (e) => { if (e.key === "Enter") { e.preventDefault(); bfAddRow(compartment); } } });
  const stack = bfNumInput(r.stack_power, (v) => { r.stack_power = v; r.power_source = bfSourceAfter(r, v); changed(); },
    { "aria-label": "Power thẻ theo tooltip", onkeydown: (e) => { if (e.key === "Enter") { e.preventDefault(); bfAddRow(compartment); } } });
  drawPower();
  const label = `${compartment === "army" ? "A" : "R"}${i + 1}`;
  return h("tr", { "data-uid": String(r.uid) },
    h("td", { class: "small faint", title: r.stack_id || "thẻ mới", text: label }),
    h("td", {}, name, nameHint),
    h("td", {}, h("input", { type: "text", value: r.variant, class: "bf-variant", placeholder: "—", oninput: (e) => { r.variant = e.target.value; bfDirty(); } })),
    h("td", {}, qty), h("td", {}, unit), h("td", {}, stack), powerCell,
    h("td", {}, h("input", { type: "checkbox", checked: r.locked, title: "Khóa: giữ thẻ ở ngăn hiện tại khi tính",
      onchange: (e) => { r.locked = e.target.checked; bfDirty(); } })),
    h("td", { class: "bf-actions" },
      h("button", { class: "btn small", title: compartment === "army" ? "Chuyển sang Reserve" : "Chuyển sang Your Army",
        onclick: () => { r.compartment = compartment === "army" ? "reserve" : "army"; bfDirty(); bfRedraw(); } }, compartment === "army" ? "↓ Reserve" : "↑ Army"),
      h("button", { class: "btn small", title: "Xóa thẻ", onclick: () => { bfState.rows = bfState.rows.filter((x) => x !== r); bfDirty(); bfRedraw(); } }, "×")));
}

// Where the row's Power comes from after the tooltip total changed: a cleared total falls back to the
// unit Power, which counts as the catalog's only while it still equals the catalog value.
function bfSourceAfter(r, stackPower) {
  if (stackPower !== null) return "tooltip";
  const u = bfNum(r.unit_power);
  if (u === null) return null;
  if (r.power_source === "catalog") return "catalog";
  const t = bfTroopByKey(r.troop_key);
  return t && t.unit_power === u && r.power_source !== "manual" ? "catalog" : "manual";
}

function bfAddRow(compartment) {
  const row = { uid: ++bfRowSeq, stack_id: null, compartment, troop_key: null, name: "", variant: "", quantity: null,
    unit_power: null, stack_power: null, power_source: null, locked: false };
  bfState.rows.push(row);
  bfDirty();
  bfRedraw();
  bfState.root?.querySelector(`tr[data-uid="${row.uid}"] .bf-name`)?.focus();
}

function bfArmyPayload() {
  const meta = bfState.armyMeta;
  const rows = bfState.rows.filter((r) => String(r.name || "").trim() || bfNum(r.quantity) !== null);
  const stacks = rows.map((r, i) => {
    const name = String(r.name || "").trim();
    if (!name) throw new Error(`Thẻ ${i + 1}: chọn loại quân hoặc nhập tên`);
    const q = bfNum(r.quantity);
    if (q !== null && (!Number.isInteger(q) || q < 1)) throw new Error(`${name}: số lượng phải là số nguyên dương`);
    const t = r.troop_key ? bfTroopByKey(r.troop_key) : bfTroopByName(name);
    return { stack_id: r.stack_id, compartment: r.compartment, troop_key: t ? t.key : null, custom_name: t ? null : name,
      variant: r.variant || "", quantity: q, unit_power: bfNum(r.unit_power), stack_power: bfNum(r.stack_power),
      power_source: r.power_source, locked: r.locked };
  });
  return { roster_id: meta.roster_id, base_revision: meta.base_revision, reserve_complete: meta.reserve_complete,
    capacity: meta.capacity, army_power_shown: meta.army_power_shown, confirmation: meta.confirmation, stacks };
}

async function bfSaveArmy(btn) {
  let payload;
  try { payload = bfArmyPayload(); } catch (e) { toast(e.message, true); return; }
  btn.disabled = true;
  try {
    const saved = await api("battle_save_army", bfScope().id, payload);
    bfTakeArmy(saved);
    toast(`Đã lưu bản quân · revision ${saved.revision.revision}`);
    if (bfState.view && bfState.prep && bfState.prep.id) {
      const sc = bfScope();
      await bfLoadView(() => api("battle_view", sc.id, null, bfState.prep.id, null));
    } else bfRedraw();
  } catch (e) {
    toast(e.message, true);
  } finally {
    btn.disabled = false;
  }
}

/* ---------------------------------------------------------------- tooltip check */

function bfTooltipBox() {
  const tip = { name: "", quantity: null, unit_power: null, stack_power: null };
  const out = h("div", { class: "bf-line" });
  return h("details", { class: "card bf-sub bf-tooltip" },
    h("summary", { class: "small", text: "Đối chiếu tooltip một thẻ (số lượng × Power đơn vị)" }),
    h("div", { class: "row bf-line" },
      h("input", { type: "text", list: "bf-troop-names", placeholder: "Tên quân", oninput: (e) => { tip.name = e.target.value; } }),
      bfNumInput(null, (v) => { tip.quantity = v; }, { placeholder: "Số lượng", min: "1" }),
      bfNumInput(null, (v) => { tip.unit_power = v; }, { placeholder: "Power/quân" }),
      bfNumInput(null, (v) => { tip.stack_power = v; }, { placeholder: "Power thẻ" }),
      h("button", { class: "btn small", onclick: async (e) => {
        const btn = e.currentTarget;  // currentTarget is null once the handler awaits
        btn.disabled = true;
        try { bfDrawTooltip(out, await api("battle_tooltip", bfScope().id, tip), tip); } catch (err) { toast(err.message, true); }
        btn.disabled = false;
      } }, "Kiểm tra")),
    out);
}

function bfDrawTooltip(box, res, tip) {
  const c = res.check;
  setChildren(box,
    c ? h("div", { class: c.ok ? "small" : "small warntext",
      text: c.ok ? `${tip.quantity} × ${tip.unit_power} = ${c.expected}: khớp` : `${tip.quantity} × ${tip.unit_power} = ${c.expected}, tooltip ghi ${c.entered}: lệch, kiểm tra lại số đọc được` }) : null,
    res.catalog_differs ? h("div", { class: "small faint", text: `Power đơn vị trong DB là ${res.catalog_unit_power}: số trong game được ưu tiên.` }) : null,
    res.matches.length ? h("div", { class: "small" }, "Gợi ý thẻ khớp (chưa áp dụng): ",
      res.matches.map((m) => h("button", { class: "chip toggle", title: `Khớp theo: ${m.evidence.join(", ")}`, onclick: () => bfApplyTooltip(m.stack_id, res, tip) },
        `${m.compartment === "army" ? "A" : "R"}${m.position} · ${m.name} ×${m.quantity ?? "?"}`)))
      : h("div", { class: "small muted", text: "Không có thẻ nào khớp số lượng hoặc loại." }));
}

function bfApplyTooltip(stackId, res, tip) {
  const r = bfState.rows.find((x) => x.stack_id === stackId);
  if (!r) return;
  if (res.troop_key && !r.troop_key) { r.troop_key = res.troop_key; r.name = bfTroopByKey(res.troop_key)?.name || r.name; }
  if (tip.quantity !== null) r.quantity = tip.quantity;
  if (tip.unit_power !== null) { r.unit_power = tip.unit_power; r.power_source = "tooltip"; }
  if (tip.stack_power !== null) { r.stack_power = tip.stack_power; r.power_source = "tooltip"; }
  bfDirty();
  bfRedraw();
  toast("Đã điền số tooltip vào thẻ. Bấm Lưu bản quân để giữ.");
}

/* ---------------------------------------------------------------- recommendation */

function bfResultSection() {
  const res = bfState.result;
  const running = bfState.running;
  const p = bfState.prep;
  const actions = h("div", { class: "row" },
    running ? [h("span", { class: "spinner" }), h("span", { class: "small muted", text: "Đang tính…" }),
      h("button", { class: "btn small", onclick: () => api("battle_cancel", running).catch(() => null) }, "Hủy")]
      : h("button", { class: "btn primary", onclick: (e) => bfRecommend(e.currentTarget) }, "Tính đề xuất đổi nhóm"),
    h("span", { class: "faint small", text: "Chỉ tư vấn trước khi đặt quân. Bạn tự thao tác trong game; quân đã lưu không bị thay đổi." }));
  return section("Đề xuất", p && p.id ? null : "lưu điều kiện trước", h("div", { class: "card bf-result" }, actions,
    res ? bfResultBody(res) : h("div", { class: "muted small bf-line", text: "Chưa có kết quả cho lần chuẩn bị này." })));
}

async function bfRecommend(btn) {
  if (bfState.armyDirty) { toast("Lưu bản quân trước khi tính", true); return; }
  let prep = bfState.prep;
  if (!prep.id) {
    const saved = await bfSavePrep(btn);
    if (!saved) return;
    prep = bfState.prep;
  }
  const token = bfToken();
  bfState.running = token;
  bfRedraw();
  try {
    bfState.result = await api("battle_recommend", prep.id, null, token);
  } catch (e) {
    toast(e.message, true);
  } finally {
    bfState.running = null;
    bfRedraw();
  }
}

function bfResultBody(res) {
  const plan = res.plan;
  const lines = [];
  if (res.stale) lines.push(h("div", { class: "card bf-stale small", text: `Kết quả cũ: ${res.stale_reasons.map((r) => BF_STALE_VI[r] || r).join(", ")}. Tính lại để cập nhật.` }));
  lines.push(h("div", { class: "row bf-line" }, bfPill(res.status),
    h("span", { class: "small", text: `Power yêu cầu ${fmt(res.required_power)} · Power trước ${fmt(res.power_before)}${plan ? ` → sau ${fmt(plan.power_after)}` : ""}` }),
    res.enemy_power !== null && res.enemy_power !== undefined ? h("span", { class: "small muted", text: `Power địch ${fmt(res.enemy_power)} (chỉ để so sánh${plan ? `, chênh ${plan.vs_enemy >= 0 ? "+" : ""}${fmt(plan.vs_enemy)}` : ""})` }) : null));
  for (const b of res.blockers || []) lines.push(h("div", { class: "error small", text: `${BF_BLOCKER_VI[b.code] || b.code}${bfDetail(b)}` }));
  for (const n of res.needs || []) lines.push(h("div", { class: "warntext small", text: `${BF_NEED_VI[n.code] || n.code}${bfDetail(n)}` }));
  if (plan) lines.push(bfPlan(plan, res));
  if (res.search) {
    const s = res.search;
    lines.push(h("div", { class: "faint small bf-line", text: `Tìm kiếm: ${BF_STOP_VI[s.stop_reason] || s.stop_reason} · đã xét ${fmt(s.examined)} trạng thái · ${s.complete ? "đã xét hết các phương án ít thay đổi hơn" : "chưa xét hết, không khẳng định tối ưu hay vô nghiệm"}` }));
  }
  const basis = res.basis || {};
  lines.push(h("div", { class: "faint small", text: `Tính lúc ${campTime(res.computed_at)} · bản quân #${basis.roster_id ?? "?"} revision ${basis.roster_revision ?? "?"} · lần chuẩn bị #${basis.prep_id} revision ${basis.prep_revision} · danh mục ${basis.catalog || "–"}` }));
  lines.push(h("div", { class: "faint small", text: "Đủ điều kiện Attack không có nghĩa chắc thắng." }));
  return h("div", {}, lines);
}

function bfDetail(n) {
  if (n.code === "supplies_short") return ` Cần ${fmt(n.required)}, có ${fmt(n.available)}, thiếu ${fmt(n.short)}.`;
  if (n.code === "no_plan" && n.best_power !== undefined) return ` Power cao nhất có thể với các thẻ đã biết: ${fmt(n.best_power)}.`;
  if (n.code === "capacity") return ` (giả định ${n.assumed} ô)`;
  if (n.code === "tray_mismatch") return ` Khay ${n.tray_cards} thẻ / ${fmt(n.tray_quantity)} quân, Your Army ${n.army_cards} thẻ / ${fmt(n.army_quantity)} quân.`;
  if (n.code === "tray_power_mismatch") return ` Khay ${fmt(n.tray_power)}, bản quân ${fmt(n.army_power)}.`;
  if (n.code === "confirm_power") return ` Thẻ: ${n.stack_ids.map(bfStackLabel).join(", ")}.`;
  if (n.code === "search_incomplete") return ` (${BF_STOP_VI[n.stop_reason] || n.stop_reason})`;
  return "";
}

function bfStackLabel(id) {
  const r = (bfState.rows || []).find((x) => x.stack_id === id);
  return r ? `${r.name || id}${r.quantity ? ` ×${r.quantity}` : ""}` : id;
}

function bfPlanTable(title, items, tone) {
  if (!items.length) return null;
  return h("div", { class: "bf-plan-block" }, h("div", { class: `bf-plan-title ${tone}`, text: `${title} (${items.length})` }),
    h("table", { class: "list compact" },
      h("tr", {}, ["Thẻ", "Số lượng", "Power", "Lý do"].map((t) => h("th", { text: t }))),
      items.map((c) => h("tr", {},
        h("td", {}, `${c.from === "army" ? "A" : "R"}${c.position} · ${c.name}${c.variant ? ` (${c.variant})` : ""}`),
        h("td", { text: c.quantity === null ? "?" : fmt(c.quantity) }),
        h("td", {}, c.power === null ? h("span", { class: "faint", text: "chưa biết" }) : fmt(c.power),
          c.power !== null && !c.verified ? h("span", { class: "faint", text: " · chưa xác nhận" }) : null),
        h("td", { class: "small", text: BF_REASON_VI[c.reason] || c.reason })))));
}

function bfPlan(plan, res) {
  const ra = plan.reserve_after;
  return h("div", { class: "bf-plan bf-line" },
    plan.changes === 0 ? h("div", { class: "small", text: "Giữ nguyên Your Army: đội hiện tại đã đạt ngưỡng." })
      : h("div", { class: "small", text: `Đổi ${plan.changes} thẻ giữa hai ngăn (mỗi cặp thay thế tính 2).` }),
    bfPlanTable("Lấy từ Reserve", plan.bring_in, "camp-ok"),
    bfPlanTable("Trả về Reserve", plan.send_back, "warntext"),
    bfPlanTable("Giữ trong Your Army", plan.keep, "muted"),
    h("div", { class: "small bf-line", text: `Power sau đổi ${fmt(plan.power_after)} (đã xác nhận ${fmt(plan.power_verified)})${plan.shortfall ? ` · còn thiếu ${fmt(plan.shortfall)}` : ""}${plan.unknown_power.length ? ` · ${plan.unknown_power.length} thẻ chưa biết Power không được cộng` : ""} · ô dùng ${plan.active.length}/${res.capacity}` }),
    h("div", { class: "small muted", text: `Reserve dự kiến còn ${ra.cards} thẻ, ${fmt(ra.quantity)} quân: ${ra.by_kind.map((k) => `${k.name}${k.variant ? ` (${k.variant})` : ""} ×${fmt(k.quantity)}${k.quantity_unknown ? "+?" : ""}`).join(", ") || "trống"}` }));
}

VIEWS.battlefield = renderBattlefield;
