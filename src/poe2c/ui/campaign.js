"use strict";
/* ================================================================ campaign progress (Tiến độ)

   Inlined after app.js in the same <script>: uses its h(), api(), toast(), section(), empty(), fmt(),
   ago(), state, render() and VIEWS. Every top-level name here starts with camp/CAMP. Catalog, log and
   OCR text only ever reaches the page through h() / textContent. */

const CAMP_STATE_VI = {
  unknown: "Chưa rõ",
  locked: "Chưa mở",
  available: "Có thể làm",
  detected: "Đã thấy khu vực · cần xác nhận",
  attempted: "Đã thử",
  in_progress: "Đang làm",
  completed: "Đã hoàn thành",
  reward_pending: "Kiểm tra phần thưởng",
  reward_claimed: "Đã nhận thưởng",
  confirmed_missing: "Còn thiếu",
  needs_verification: "Cần xác nhận",
  excluded: "Nhánh khác đã chọn",
};
const CAMP_STATE_TONE = {
  unknown: "muted", locked: "muted", available: "info", detected: "info", attempted: "warn", in_progress: "info",
  completed: "ok", reward_pending: "warn", reward_claimed: "ok", confirmed_missing: "bad", needs_verification: "warn",
  excluded: "muted",
};
const CAMP_REWARD_STATE_VI = {
  none: "Không có thưởng", unknown: "Thưởng: chưa rõ", pending: "Thưởng: chưa thấy nhận", claimed: "Thưởng: đã nhận",
  missing: "Thưởng: còn thiếu", not_applicable: "Thưởng: không áp dụng",
};
const CAMP_REC_VI = {
  missing_reward: "Thiếu thưởng vĩnh viễn",
  claim_reward: "Đã xong, chưa thấy nhận thưởng",
  verify: "Bằng chứng mâu thuẫn",
  blocker: "Bắt buộc",
  troop_unlock: "Kiểm tra mở khóa quân",
  check_reward: "Thưởng vĩnh viễn chưa rõ",
  optional: "Nội dung tùy chọn",
};
// Only missing_reward is a confirmed gap. A pending claim still needs checking.
const CAMP_CHECK_KINDS = new Set(["claim_reward", "check_reward", "verify"]);
const CAMP_REASON_VI = {
  confirmed_missing_permanent_reward: "Bằng chứng cho thấy chưa làm hoặc chưa nhận, và bạn đã qua mốc này: thưởng vĩnh viễn còn thiếu.",
  reward_without_claim_evidence: "Đã xong nhưng chưa có bằng chứng đã nhận thưởng vĩnh viễn: kiểm tra và nhận.",
  contradicting_evidence: "Các bằng chứng mâu thuẫn nhau: hãy xác nhận trạng thái thật.",
  mandatory_current_act: "Mục bắt buộc của Act hiện tại, chưa xong.",
  mandatory_blocks_later: "Mục bắt buộc chưa xong và nội dung sau cần nó.",
  troop_unlock_not_obtained: "Chưa rõ bạn đã mở khóa quân này chưa.",
  unknown_permanent_reward_past_act: "Có thưởng vĩnh viễn, trạng thái chưa rõ ở Act bạn đã qua: nên kiểm tra, chưa phải thiếu chắc chắn.",
  optional_not_done: "Nội dung tùy chọn chưa làm.",
  correction_applied: "Theo trạng thái bạn đã sửa",
  completion_inferred_from_reward: "Suy ra đã xong vì đã nhận thưởng",
  objective_done: "Mục đã xong",
  reward_not_claimed: "Thưởng chưa nhận",
  past_act: "Bạn đã qua Act này",
  reward_choice_unknown: "Chưa biết bạn đã chọn phần thưởng nào",
  excluded_by_choice: "Bạn đã chọn nhánh khác",
  locked_by_choice: "Bị khóa do đã chọn nhánh khác",
  in_progress_seen: "Đã thấy đang làm",
  attempted_not_won: "Đã đánh nhưng chưa thắng",
  prerequisite_not_done: "Điều kiện trước chưa đạt",
  area_seen_only: "Chỉ thấy khu vực đã tải (chưa chứng minh đã làm)",
  prerequisites_met: "Đã đủ điều kiện",
  prerequisites_unknown: "Chưa rõ điều kiện trước",
  no_evidence: "Chưa có bằng chứng",
  not_completed: "Có bằng chứng là chưa làm",
  choice_group_conflict: "Ghi nhận nhiều lựa chọn loại trừ nhau",
};
const CAMP_CATEGORIES = [
  ["story_quest", "Quest chính"], ["side_quest", "Quest phụ"], ["boss", "Boss"], ["optional_encounter", "Gặp tùy chọn"],
  ["ascendancy_trial", "Thử thách thăng hoa"], ["waypoint", "Waypoint"], ["conquerors_mission", "Trận Conquerors"],
  ["troop_unlock", "Mở khóa quân"],
];
const CAMP_CATEGORY_VI = Object.fromEntries(CAMP_CATEGORIES);
const CAMP_COMBAT = new Set(["boss", "optional_encounter", "conquerors_mission", "ascendancy_trial"]);
const CAMP_REWARD_TYPES = [
  ["passive_points", "Điểm passive"], ["weapon_set_points", "Điểm passive bộ vũ khí"], ["ascendancy_points", "Điểm thăng hoa"],
  ["spirit", "Spirit"], ["attribute", "Thuộc tính"], ["resistance", "Kháng"], ["life", "Life"], ["mana", "Mana"],
  ["charm_slot", "Ô charm"], ["flask", "Bình"], ["troop_unlock", "Mở khóa quân"], ["other", "Khác"],
];
const CAMP_REWARD_TYPE_VI = Object.fromEntries(CAMP_REWARD_TYPES);
const CAMP_KINDS = [
  ["area_seen", "Đã tải khu vực"], ["attempt", "Vào trận"], ["victory", "Thắng"], ["defeat", "Thua"],
  ["completed", "Hoàn thành"], ["not_completed", "Chưa hoàn thành"], ["in_progress", "Đang làm"],
  ["reward_claimed", "Đã nhận thưởng"], ["reward_not_claimed", "Chưa nhận thưởng"], ["waypoint_unlocked", "Mở waypoint"],
  ["troop_unlocked", "Mở khóa quân"], ["choice_made", "Đã chọn"], ["character_level", "Lên cấp"],
];
const CAMP_KIND_VI = Object.fromEntries(CAMP_KINDS);
function campManualKinds(obj) {
  return CAMP_KINDS.filter(([kind]) => {
    if (kind === "area_seen" || kind === "character_level") return false;
    if (["attempt", "victory", "defeat"].includes(kind)) return CAMP_COMBAT.has(obj.category);
    if (kind.startsWith("reward")) return obj.rewards.length > 0;
    if (kind === "waypoint_unlocked") return obj.category === "waypoint";
    if (kind === "troop_unlocked") return obj.troops || obj.rewards.some((r) => r.type === "troop_unlock");
    if (kind === "choice_made") return obj.choice_group || obj.rewards.some((r) => r.choice_group);
    return true;
  });
}
const CAMP_SOURCE_VI = { log: "Log", screenshot: "Ảnh", manual: "Thủ công", pob: "PoB" };
const CAMP_CONF_VI = { high: "cao", medium: "vừa", low: "thấp" };
const CAMP_COVERAGE_VI = { complete: "đầy đủ", partial: "một phần", unknown: "chưa rõ" };
const CAMP_CORRECT = [
  ["completed", "Đã hoàn thành"], ["not_completed", "Chưa làm"], ["in_progress", "Đang làm"], ["victory", "Đã thắng"],
  ["defeat", "Đã thua"], ["reward_claimed", "Đã nhận thưởng"], ["reward_not_claimed", "Chưa nhận thưởng"],
];
const CAMP_OUTCOME_VI = {
  victory: "Thắng", defeat: "Thua", attempt: "Vào trận · chưa rõ kết quả",
  area_loaded_outcome_unknown: "Đã tải khu vực · chưa rõ kết quả",
};
const CAMP_SESSION_VI = { unassigned: "Chưa gán", assigned: "Đã gán", ignored: "Đã bỏ qua" };
const CAMP_ORIGIN_VI = {
  configured: "Đang dùng", process: "Game đang chạy", steam: "Steam", standalone: "Bản tải từ trang chủ",
  common: "Thư mục thường gặp",
};
const CAMP_ACTION_VI = {
  record: "Ghi nhận tay", correct: "Sửa trạng thái", assign_session: "Gán phiên log", unassign_session: "Bỏ gán phiên log",
  screenshot: "Ghi nhận từ ảnh", pob_rewards: "Ghi nhận từ PoB",
};
const CAMP_RESTART_VI = {
  replaced: "file đã được thay mới, đọc lại từ đầu", truncated: "file bị cắt ngắn, đọc lại từ đầu",
};
// Screen codes of campaign_ocr.SCREENS.
const CAMP_SCREENS = [
  ["auto", "Tự nhận"], ["campaign_map", "Bản đồ chiến dịch"], ["quest_journal", "Nhật ký quest"],
  ["rewards", "Phần thưởng vĩnh viễn"], ["battle_result", "Kết quả trận"],
];
const CAMP_TABS = [
  ["overview", "Tổng quan"], ["act", "Theo Act"], ["rewards", "Phần thưởng"],
  ["battles", "Conquerors"], ["log", "Log game"], ["record", "Ghi nhận"],
];
const CAMP_PARENT = { missed: "overview", troops: "battles", timeline: "record" };
const CAMP_IMAGE_MAX = 20 * 1024 * 1024;  // campaign_ocr.MAX_IMAGE_BYTES

const campState = {
  // scopeId: the progress shown; scopePicked: one the player chose (else the followed character's)
  scopeId: null, scopePicked: null, ov: null, error: null, loading: null, root: null, creating: false,
  tab: "overview", act: null,
  actFilters: { categories: [], state: "", mandatory: "", query: "" },
  actCache: null, actListEl: null,
  lists: {}, objIdx: null, screenStatus: null,
  filters: {
    missed: { act: "", category: "", checks: true }, rewards: { type: "" },
    timeline: { kind: "", source: "", act: "" }, sessions: { status: "unassigned" },
  },
  logCandidates: null, logResult: null, logSel: new Set(),
  shot: null, screenType: "auto", keepImage: false, shotEl: null,
  manual: { query: "", objective: null, kind: "completed", reward: "", note: "" }, manualEl: null,
};

/* ================================================================ small helpers */

function campLabel(map, code) {
  if (code === null || code === undefined || code === "") return "–";
  return map[code] || String(code);
}

function campOpt(value, label, selected) {
  const o = h("option", { value: String(value), text: label });
  if (selected) o.selected = true;
  return o;
}

function campSelect(pairs, current, onchange, attrs = {}) {
  return h("select", { ...attrs, onchange: (e) => onchange(e.target.value) },
    pairs.map(([v, label]) => campOpt(v, label, String(v) === String(current ?? ""))));
}

function campScope() { return campState.ov && campState.ov.overview ? campState.ov.overview.scope : null; }

function campStatePill(s) {
  return h("span", { class: `pill ${CAMP_STATE_TONE[s] || "muted"}`, title: s || "", text: campLabel(CAMP_STATE_VI, s) });
}

function campLoading(text) {
  return h("div", { class: "muted small camp-loading" }, h("span", { class: "spinner" }), " ", text);
}

function campErr(prefix, e, retry) {
  return h("div", { class: "card error small" }, `${prefix}: ${e && e.message ? e.message : e}`,
    retry ? h("button", { class: "btn small camp-gap-left", onclick: retry }, "Thử lại") : null);
}

function campReason(code) {
  if (!code) return "";
  if (CAMP_REASON_VI[code]) return CAMP_REASON_VI[code];
  if (code.includes("_vs_")) {
    const [yes, no] = code.split("_vs_");
    return `Mâu thuẫn: "${campLabel(CAMP_KIND_VI, yes)}" và "${campLabel(CAMP_KIND_VI, no)}"`;
  }
  if (code.endsWith("_after_correction")) {
    return `Có "${campLabel(CAMP_KIND_VI, code.slice(0, -"_after_correction".length))}" mới hơn trạng thái bạn đã sửa`;
  }
  return code;
}

function campRewardText(r) {
  if (!r) return "";
  if (r.detail) return r.detail;
  const amount = r.amount === null || r.amount === undefined ? "" : `${r.amount} `;
  return `${amount}${campLabel(CAMP_REWARD_TYPE_VI, r.type)}`;
}

function campRewardChip(r) {
  const t = campLabel(CAMP_REWARD_TYPE_VI, r.type);
  return h("span", { class: "chip", title: `${t}${r.permanent ? " · vĩnh viễn" : ""}${r.choice_group ? " · chọn một trong nhóm" : ""}` },
    campRewardText(r), r.choice_group ? h("span", { class: "faint", text: " (chọn 1)" }) : null);
}

function campAttempts(a) {
  if (!a || !(a.attempts || a.victories || a.defeats)) return "–";
  return `${a.victories || 0} thắng · ${a.defeats || 0} thua${a.attempts ? ` · ${a.attempts} lần vào trận` : ""}`;
}

function campMandatory(m) { return m === true ? "bắt buộc" : m === false ? "tùy chọn" : "chưa rõ bắt buộc"; }

function campPad(n) { return String(n).padStart(2, "0"); }

function campHasTz(iso) { return /(Z|[+-]\d\d:?\d\d)$/.test(String(iso || "")); }

// Log times are the PC's local clock without an offset: shown as written, never shifted.
function campTime(iso) {
  if (!iso) return "–";
  if (campHasTz(iso)) {
    const d = new Date(iso);
    if (!Number.isNaN(d.getTime())) {
      return `${campPad(d.getDate())}/${campPad(d.getMonth() + 1)}/${d.getFullYear()} ${campPad(d.getHours())}:${campPad(d.getMinutes())}`;
    }
  }
  const m = /^(\d{4})-(\d\d)-(\d\d)[T ](\d\d):(\d\d)/.exec(String(iso));
  return m ? `${m[3]}/${m[2]}/${m[1]} ${m[4]}:${m[5]}` : String(iso);
}

function campTimeNode(iso, tzCertain, short) {
  const uncertain = Boolean(iso) && !campHasTz(iso) && !tzCertain;
  return h("span", { title: uncertain ? "Giờ ghi trong Client.txt là giờ máy; múi giờ chưa chắc" : null },
    campTime(iso), uncertain ? h("span", { class: "faint", text: short ? " · giờ máy" : " (giờ máy, múi giờ chưa chắc)" }) : null);
}

function campSize(bytes) {
  if (bytes === null || bytes === undefined) return "?";
  if (bytes >= 1048576) return `${fmt(bytes / 1048576, 1)} MB`;
  return `${fmt(bytes / 1024, 0)} KB`;
}

function campActionText(a) {
  return `${campLabel(CAMP_ACTION_VI, a.kind)}${a.summary ? `: ${a.summary}` : ""}`;
}

async function campDo(btn, fn, okMsg) {
  if (btn) btn.disabled = true;
  try {
    const r = await fn();
    if (okMsg) toast(okMsg);
    return r === undefined ? null : r;
  } catch (e) {
    const dialog = btn?.closest("dialog");
    if (dialog?.open) {
      dialog.querySelector(".camp-error")?.remove();
      dialog.prepend(h("div", { class: "error camp-error", role: "alert", text: e.message }));
      dialog.scrollTop = 0;
    } else toast(e.message, true);
    return undefined;
  } finally {
    if (btn) btn.disabled = false;
  }
}

/* ================================================================ loading and redraw */

function campInvalidate() {
  campState.lists = {};
  campState.logSel.clear();
  campState.actCache = null;
}

async function campLoad() {
  const pending = campState.loading = api("campaign_overview", campState.scopePicked);
  try {
    const ov = await pending;
    if (campState.loading !== pending) return;
    const id = ov.overview ? ov.overview.scope.id : null;
    if (campState.scopeId !== null && id !== campState.scopeId) campForgetDrafts(); // another character is followed
    campState.ov = ov;
    campState.error = null;
    campState.scopeId = id;
  } catch (e) {
    if (campState.loading !== pending) return;
    campState.error = e;
  }
  campState.loading = null;
  // The loading placeholder is much shorter than the list. Keep the old height until
  // the new rows are painted, otherwise the scroll container clamps back to the top.
  const height = campState.root?.querySelector(".camp-tab")?.offsetHeight;
  campRedraw();
  const tab = campState.root?.querySelector(".camp-tab");
  if (height && tab) {
    tab.style.minHeight = `${height}px`;
    const lists = [campState.actCache, ...Object.values(campState.lists)];
    await Promise.all(lists.map((list) => list?.promise));
    tab.style.minHeight = "";
  }
}

function campRedraw() {
  if (state.view !== "campaign") return;
  const root = campState.root;
  if (root && root.isConnected) setChildren(root, campBody());
  else render();
}

// Window focus with no new PoB save: new Client.txt events arrive in the background only while
// "Theo dõi" is on. Reload the data then, keeping session selections and drafts.
function campFocusRefresh() {
  if (state.view !== "campaign" || campState.loading || !campState.ov?.log?.follow?.running) return;
  campState.lists = {};
  campState.actCache = null;
  campLoad();
}

// After any change every cached list may be stale.
async function campChanged(msg) {
  campInvalidate();
  await campLoad();
  if (msg) toast(msg);
}

async function campUndo(actionId, btn) {
  const r = await campDo(btn, () => api("campaign_undo", campState.scopeId, actionId));
  if (r) await campChanged(`Đã hoàn tác · ${campLabel(CAMP_ACTION_VI, r.kind)}`);
}

function renderCampaign() {
  const root = h("div", { class: "view-inner wide campaign" });
  campState.root = root;
  root.append(campLoading("Đang tải tiến độ…"));
  if (!campState.loading) campChanged();
  return root;
}

// A list loaded page by page ("Xem thêm"), cached until the next change. draw(cache, more) -> node.
function campPaged(key, sig, fetcher, draw) {
  const box = h("div", { class: "camp-paged" });
  let c = campState.lists[key];
  if (!c || c.sig !== sig) {
    c = campState.lists[key] = { sig, res: null, items: [], next: null, error: null };
    c.promise = fetcher(null).then((res) => {
      c.res = res;
      c.items = Array.isArray(res) ? res : res.items || [];
      c.next = Array.isArray(res) ? null : res.next_cursor;
    }).catch((e) => { c.error = e; });
  }
  const paint = () => {
    if (c.error) box.replaceChildren(campErr("Không tải được", c.error, () => { delete campState.lists[key]; campRedraw(); }));
    else if (c.res) box.replaceChildren(draw(c, more));
    else box.replaceChildren(campLoading("Đang tải…"));
  };
  const more = async (btn) => {
    btn.disabled = true;
    btn.textContent = "Đang lấy thêm…";
    try {
      const res = await fetcher(c.next);
      c.items = c.items.concat(res.items || []);
      c.next = res.next_cursor;
    } catch (e) { toast(e.message, true); }
    paint();
  };
  paint();
  if (!c.res && !c.error) c.promise.then(paint);
  return box;
}

function campMore(c, more) {
  const total = c.res && !Array.isArray(c.res) && c.res.total !== undefined ? c.res.total : c.items.length;
  if (!c.next) return total ? h("div", { class: "faint small camp-more", text: `Đã hiện hết ${total} mục` }) : null;
  return h("button", { class: "btn small camp-more", onclick: (e) => more(e.currentTarget) }, `Xem thêm (${c.items.length}/${total})`);
}

// Every objective of the scope's catalog (names, acts, rewards) for the pickers; loaded once per scope/patch.
function campObjIndex() {
  const sc = campScope();
  const key = `${sc.id}|${sc.patch}`;
  if (campState.objIdx?.key === key) return campState.objIdx;
  const acts = (campState.ov.overview.acts || []).map((a) => a.act);
  const idx = campState.objIdx = { key, list: null, byId: {}, rewardOwner: {}, error: null };
  idx.promise = Promise.all(acts.map((a) => api("campaign_act", sc.id, a, {}))).then((rs) => {
    idx.list = rs.flatMap((r) => (r.objectives || []).map((o) => ({
      id: o.id, name: o.name, act: o.act, category: o.category, location: o.location, rewards: o.rewards || [],
      choice_group: o.choice_group, troops: o.category === "troop_unlock" || o.troop_unlocks?.length,
    })));
    idx.list.forEach((o) => {
      idx.byId[o.id] = o;
      o.rewards.forEach((r) => { idx.rewardOwner[r.id] = o.id; });
    });
  }).catch((e) => { idx.error = e; });
  return idx;
}

function campObjName(id) {
  const idx = campState.objIdx;
  return (idx && idx.byId[id] && idx.byId[id].name) || id;
}

/* ================================================================ page */

function campBody() {
  const ov = campState.ov;
  if (!ov && !campState.error) return [campLoading("Đang tải tiến độ…")];
  if (!ov) return [campErr("Không mở được Tiến độ", campState.error, () => campLoad())];
  const out = [];
  if (campState.error) out.push(campErr("Không làm mới được", campState.error, () => campLoad()));
  if (ov.catalog && ov.catalog.error) {
    out.push(h("div", { class: "card warnbox small warntext", text: `Không đọc được danh mục chiến dịch: ${ov.catalog.error}` }));
  }
  if (!ov.overview) {
    out.push(campIntro(), campScopeCreate(ov, true));
    return out;
  }
  out.push(campScopeBar(ov));
  if (campState.creating) out.push(campScopeCreate(ov, false));
  out.push(campTabsBar(ov), campTabBody(ov));
  return out;
}

function campIntro() {
  return h("div", { class: "camp-intro" },
    h("div", { class: "stage-title", text: "Tiến độ chiến dịch" }),
    h("div", { class: "muted small", text: "Theo dõi quest, boss, waypoint, trận Conquerors và phần thưởng vĩnh viễn theo từng nhân vật và league. Bằng chứng lấy từ Client.txt (chỉ khi bạn bấm đọc), ảnh chụp màn hình và những gì bạn tự ghi." }));
}

function campScopeCreate(ov, first) {
  const d = ov.defaults || {};
  const patches = (ov.catalog && ov.catalog.patches) || [];
  const name = h("input", { type: "text", placeholder: "Tên nhân vật", value: d.character || "" });
  const league = h("input", { type: "text", placeholder: "League, vd. Standard", value: d.league || "" });
  const patch = h("select", { title: "Bản game (patch) dùng để so với danh mục" },
    patches.map((p) => campOpt(p.patch, `Patch ${p.patch}${p.current ? " (mới nhất)" : ""}`, p.current)));
  const go = h("button", {
    class: "btn primary", onclick: async (e) => {
      if (!name.value.trim() || !league.value.trim()) { toast("Cần cả tên nhân vật và league", true); return; }
      const r = await campDo(e.currentTarget, () => api("campaign_set_scope", name.value.trim(), league.value.trim(), patch.value || null));
      if (!r) return;
      campSwitchScope(r.id);
      toast(`Đang theo dõi ${r.character} · ${r.league}`);
    },
  }, "Theo dõi tiến độ");
  return h("div", { class: "card camp-create" },
    h("div", { class: "camp-subhead", text: first ? "Chọn nhân vật và league để bắt đầu" : "Nhân vật / league khác" }),
    h("div", { class: "faint small camp-line", text: "Mỗi nhân vật có tiến độ riêng trong từng league." }),
    h("div", { class: "row camp-line" }, name, league, patches.length ? patch : null, go,
      first ? null : h("button", { class: "btn", onclick: () => { campState.creating = false; campRedraw(); } }, "Hủy")));
}

function campSwitchScope(id) {
  campForgetDrafts();
  campState.scopePicked = campState.scopeId = id;
  campRedraw();
  campLoad();
}

// Do not let drafts or a pending session selection follow a different character.
function campForgetDrafts() {
  campState.creating = false;
  campState.shot = null;
  campState.shotEl = null;
  campState.manualEl = null;
  campState.manual = { query: "", objective: null, kind: "completed", reward: "", note: "" };
  campState.act = null;
  campState.tab = "overview";
  campResetFilters();
  campInvalidate();
  campState.ov = null;
  campState.error = null;
  campState.objIdx = null;
}

function campScopeBar(ov) {
  const sc = ov.overview.scope;
  const cat = ov.catalog || {};
  const scopeSel = h("select", {
    class: "camp-character", title: `${sc.character} · ${sc.league}`, "aria-label": "Nhân vật và league",
    onchange: (e) => {
      if (e.target.value === "new") { campState.creating = true; campRedraw(); return; }
      campSwitchScope(Number(e.target.value));
    },
  }, (ov.scopes || []).map((s) => campOpt(s.id, `${s.character} · ${s.league}`, s.id === sc.id)),
  campOpt("new", "+ Nhân vật / league khác…", false));
  const patches = (cat.patches || []).map((p) => [p.patch, `Patch ${p.patch}${p.current ? " (mới nhất)" : ""}`]);
  if (!patches.some(([p]) => p === sc.patch)) patches.unshift([sc.patch, `Patch ${sc.patch}`]);
  const patchSel = campSelect(patches, sc.patch, async (v) => {
    const r = await campDo(null, () => api("campaign_set_patch", sc.id, v));
    if (r) campSwitchScope(sc.id);
    else patchSel.value = sc.patch;
  }, { title: "Bản game (patch) để so với danh mục; bằng chứng cũ được giữ" });
  const acts = [["", "Act hiện tại: tự động"], ...(ov.overview.acts || []).map((a) => [a.act, `Act hiện tại: ${a.act}`])];
  const actSel = campSelect(acts, sc.current_act ?? "", async (v) => {
    const r = await campDo(null, () => api("campaign_set_act", sc.id, v === "" ? null : Number(v)));
    if (r) {
      campState.act = null;
      campChanged(v === "" ? "Act hiện tại tự cập nhật theo log" : `Đang theo dõi Act ${v}`);
    } else actSel.value = sc.current_act ?? "";
  }, { title: "Tự động = Act của khu vực mới nhất trong log. Chọn Act khi log chưa đủ." });
  return h("div", { class: "camp-bar" },
    h("div", { class: "stage-title", text: "Tiến độ" }), scopeSel,
    h("span", { class: "camp-spacer" }),
    patches.length > 1 ? patchSel : h("span", { class: "small muted", title: sc.catalog_version, text: `Patch ${sc.patch}` }),
    actSel,
    h("button", { class: "btn", title: "Hoàn tác lần ghi, sửa hoặc gán gần nhất", onclick: (e) => campUndo(null, e.currentTarget) }, "Hoàn tác"));
}

function campGo(tab) {
  if (campState.tab !== tab) campState.logSel.clear();
  if (!$("#toast").classList.contains("error")) $("#toast").hidden = true;
  campState.tab = tab;
  campRedraw();
  $("#view").scrollTop = 0;
}

function campTabsBar(ov) {
  const count = ov.log?.sessions?.unassigned || 0;
  const current = CAMP_PARENT[campState.tab] || campState.tab;
  return h("div", { class: "tabs camp-tabs" }, CAMP_TABS.map(([k, label]) => h("button", {
    class: current === k ? "active" : "", onclick: () => campGo(k),
  }, label, k === "log" && count ? h("span", { class: "cur", title: `${count} phiên chưa gán`, text: `(${count})` }) : null)));
}

function campSubtabs(pairs) {
  return h("div", { class: "camp-switch" }, pairs.map(([k, label]) => h("button", {
    class: campState.tab === k ? "on" : "", onclick: () => campGo(k), text: label,
  })));
}

function campTabBody(ov) {
  const o = ov.overview;
  const tabs = {
    overview: () => campTabOverview(o), act: () => campTabAct(o), missed: () => campTabMissed(),
    rewards: () => campTabRewards(), battles: () => campTabBattles(), troops: () => campTabTroops(),
    timeline: () => campTabTimeline(), log: () => campTabLog(ov), record: () => campTabRecord(),
  };
  const parent = CAMP_PARENT[campState.tab] || campState.tab;
  return h("div", { class: "camp-tab" },
    parent === "battles" ? campSubtabs([["battles", "Lịch sử trận"], ["troops", "Mở khóa quân"]]) : null,
    parent === "record" ? campSubtabs([["record", "Thêm ghi nhận"], ["timeline", "Dòng thời gian"]]) : null,
    campState.tab === "missed" ? h("button", { class: "link camp-back", onclick: () => campGo("overview") }, "‹ Tổng quan") : null,
    (tabs[campState.tab] || tabs.overview)());
}

/* ================================================================ dashboard */

// A percentage only when the catalog is complete for the act (denominator.mode === "percent").
function campDenom(d, withBar) {
  if (!d) return h("span", { class: "faint", text: "–" });
  if (d.mode === "percent") {
    return h("div", { class: "camp-denom" },
      withBar ? h("div", { class: "progress" }, h("div", { style: `width:${Math.max(0, Math.min(100, Number(d.percent) || 0))}%` })) : null,
      h("span", { text: `${d.done}/${d.total} mục bắt buộc · ${fmt(d.percent, 1)}%` }));
  }
  return h("span", { class: "muted camp-count", text: `${d.confirmed_done ?? 0} đã xong · ${d.unknown ?? 0} chưa rõ` });
}

function campWho(o) {
  const cur = o.current || {};
  const fresh = o.freshness?.evidence || {};
  const area = cur.area_name || cur.area_id;
  const unassigned = campState.ov.log?.sessions?.unassigned || 0;
  const meta = [
    cur.source === "player" ? "Act do bạn chọn" : null,
    area ? `Gần nhất · ${area}` : "Chưa có dữ liệu khu vực",
    cur.at ? campTime(cur.at) : null,
    cur.furthest_act && cur.furthest_act !== cur.act ? `Xa nhất Act ${cur.furthest_act}` : null,
  ];
  return h("div", { class: "card camp-current" },
    h("div", {},
      h("div", { class: "camp-title", text: cur.act ? `Act ${cur.act}` : "Chưa xác định Act" }),
      h("div", { class: "muted", text: meta.filter(Boolean).join(" · ") })),
    h("div", { class: "camp-spacer" }),
    !fresh.log_events || unassigned
      ? h("button", { class: "btn primary", onclick: () => { campState.filters.sessions.status = "unassigned"; campGo("log"); } }, unassigned ? `Gán phiên chơi (${unassigned})` : "Nhập log game")
      : h("button", { class: "btn", onclick: () => campGo("log") }, "Cập nhật từ log"));
}

function campActCards(o) {
  const acts = o.acts || [];
  if (!acts.length) return empty("Danh mục chưa có Act nào.");
  const flag = (a, s, tone, label) => a.counts?.[s]
    ? h("span", { class: tone, title: CAMP_STATE_VI[s], text: `${a.counts[s]} ${label}` }) : null;
  return h("div", { class: "camp-acts" }, acts.map((a) => h("button", {
    class: `card camp-act-card${a.act === o.current?.act ? " current" : ""}`,
    onclick: () => { campResetFilters(); campState.act = a.act; campGo("act"); },
  },
  h("div", { class: "camp-act-name" }, a.name || `Act ${a.act}`, h("span", { text: "›" })),
  a.denominator?.mode === "counts" && a.objectives
    ? h("span", { class: "muted camp-count", text: `${a.objectives.done} đã xong · ${a.objectives.total} mục` })
    : campDenom(a.denominator, false),
  h("div", { class: "camp-flags" }, flag(a, "confirmed_missing", "error", "còn thiếu"),
    flag(a, "reward_pending", "warntext", "cần kiểm tra thưởng"), flag(a, "needs_verification", "warntext", "cần xác nhận"),
    flag(a, "detected", "camp-seen", "đã ghé")))));
}

function campRecGroup(r) {
  const gap = r.confirmed_gap ?? (r.kind === "missing_reward");
  if (gap) return ["gap", "bad", "Còn thiếu (đã xác nhận)"];
  if (CAMP_CHECK_KINDS.has(r.kind)) return ["check", "warn", campLabel(CAMP_REC_VI, r.kind)];
  return ["todo", "info", campLabel(CAMP_REC_VI, r.kind)];
}

function campRecCard(r) {
  const [group, tone, label] = campRecGroup(r);
  const d = r.destination || {};
  const where = d.area_name || d.location;
  const meta = [r.act ? `Act ${r.act}` : null, r.category ? campLabel(CAMP_CATEGORY_VI, r.category) : null,
    where && where !== r.name ? where : null];
  return h("button", { class: `card camp-rec camp-${group}`, onclick: () => campOpen(r.objective_id),
    title: campReason(r.reason_code) || r.reason || "" },
    h("div", { class: "row" },
      h("span", { class: "camp-name", text: r.name || r.objective_id }),
      h("span", { class: `pill ${tone}`, text: label })),
    h("div", { class: "muted", text: meta.filter(Boolean).join(" · ") }),
    (r.rewards || []).length ? h("div", { class: "small", text: r.rewards.map(campRewardText).join(" · ") }) : null,
    (r.prerequisites_open_names || []).length
      ? h("div", { class: "small warntext", text: `Cần làm trước · ${r.prerequisites_open_names.join(", ")}` }) : null);
}

function campRewardTotals(totals) {
  const rows = Object.entries(totals || {});
  if (!rows.length) return h("div", { class: "muted small", text: "Danh mục chưa có phần thưởng vĩnh viễn nào." });
  const n = (v) => (v ? fmt(v, 1) : "–");
  return h("table", { class: "list compact camp-totals" },
    h("tr", {}, ["Loại", "Đã nhận", "Chưa thấy nhận", "Còn thiếu", "Chưa rõ", "Tổng đã nhận", "Tổng còn thiếu"].map((t) => h("th", { text: t }))),
    rows.map(([type, t]) => h("tr", {},
      h("td", { text: campLabel(CAMP_REWARD_TYPE_VI, type) }), h("td", { text: n(t.claimed) }),
      h("td", { class: t.pending ? "warntext" : "", text: n(t.pending) }), h("td", { class: t.missing ? "error" : "", text: n(t.missing) }),
      h("td", { class: "faint", text: n(t.unknown) }), h("td", { text: n(t.amount_claimed) }), h("td", { text: n(t.amount_missing) }))));
}

function campPobHint(pob) {
  if (!pob) {
    return h("div", { class: "faint small camp-line", text: "Chưa có bản Save PoB khớp nhân vật và league." });
  }
  const parts = [`lv ${pob.level ?? "?"}`, `${pob.passives_allocated ?? "?"} passive đã cộng`];
  if (pob.ascendancy_allocated !== null && pob.ascendancy_allocated !== undefined) parts.push(`${pob.ascendancy_allocated} điểm thăng hoa`);
  if (pob.points_beyond_levels !== null && pob.points_beyond_levels !== undefined) {
    parts.push(`${pob.points_beyond_levels} điểm passive ngoài số điểm theo cấp`);
  }
  return h("div", { class: "card camp-pob small" },
    `Bản Save PoB ${ago(pob.saved_at)} · ${parts.join(" · ")}`);
}

function campWarnings(o) {
  const out = [];
  const ids = o.unknown_ids || [];
  if (ids.length) {
    out.push(h("div", { class: "card warnbox small" },
      h("span", { class: "warntext", text: `${ids.length} mã trong bằng chứng không có trong danh mục patch này` }),
      h("span", { class: "faint", text: ` (được giữ lại, không tính): ${ids.slice(0, 12).join(", ")}${ids.length > 12 ? "…" : ""}` })));
  }
  if ((o.other_characters_in_sessions || []).length) {
    out.push(h("div", { class: "card warnbox small" },
      h("span", { class: "warntext", text: "Phiên log đã gán có dòng lên cấp của nhân vật khác: " }),
      o.other_characters_in_sessions.join(", "), h("span", { class: "faint", text: ". Kiểm tra lại việc gán ở tab Log game." })));
  }
  return out;
}

function campTabOverview(o) {
  const review = o.review || [];
  const fresh = (o.freshness || {}).evidence || {};
  const gaps = o.missing_rewards || [];
  const next = (o.next_actions || []).filter((r) => r.kind !== "missing_reward" && r.kind !== "verify");
  // Surface actionable steps before ones that still have open prerequisites.
  next.sort((a, b) => Number(!!a.prerequisites_open?.length) - Number(!!b.prerequisites_open?.length));
  const count = o.counts?.confirmed_gaps ?? gaps.length;
  return h("div", {},
    campWarnings(o),
    campWho(o),
    section("Tiến độ theo Act", o.coverage?.denominator?.mode === "percent" ? null : "Danh mục chưa đầy đủ nên chưa tính phần trăm",
      campActCards(o),
      h("div", { class: "muted camp-note", text: "Đã ghé chỉ cho biết bạn đã vào khu vực. Chọn một Act để xác nhận nhiệm vụ hoặc phần thưởng." })),
    review.length ? section("Cần xác nhận", `${review.length} mục có ghi nhận mâu thuẫn`,
      h("div", { class: "row" }, review.map((r) => h("button", { class: "chip toggle", onclick: () => campOpen(r.id) }, r.name || r.id)))) : null,
    gaps.length ? section("Phần thưởng còn thiếu", `${count} đã xác nhận`,
      h("div", { class: "camp-recs" }, gaps.slice(0, 3).map(campRecCard))) : null,
    section("Việc nên làm tiếp", "Chọn mục để cập nhật trạng thái",
      next.length ? h("div", { class: "camp-recs" }, next.slice(0, 3).map(campRecCard))
        : h("div", { class: "muted", text: "Chưa có gợi ý. Bạn có thể chọn Act hiện tại hoặc gán phiên chơi từ log." }),
      h("div", { class: "row camp-links" },
        h("button", { class: "link", onclick: () => campGo("missed") }, "Xem tất cả gợi ý và mục còn thiếu ›"),
        h("button", { class: "link", onclick: () => campGo("rewards") }, "Kiểm tra phần thưởng ›"))),
    h("div", { class: "camp-foot muted small" },
      campDenom(o.coverage?.denominator, true),
      h("span", { text: `${fresh.log_events ?? 0} sự kiện log · ${fresh.observations ?? 0} ghi nhận` }),
      o.character_level ? h("span", { text: `Lần lên cấp gần nhất trong log · Lv ${o.character_level}` }) : null));
}

/* ================================================================ act drilldown */

function campResetFilters() {
  clearTimeout(campSearchTimer);
  campState.actFilters = { categories: [], state: "", mandatory: "", query: "" };
}

function campTabAct(o) {
  const acts = o.acts || [];
  if (!acts.length) return empty("Danh mục chưa có Act nào.");
  if (!acts.some((a) => a.act === campState.act)) {
    const cur = o.current?.act;
    campState.act = acts.some((a) => a.act === cur) ? cur : acts[0].act;
  }
  const row = acts.find((a) => a.act === campState.act);
  const listEl = campState.actListEl = h("div", { class: "camp-list" });
  const view = h("div", {},
    h("div", { class: "tabs camp-act-tabs" }, acts.map((a) => h("button", {
      class: a === row ? "active" : "", text: a.name || `Act ${a.act}`,
      onclick: () => { campState.act = a.act; campRedraw(); },
    }))),
    campActFilters(),
    listEl,
    h("details", { class: "camp-sub muted small" },
      h("summary", { text: `Danh mục ${row.name || "Act " + row.act}` }),
      Object.entries(row.coverage || {}).map(([cat, st]) => h("div", {
        text: `${campLabel(CAMP_CATEGORY_VI, cat)} · ${campLabel(CAMP_COVERAGE_VI, st)}`,
      }))));
  campDrawActList();
  return view;
}

let campSearchTimer = null;

function campActFilters() {
  const f = campState.actFilters;
  const reload = () => { campState.actCache = null; campDrawActList(); };
  const chips = CAMP_CATEGORIES.map(([k, label]) => h("button", {
    class: `chip toggle${f.categories.includes(k) ? " on" : ""}`,
    onclick: (e) => {
      f.categories = f.categories.includes(k) ? f.categories.filter((x) => x !== k) : [...f.categories, k];
      e.currentTarget.classList.toggle("on");
      reload();
    },
  }, label));
  const counts = campState.ov.overview.acts.find((a) => a.act === campState.act)?.counts || {};
  const states = Object.entries(CAMP_STATE_VI).filter(([k]) => counts[k] || k === f.state)
    .map(([k, label]) => [k, `${label} (${counts[k] || 0})`]);
  const stateSel = campSelect([["", "Mọi trạng thái"], ...states], f.state,
    (v) => { f.state = v; campState.actCache = null; campRedraw(); });
  const mandSel = campSelect([["", "Bắt buộc + tùy chọn"], ["true", "Chỉ bắt buộc"], ["false", "Chỉ tùy chọn"]], f.mandatory,
    (v) => { f.mandatory = v; reload(); });
  const q = h("input", {
    type: "text", placeholder: "Tìm tên hoặc nơi…", value: f.query,
    oninput: (e) => {
      clearTimeout(campSearchTimer);
      f.query = e.target.value;
      campSearchTimer = setTimeout(() => { if (q.isConnected) reload(); }, 200);
    },
  });
  const clear = h("button", {
    class: "btn small",
    onclick: () => { campResetFilters(); campRedraw(); },
  }, "Bỏ lọc");
  return h("div", { class: "camp-filters" },
    h("div", { class: "toolbar" }, q, stateSel, mandSel, clear),
    h("details", { open: f.categories.length > 0 },
      h("summary", { class: "muted", text: "Lọc theo loại mục tiêu" }), h("div", { class: "camp-line" }, chips)));
}

function campDrawActList() {
  const el = campState.actListEl;
  if (!el) return;
  const f = campState.actFilters;
  const filters = {
    categories: f.categories.length ? f.categories : null, states: f.state ? [f.state] : null,
    mandatory: f.mandatory === "" ? null : f.mandatory === "true", query: f.query || null,
  };
  const sig = JSON.stringify([campState.scopeId, campState.act, filters]);
  let c = campState.actCache;
  if (!c || c.sig !== sig) {
    c = campState.actCache = { sig, data: null, error: null };
    c.promise = api("campaign_act", campState.scopeId, campState.act, filters)
      .then((d) => { c.data = d; }).catch((e) => { c.error = e; });
  }
  const paint = () => {
    if (campState.actCache !== c || campState.actListEl !== el) return;
    if (c.error) el.replaceChildren(campErr("Không tải được Act", c.error, () => { campState.actCache = null; campDrawActList(); }));
    else if (c.data) el.replaceChildren(campActTable(c.data.objectives || []));
    else el.replaceChildren(campLoading("Đang tải danh sách…"));
  };
  paint();
  if (!c.data && !c.error) c.promise.then(paint);
}

function campActTable(items) {
  if (!items.length) return h("div", { class: "card muted small", text: "Không có mục nào khớp bộ lọc." });
  return h("div", {},
    h("div", { class: "faint small list-meta", text: `${items.length} mục` }),
    h("table", { class: "list camp-table camp-objectives" },
      h("tr", {}, ["Mục tiêu", "Khu vực", "Trạng thái", "Phần thưởng"].map((t) => h("th", { text: t }))),
      items.map(campActRow)));
}

function campActRow(o) {
  const location = o.location || (o.areas || []).filter(Boolean).join(", ");
  return h("tr", { class: "camp-row", onclick: () => campOpen(o.id) },
    h("td", {}, h("button", { class: "link camp-name", text: o.name || o.id }),
      h("div", { class: "muted small", text: `${campLabel(CAMP_CATEGORY_VI, o.category)} · ${campMandatory(o.mandatory)}` })),
    h("td", { text: location || "–" }),
    h("td", {}, campStatePill(o.state)),
    h("td", { class: "small", text: (o.rewards || []).map(campRewardText).join(" · ") || "–" }));
}

// Keep the originating tab, filters and scroll position when inspecting an objective.
async function campOpen(oid) {
  const dialog = h("dialog", { class: "camp-detail", "aria-label": "Chi tiết mục tiêu" });
  const close = h("button", { class: "btn small", onclick: () => dialog.close() }, "Đóng");
  const body = h("div", {}, campLoading("Đang tải chi tiết…"));
  dialog.append(close, body);
  dialog.addEventListener("close", () => dialog.remove());
  campState.root.append(dialog);
  dialog.showModal();
  try {
    const data = await api("campaign_objective", campState.scopeId, oid);
    if (dialog.isConnected) body.replaceChildren(campDetailCard(data));
  } catch (e) {
    body.replaceChildren(campErr("Không tải được chi tiết", e, () => { dialog.close(); campOpen(oid); }));
  }
}

function campDetailCard(o) {
  const areas = (o.areas || []).filter((a) => a && a !== o.location);
  const meta = [o.act ? `Act ${o.act}` : "Ngoài Act", campLabel(CAMP_CATEGORY_VI, o.category), campMandatory(o.mandatory), o.location];
  return h("div", { class: "card camp-detail-card" },
    h("div", { class: "row" }, h("div", { class: "camp-title", text: o.name || o.id }), campStatePill(o.state)),
    h("div", { class: "small muted", text: meta.filter(Boolean).join(" · ") }),
    areas.length ? h("div", { class: "small faint", text: `Khu vực: ${areas.join(", ")}` }) : null,
    (o.reasons || []).length ? h("div", { class: "small camp-line", text: `Vì sao: ${o.reasons.map(campReason).join("; ")}` }) : null,
    (o.conflicts || []).length ? h("div", { class: "small warntext", text: o.conflicts.map(campReason).join("; ") }) : null,
    o.category === "conquerors_mission" && (o.area_ids || []).some((a) => a.startsWith("Conquerors_"))
      ? h("div", { class: "camp-line" }, h("button", { class: "btn small", onclick: () => bfOpenFromCampaign(campState.scopeId, o.id) },
        "Chuẩn bị trận · Trận đánh")) : null,
    campCorrections(o),
    campDetailFacts(o),
    h("details", { class: "camp-sub" },
      h("summary", { text: `Bằng chứng (${o.evidence?.length || 0}) và nguồn` }),
      campEvidenceList(o.evidence), campSources(o)));
}

function campDetailFacts(o) {
  const rewards = o.rewards || [];
  return h("div", { class: "camp-sub" },
    h("div", { class: "small" },
      rewards.length ? [h("span", { text: campLabel(CAMP_REWARD_STATE_VI, o.reward_state) }), h("div", {}, rewards.map(campRewardChip))]
        : h("span", { class: "faint", text: "Không có phần thưởng" })),
    (o.troop_unlocks || []).length ? h("div", { class: "small", text: `Mở khóa quân: ${o.troop_unlocks.join(", ")}` }) : null,
    (o.prerequisites || []).length ? h("div", { class: "small", text: `Cần trước: ${o.prerequisites.map(campObjName).join(", ")}` }) : null,
    CAMP_COMBAT.has(o.category) ? h("div", { class: "small", text: `Lần đánh: ${campAttempts(o.attempts)}` }) : null,
    o.first_seen || o.last_seen ? h("div", { class: "small faint" }, "Thấy lần đầu ", campTimeNode(o.first_seen, false, true),
      " · gần nhất ", campTimeNode(o.last_seen, false, true)) : null,
    o.notes ? h("div", { class: "small faint pre", text: o.notes }) : null,
    h("div", { class: "small faint", text: `Độ tin cậy của danh mục cho mục này: ${campLabel(CAMP_CONF_VI, o.confidence)}` }));
}

function campCorrections(o) {
  const rewards = o.rewards || [];
  const statuses = CAMP_CORRECT.filter(([k]) => (k !== "victory" && k !== "defeat") || CAMP_COMBAT.has(o.category))
    .filter(([k]) => !k.startsWith("reward") || rewards.length);
  const rewardSel = rewards.length > 1 ? h("select", { title: "Áp dụng cho phần thưởng nào khi sửa trạng thái nhận thưởng" },
    campOpt("", "Mọi phần thưởng của mục", true), rewards.map((r) => campOpt(r.id, campRewardText(r), false))) : null;
  const note = h("input", { type: "text", placeholder: "Ghi chú (tùy chọn)" });
  const button = ([k, label]) => h("button", {
    class: "btn small", onclick: async (e) => {
      const rid = k.startsWith("reward") ? (rewardSel ? rewardSel.value : rewards[0] && rewards[0].id) || null : null;
      const r = await campDo(e.currentTarget, () => api("campaign_correct", campState.scopeId, o.id, k, rid, note.value.trim() || null));
      if (r) campChanged(`Đã ghi: ${o.name} · ${label} (hoàn tác được)`);
    },
  }, label);
  const actionIds = (o.evidence || []).filter((e) => e.action_id && !e.revoked_at).map((e) => e.action_id);
  const last = actionIds.length ? Math.max(...actionIds) : null;
  return h("div", { class: "camp-sub" },
    h("div", { class: "camp-subhead", text: "Chọn trạng thái để lưu ngay" }),
    h("div", { class: "row camp-line" }, statuses.filter(([k]) => !k.startsWith("reward")).map(button)),
    rewards.length ? h("div", { class: "row camp-line" }, rewardSel, statuses.filter(([k]) => k.startsWith("reward")).map(button)) : null,
    h("div", { class: "row camp-line" }, note, h("span", { class: "muted small", text: "Có thể hoàn tác sau khi lưu." })),
    last ? h("button", { class: "btn small camp-line", onclick: (e) => campUndo(last, e.currentTarget) }, "Hoàn tác thao tác gần nhất của mục này") : null);
}

function campKindText(e) {
  if (e.kind === "character_level" && e.value) return `Lên cấp ${e.value}`;
  if (e.kind === "choice_made" && e.value) return `Đã chọn ${e.value}`;
  return campLabel(CAMP_KIND_VI, e.kind);
}

function campEvTime(e) {
  return e.observed_at ? campTimeNode(e.observed_at, e.tz_certain, true) : campTimeNode(e.recorded_at, true, true);
}

function campEvidenceList(evs) {
  if (!evs || !evs.length) return h("div", { class: "camp-sub small muted", text: "Chưa có bằng chứng nào cho mục này." });
  return h("div", { class: "camp-sub" },
    h("div", { class: "camp-subhead", text: `Bằng chứng (${evs.length})` }),
    h("table", { class: "list compact camp-ev" }, evs.map((e) => h("tr", { class: e.revoked_at ? "camp-revoked" : "" },
      h("td", { class: "small" }, campEvTime(e)),
      h("td", { class: "small" }, h("div", { text: campKindText(e) }),
        e.reward_id ? h("div", { class: "faint", text: e.reward_id }) : null,
        e.area_name ? h("div", { class: "faint", text: e.area_name }) : null,
        e.note ? h("div", { class: "faint", text: e.note }) : null),
      h("td", { class: "small" }, h("span", { class: "pill muted", text: campLabel(CAMP_SOURCE_VI, e.source) })),
      h("td", { class: "small", text: `tin cậy ${campLabel(CAMP_CONF_VI, e.confidence)}` }),
      h("td", { class: "small" }, e.is_correction ? h("span", { class: "pill info", text: "Bạn sửa" }) : null,
        e.revoked_at ? h("span", { class: "camp-undone", title: campTime(e.revoked_at), text: "đã hoàn tác" }) : null)))));
}

function campSources(o) {
  const src = o.sources || [];
  if (!src.length) return null;
  return h("div", { class: "camp-sub" },
    h("div", { class: "camp-subhead", text: "Nguồn của danh mục" }),
    src.map((s) => h("div", { class: "small camp-src" },
      s.url ? h("button", { class: "link", title: s.url, onclick: () => api("open_url", s.url).catch((e) => toast(e.message, true)) }, s.title || s.id)
        : h("span", { text: s.title || s.id }),
      h("span", { class: "faint", text: [s.kind, s.verified ? `kiểm tra ${s.verified}` : null].filter(Boolean).map((x) => ` · ${x}`).join("") }))));
}

/* ================================================================ lists: missed, rewards, battles, troops, timeline */

function campActOptions(first) {
  const acts = (campState.ov.overview.acts || []).map((a) => [a.act, a.name || `Act ${a.act}`]);
  return [["", first], ...acts];
}

function campRecSections(items, emptyGap) {
  const groups = { gap: [], check: [], todo: [] };
  items.forEach((r) => groups[campRecGroup(r)[0]].push(r));
  return [
    section("Còn thiếu (đã xác nhận)", `${groups.gap.length}`, groups.gap.length
      ? h("div", { class: "grid cols-2" }, groups.gap.map(campRecCard)) : h("div", { class: "muted small", text: emptyGap })),
    groups.check.length ? section("Nên kiểm tra", `${groups.check.length} · chưa có bằng chứng là thiếu`,
      h("div", { class: "grid cols-2" }, groups.check.map(campRecCard))) : null,
    groups.todo.length ? section("Việc còn mở", `${groups.todo.length}`, h("div", { class: "grid cols-2" }, groups.todo.map(campRecCard))) : null,
  ];
}

function campTabMissed() {
  const f = campState.filters.missed;
  const set = (k) => (v) => { f[k] = v; campRedraw(); };
  const checks = h("input", { type: "checkbox", onchange: (e) => set("checks")(e.target.checked) });
  checks.checked = f.checks;
  const filters = { act: f.act === "" ? null : Number(f.act), categories: f.category ? [f.category] : null, include_checks: f.checks };
  return h("div", {},
    h("div", { class: "toolbar" },
      campSelect(campActOptions("Mọi Act"), f.act, set("act")),
      campSelect([["", "Mọi loại"], ...CAMP_CATEGORIES], f.category, set("category")),
      h("label", { class: "row small" }, checks, "Kiểm tra thêm thưởng ở Act đã qua")),
    campPaged("missed", JSON.stringify([campState.scopeId, filters]),
      (cursor) => api("campaign_missed", campState.scopeId, filters, cursor, 50),
      (c, more) => h("div", {}, campRecSections(c.items, "Không có mục nào được xác nhận là còn thiếu."), campMore(c, more))));
}

function campRewardRow(r) {
  return h("tr", { class: "camp-row", onclick: () => campOpen(r.objective_id) },
    h("td", {}, h("button", { class: "link camp-name", text: campRewardText(r) }), h("div", { class: "faint small", text: campLabel(CAMP_REWARD_TYPE_VI, r.type) })),
    h("td", { class: "small" }, h("div", { text: r.objective_name || r.objective_id }),
      h("div", { class: "faint", text: [r.act ? `Act ${r.act}` : null, r.location].filter(Boolean).join(" · ") })),
    h("td", { class: "small faint", text: r.choice_group ? "chọn một trong nhóm" : "" }));
}

function campRewardSection(title, meta, rows) {
  if (!rows.length) return null;
  return section(title, meta, h("table", { class: "list camp-table" },
    h("tr", {}, ["Phần thưởng", "Nguồn", ""].map((t) => h("th", { text: t }))), rows.map(campRewardRow)));
}

function campPobRewards(pob) {
  const rows = pob?.quest_rewards || [];
  const enabled = rows.filter((r) => r.enabled === true);
  const selected = new Set();
  const scopeId = campState.scopeId;
  const save = h("button", { class: "btn small", disabled: true, onclick: async (e) => {
    const result = await campDo(e.currentTarget, () => api("campaign_import_pob_rewards", scopeId, pob.snapshot_id, [...selected]));
    if (result) await campChanged(result.added ? `Đã ghi ${result.added} phần thưởng từ PoB` : "Phần thưởng đã được ghi trước đó");
    save.disabled = !selected.size;
  } }, "Ghi đã nhận");
  const table = h("table", { class: "list camp-table" },
    h("tr", {}, ["Ghi", "Phần thưởng", "Quest Rewards trong PoB"].map((text) => h("th", { text }))),
    rows.map((r) => {
      const claimed = r.tracker_state === "claimed";
      const label = r.enabled === null ? "Giá trị chưa nhận diện" : r.enabled ? (r.explicit ? "Đang bật" : "Bật mặc định") : "Đang tắt";
      return h("tr", {},
        h("td", {}, claimed ? h("span", { class: "faint small", text: "Đã ghi" }) : r.enabled === true ? h("input", {
          type: "checkbox", "aria-label": `Ghi ${campRewardText(r)} · ${r.objective_name}`, onchange: (e) => {
            if (e.target.checked) selected.add(r.reward_id);
            else selected.delete(r.reward_id);
            save.disabled = !selected.size;
          },
        }) : null),
        h("td", {}, h("div", { text: campRewardText(r) }),
          h("button", { class: "link small", text: `Act ${r.act} · ${r.objective_name}`, onclick: () => campOpen(r.objective_id) })),
        h("td", { class: "small", text: label }));
    }));
  return h("details", { class: "camp-totals-panel" },
    h("summary", { text: `Quest Rewards trong PoB${rows.length ? ` · ${enabled.length} bonus đang bật` : ""}` }),
    campPobHint(pob),
    rows.length ? h("div", {}, h("div", { class: "row camp-line" },
      h("span", { class: "muted small", text: "Chọn mục bạn đã nhận trong game." }), save), table)
      : pob ? h("div", { class: "muted small camp-line", text: "Bản Save này chưa có Quest Rewards để đối chiếu." }) : null);
}

function campTabRewards() {
  const f = campState.filters.rewards;
  return h("div", {},
    h("div", { class: "toolbar" }, campSelect([["", "Mọi loại thưởng"], ...CAMP_REWARD_TYPES], f.type, (v) => { f.type = v; campRedraw(); })),
    campPaged("rewards", JSON.stringify([campState.scopeId, f.type]),
      (cursor) => api("campaign_rewards", campState.scopeId, f.type || null, cursor, 50),
      (c, more) => {
        const rest = c.items.filter((r) => !r.confirmed_gap);
        const gaps = c.items.filter((r) => r.confirmed_gap);
        return h("div", {},
          h("details", { class: "camp-totals-panel" },
            h("summary", { text: "Tổng tất cả phần thưởng" }), campRewardTotals(c.res.totals)),
          campPobRewards(c.res.pob),
          campRewardSection("Còn thiếu (đã xác nhận)", `${gaps.length}`, gaps),
          campRewardSection("Nên kiểm tra · đã xong, chưa thấy nhận", null, rest.filter((r) => r.state === "pending")),
          campRewardSection("Chưa rõ đã nhận hay chưa", "Chọn một dòng để xác nhận", rest.filter((r) => r.state !== "pending")),
          c.items.length ? null : h("div", { class: "muted small", text: "Không còn phần thưởng vĩnh viễn nào thiếu hoặc chưa rõ." }),
          campMore(c, more));
      }));
}

function campBattleTable(items) {
  if (!items.length) return h("div", { class: "muted small", text: "Chưa có trận Conquerors nào trong bằng chứng." });
  const tone = (o) => (o === "victory" ? "camp-ok" : o === "defeat" ? "error" : "muted");
  return h("table", { class: "list camp-table" },
    h("tr", {}, ["Thời gian", "Trận", "Kết quả", "Nguồn"].map((t) => h("th", { text: t }))),
    items.map((i) => h("tr", { class: i.objective_id ? "camp-row" : "", onclick: i.objective_id ? () => campOpen(i.objective_id) : null },
      h("td", { class: "small" }, campTimeNode(i.time, i.tz_certain, true)),
      h("td", {}, h("div", { text: i.mission || i.area_name || i.area_id || "?" }),
        i.in_catalog ? null : h("div", { class: "faint small", text: "khu vực chưa có trong danh mục" })),
      h("td", { class: `small ${tone(i.outcome)}`, text: campLabel(CAMP_OUTCOME_VI, i.outcome) }),
      h("td", { class: "small", text: campLabel(CAMP_SOURCE_VI, i.source) }))));
}

function campTabBattles() {
  return h("div", {},
    h("div", { class: "faint small camp-line", text: "Chọn một trận để ghi thắng hoặc thua. Log chỉ cho biết bạn đã vào trận." }),
    campPaged("battles", String(campState.scopeId), (cursor) => api("campaign_battles", campState.scopeId, cursor, 50), (c, more) => {
      const names = {};
      c.items.forEach((i) => { if (i.objective_id && i.mission) names[i.objective_id] = i.mission; });
      const tried = Object.entries(c.res.missions || {}).filter(([, a]) => a && (a.attempts || a.victories || a.defeats));
      return h("div", {},
        tried.length ? h("div", { class: "camp-line" }, tried.map(([oid, a]) => h("button", { class: "chip toggle", onclick: () => campOpen(oid) },
          `${names[oid] || campObjName(oid)}: ${campAttempts(a)}`))) : null,
        campBattleTable(c.items),
        campMore(c, more));
    }));
}

function campTroopTable(items) {
  return h("table", { class: "list camp-table" },
    h("tr", {}, ["Mục", "Nơi", "Trạng thái", "Quân mở được", "Lần đánh"].map((t) => h("th", { text: t }))),
    items.map((o) => {
      const troops = [...(o.troop_unlocks || []), ...(o.rewards || []).filter((r) => r.type === "troop_unlock").map(campRewardText)];
      return h("tr", { class: "camp-row", onclick: () => campOpen(o.id) },
        h("td", {}, h("div", { text: o.name || o.id }),
          h("div", { class: "faint small", text: `Act ${o.act ?? "?"} · ${campLabel(CAMP_CATEGORY_VI, o.category)}` })),
        h("td", { class: "small", text: o.location || (o.areas || []).filter(Boolean).join(", ") || "–" }),
        h("td", {}, campStatePill(o.state)),
        h("td", { class: "small", text: troops.join(", ") || "–" }),
        h("td", { class: "small", text: campAttempts(o.attempts) }));
    }));
}

function campTabTroops() {
  return campPaged("troops", String(campState.scopeId), (cursor) => api("campaign_troops", campState.scopeId, cursor, 50), (c, more) => {
    const gaps = c.items.filter((o) => o.confirmed_gap);
    const rest = c.items.filter((o) => !o.confirmed_gap);
    return h("div", {},
      h("div", { class: "faint small camp-line", text: "Mục mở khóa quân chưa có bằng chứng đã nhận. Mục chưa rõ không có nghĩa là bạn đã bỏ lỡ." }),
      section("Còn thiếu (đã xác nhận)", `${gaps.length}`, gaps.length ? campTroopTable(gaps) : h("div", { class: "muted small", text: "Không có." })),
      rest.length ? section("Chưa có bằng chứng · nên kiểm tra", `${rest.length}`, campTroopTable(rest)) : null,
      c.items.length ? null : h("div", { class: "muted small", text: "Đã có bằng chứng nhận mọi mở khóa quân trong danh mục." }),
      campMore(c, more));
  });
}

function campTimelineTable(items) {
  if (!items.length) return h("div", { class: "muted small", text: "Chưa có sự kiện nào khớp bộ lọc." });
  return h("table", { class: "list camp-table" },
    h("tr", {}, ["Thời gian", "Act", "Sự kiện", "Mục / khu vực", "Nguồn", "Tin cậy", ""].map((t) => h("th", { text: t }))),
    items.map((e) => h("tr", {
      class: `${e.revoked_at ? "camp-revoked" : ""}${e.objective_id ? " camp-row" : ""}`,
      onclick: e.objective_id ? () => campOpen(e.objective_id) : null,
    },
    h("td", { class: "small" }, campEvTime(e)),
    h("td", { class: "small", text: e.act ? String(e.act) : "–" }),
    h("td", { class: "small", text: campKindText(e) }),
    h("td", { class: "small" }, h("div", { text: e.objective_name || e.area_name || e.objective_id || e.area_id || "–" }),
      e.note ? h("div", { class: "faint", text: e.note }) : null),
    h("td", { class: "small", text: campLabel(CAMP_SOURCE_VI, e.source) }),
    h("td", { class: "small", text: campLabel(CAMP_CONF_VI, e.confidence) }),
    h("td", { class: "small" }, e.is_correction ? h("span", { class: "pill info", text: "Bạn sửa" }) : null,
      e.revoked_at ? h("span", { class: "camp-undone", text: "đã hoàn tác" }) : null))));
}

function campTabTimeline() {
  const f = campState.filters.timeline;
  const set = (k) => (v) => { f[k] = v; campRedraw(); };
  const filters = { kinds: f.kind ? [f.kind] : null, sources: f.source ? [f.source] : null, act: f.act === "" ? null : Number(f.act) };
  return h("div", {},
    h("div", { class: "toolbar" },
      campSelect([["", "Mọi loại sự kiện"], ...CAMP_KINDS], f.kind, set("kind")),
      campSelect([["", "Mọi nguồn"], ...Object.entries(CAMP_SOURCE_VI)], f.source, set("source")),
      campSelect(campActOptions("Mọi Act"), f.act, set("act"))),
    campPaged("timeline", JSON.stringify([campState.scopeId, filters]),
      (cursor) => api("campaign_timeline", campState.scopeId, filters, cursor, 50),
      (c, more) => h("div", {}, campTimelineTable(c.items), campMore(c, more))));
}

/* ================================================================ Client.txt */

function campTabLog(ov) {
  return h("div", {},
    campLogFile(ov.log || {}),
    campLogSessions(ov));
}

function campFollowLine(follow) {
  if (!follow.running) return null;
  return h("div", { class: "small camp-line" }, h("span", { class: "pill ok live", text: "Đang theo dõi" }),
    follow.last_import_at ? ` lần đọc gần nhất ${ago(follow.last_import_at)}` : "",
    follow.last_result && follow.last_result.new_events ? ` · ${follow.last_result.new_events} sự kiện mới` : "");
}

function campLogFile(log) {
  const follow = log.follow || {};
  const latest = (log.files || []).find((f) => f.path === log.configured_path);
  const toggle = h("input", {
    type: "checkbox", disabled: !log.configured_path,
    onchange: async (e) => {
      const on = e.target.checked;
      const r = await campDo(e.target, () => api("campaign_follow", on));
      if (r === undefined) { e.target.checked = !on; return; }
      campChanged(on ? "Đang theo dõi Client.txt khi app mở" : "Đã tắt theo dõi");
    },
  });
  toggle.checked = Boolean(follow.running);
  return h("div", { class: "card camp-file" },
    h("div", { class: "row" }, h("span", { class: "muted", text: "Đang dùng:" }), h("span", { class: "path", text: log.configured_path || "chưa chọn" })),
    latest ? h("div", { class: "faint small camp-line", text: `Lần đọc gần nhất ${ago(latest.last_import_at || latest.first_import_at)} · đã đọc ${campSize(latest.offset)} / ${campSize(latest.size_seen)} · ${fmt(log.events)} sự kiện` }) : null,
    h("div", { class: "row camp-line" },
      h("button", { class: "btn primary", disabled: !log.configured_path || (campState.logResult && campState.logResult.busy), onclick: () => campLogImport() }, "Đọc log"),
      h("button", { class: "btn", onclick: (e) => campLogChoose(e.currentTarget) }, "Chọn file…"),
      h("label", { class: "row small", title: "Đọc phần mới của Client.txt vài giây một lần, chỉ khi app đang mở" }, toggle, "Theo dõi khi app mở")),
    campFollowLine(follow),
    follow.error ? h("div", { class: "error small", text: `Theo dõi lỗi: ${follow.error}` }) : null,
    campState.logResult ? campLogResult(campState.logResult) : null,
    campLogCandidates());
}

function campLogResult(r) {
  if (r.busy) return campLoading("Đang đọc log…");
  if (r.error) return h("div", { class: "error small camp-line", text: `Không đọc được log: ${r.error}` });
  const parts = [`${fmt(r.new_events)} sự kiện mới`, `${fmt(r.duplicates)} trùng (đã có)`];
  if (r.restarted) parts.push(campLabel(CAMP_RESTART_VI, r.restarted));
  if (r.partial_line) parts.push("dòng cuối chưa ghi xong, sẽ đọc tiếp lần sau");
  if ((r.sessions || []).length) parts.push(`${r.sessions.length} phiên có sự kiện mới`);
  return h("div", { class: "small camp-line" }, h("span", { class: "pill ok", text: "Đã đọc" }), " ", parts.join(" · "),
    r.new_events ? h("div", { class: "faint", text: "Sự kiện chỉ được tính khi phiên của nó được gán cho nhân vật (danh sách phiên bên dưới)." }) : null);
}

async function campLogImport() {
  campState.logResult = { busy: true };
  campRedraw();
  try {
    campState.logResult = await api("campaign_log_import", null);
  } catch (e) {
    campState.logResult = { error: e.message };
  }
  await campChanged();
}

async function campLogChoose(btn) {
  const r = await campDo(btn, () => api("campaign_log_choose"));
  if (r) { campState.logResult = campState.logCandidates = null; campChanged(`Đã chọn ${r.path}`); }
}

async function campLogDiscover() {
  campState.logCandidates = { busy: true };
  campRedraw();
  try {
    campState.logCandidates = { items: await api("campaign_log_discover") };
  } catch (e) {
    campState.logCandidates = { error: e };
  }
  campRedraw();
}

function campLogCandidates() {
  const c = campState.logCandidates;
  const find = h("button", { class: "btn small", disabled: Boolean(c && c.busy), onclick: () => campLogDiscover() },
    c ? "Tìm lại" : "Tìm Client.txt trên máy");
  let body = h("div", { class: "faint small camp-line", text: "Tìm theo game đang chạy, thư viện Steam và thư mục cài đặt thường gặp." });
  if (c && c.busy) body = campLoading("Đang tìm Client.txt…");
  else if (c && c.error) body = campErr("Không tìm được", c.error);
  else if (c && c.items) body = campCandidateTable(c.items);
  return h("details", { class: "camp-line", open: !campState.ov.log?.configured_path || Boolean(c) },
    h("summary", { class: "muted small", text: "Tìm Client.txt và cách đọc log" }),
    h("div", { class: "muted small camp-line", text: "Ứng dụng chỉ đọc Client.txt trên máy khi bạn bấm Đọc log hoặc bật theo dõi. Không lưu chat." }),
    h("div", { class: "row camp-line" }, find, body));
}

function campCandidateTable(items) {
  if (!items.length) return h("div", { class: "muted small camp-line", text: "Không thấy Client.txt nào. Dùng \"Chọn file…\"." });
  const configured = (campState.ov.log || {}).configured_path;
  const use = (c) => h("button", {
    class: "btn small", onclick: async (e) => {
      const r = await campDo(e.currentTarget, () => api("campaign_log_set_path", c.path));
      if (r) { campState.logResult = campState.logCandidates = null; campChanged("Đã chọn file log"); }
    },
  }, "Dùng file này");
  return h("table", { class: "list compact camp-line" }, items.map((c) => h("tr", {},
    h("td", { class: "path", text: c.path }),
    h("td", { class: "small", text: campLabel(CAMP_ORIGIN_VI, c.origin) }),
    h("td", { class: "small faint", text: c.exists ? `${campSize(c.size)}${c.mtime ? ` · sửa ${ago(new Date(c.mtime * 1000).toISOString())}` : ""}` : "không có file" }),
    h("td", {}, c.path === configured ? h("span", { class: "pill ok", text: "đang dùng" }) : c.exists ? use(c) : null))));
}

function campHint(hint, character) {
  if (typeof hint === "string") return h("span", { class: `chip camp-hint${hint === character ? " camp-hint-me" : ""}`, text: hint });
  const text = `${hint.name || "?"}${hint.class ? ` (${hint.class})` : ""}${hint.level ? ` lv ${hint.level}` : ""}${hint.count > 1 ? ` ×${hint.count}` : ""}`;
  return h("span", { class: `chip camp-hint${hint.name === character ? " camp-hint-me" : ""}`, title: "Lấy từ dòng lên cấp trong log", text });
}

function campLogSessions(ov) {
  const sc = ov.overview.scope;
  const f = campState.filters.sessions;
  const filters = f.status === "mine" ? { status: "assigned", scope_id: sc.id } : { status: f.status || null };
  const counts = ov.log?.sessions || {};
  const statuses = [["unassigned", "Chưa gán"], ["mine", `Của ${sc.character}`], ["assigned", "Đã gán"],
    ["ignored", "Đã bỏ qua"], ["", "Tất cả"]];
  const tabs = h("div", { class: "camp-switch" }, statuses.map(([key, label]) => h("button", {
    class: f.status === key ? "on" : "", title: key === "mine" ? `Đã gán cho ${sc.character}` : label,
    onclick: () => { f.status = key; campState.logSel.clear(); campRedraw(); },
  }, label, counts[key] != null ? ` (${counts[key]})` : "")));
  return section("Phiên chơi", "Chọn phiên của bạn rồi bấm Gán. Log chỉ xác nhận khu vực đã ghé.",
    tabs,
    campPaged("sessions", JSON.stringify(filters), (cursor) => api("campaign_log_sessions", filters, cursor, 50),
      (c, more) => h("div", {}, c.items.length ? campSessionTable(c.items, sc, ov.scopes || [])
        : h("div", { class: "muted camp-note", text: !ov.log?.events ? "Đọc Client.txt để xem phiên chơi."
          : f.status === "unassigned" ? "Không còn phiên nào cần gán." : "Không có phiên nào khớp bộ lọc." }),
      campMore(c, more))));
}

function campSessionTable(items, sc, scopes) {
  const calls = {
    assign: (ids) => api("campaign_log_assign", sc.id, ids),
    unassign: (ids) => api("campaign_log_unassign", sc.id, ids),
    ignore: (ids) => api("campaign_log_ignore", ids),
  };
  const run = async (btn, which, msg) => {
    const ids = [...campState.logSel];
    if (!ids.length) { toast("Chọn ít nhất một phiên", true); return; }
    const r = await campDo(btn, () => calls[which](ids));
    if (r === undefined) return;
    campState.logSel.clear();
    campChanged(msg(ids.length));
  };
  const assign = h("button", { class: "btn primary",
    onclick: (e) => run(e.currentTarget, "assign", (n) => `Đã gán ${n} phiên cho ${sc.character}`) }, `Gán cho ${sc.character}`);
  const unassign = h("button", { class: "btn",
    onclick: (e) => run(e.currentTarget, "unassign", (n) => `Đã bỏ gán ${n} phiên`) }, "Bỏ gán");
  const ignore = h("button", { class: "btn",
    onclick: (e) => run(e.currentTarget, "ignore", (n) => `Đã bỏ qua ${n} phiên`) }, "Bỏ qua");
  const hint = h("span", { class: "small muted" });
  const update = () => {
    const selected = items.filter((s) => campState.logSel.has(s.session_id));
    const n = selected.length;
    assign.disabled = !n || selected.some((s) => s.scope_id === sc.id);
    unassign.disabled = !n || selected.some((s) => s.scope_id !== sc.id);
    ignore.disabled = !n || selected.some((s) => s.status !== "unassigned");
    const transfer = selected.some((s) => s.status === "assigned" && s.scope_id !== sc.id);
    hint.textContent = !n ? "Chưa chọn phiên" : assign.disabled && unassign.disabled
      ? "Hãy chọn riêng các phiên đã gán cho bạn." : transfer
        ? `${n} phiên · Gán sẽ chuyển phiên từ nhân vật khác.` : `Đã chọn ${n} phiên`;
  };
  update();
  const owner = (id) => { const s = scopes.find((x) => x.id === id); return s ? `${s.character} · ${s.league}` : `#${id}`; };
  const table = h("table", { class: "list camp-table" },
    h("tr", {}, ["", "Thời gian (giờ máy)", "Nhân vật thấy trong log", "Khu vực", "Trạng thái"].map((t) => h("th", { text: t }))),
    items.map((s) => {
      const cb = h("input", {
        type: "checkbox", "aria-label": `Chọn phiên ${campTime(s.started_local)}`,
        onchange: () => {
          if (cb.checked) campState.logSel.add(s.session_id);
          else campState.logSel.delete(s.session_id);
          update();
        },
      });
      cb.checked = campState.logSel.has(s.session_id);
      const status = s.status !== "assigned" ? campLabel(CAMP_SESSION_VI, s.status)
        : s.scope_id === sc.id ? `Đã gán cho ${sc.character}` : `Đã gán cho ${owner(s.scope_id)}`;
      return h("tr", { class: "camp-row", onclick: (e) => { if (e.target !== cb) cb.click(); } },
        h("td", {}, cb),
        h("td", { class: "small" }, campTime(s.started_local), h("span", { class: "faint", text: s.ended_local ? ` → ${campTime(s.ended_local)}` : "" })),
        h("td", { class: "small" }, (s.character_hints || []).length ? s.character_hints.map((x) => campHint(x, sc.character))
          : h("span", { class: "faint", text: "không có dòng lên cấp" })),
        h("td", { class: "small", title: `${s.events} sự kiện`, text: `${s.area_events ?? 0} lần tải khu vực` }),
        h("td", { class: `small${s.status === "assigned" && s.scope_id !== sc.id ? " faint" : ""}`, text: status }));
    }));
  return h("div", { class: "card camp-sessions" },
    h("div", { class: "toolbar" }, assign, unassign, ignore, hint), table);
}

/* ================================================================ screenshots and manual entry */

function campTabRecord() {
  const shotEl = h("div", {});
  const manualEl = h("div", {});
  campState.shotEl = shotEl;
  campState.manualEl = manualEl;
  campDrawShot();
  campDrawManual();
  return h("div", {},
    section("Ảnh chụp màn hình", "nhận dạng trên máy, không gửi đi đâu", shotEl),
    section("Ghi nhận tay", "không cần ảnh", manualEl),
    section("Lịch sử thao tác", "mỗi thao tác hoàn tác được", campActionsList()));
}

function campScreenStatus() {
  let s = campState.screenStatus;
  if (!s || s.error) {
    s = campState.screenStatus = { data: null, error: null };
    s.promise = api("campaign_screen_status").then((d) => { s.data = d || {}; }).catch((e) => { s.error = e; });
  }
  return s;
}

function campDrawShot() {
  const el = campState.shotEl;
  if (!el) return;
  const s = campScreenStatus();
  if (!s.data && !s.error) {
    el.replaceChildren(campLoading("Đang kiểm tra bộ nhận dạng ảnh…"));
    s.promise.then(() => { if (campState.shotEl === el) campDrawShot(); });
    return;
  }
  const d = s.data || {};
  const ready = !s.error && Boolean(d.available);
  const reason = s.error ? s.error.message || String(s.error) : d.reason || "";
  const sh = campState.shot;
  el.replaceChildren(h("div", { class: "card" },
    ready ? h("div", { class: "faint small", text: `Nhận dạng chữ trên máy: ${d.engine || "?"}${(d.languages || []).length ? ` · ${d.languages.join(", ")}` : ""}` })
      : h("div", { class: "warntext small", text: `Chưa nhận dạng ảnh được${reason ? `: ${reason}` : ""}. Dùng mục Ghi nhận tay bên dưới.` }),
    campShotInputs(ready),
    sh ? campShotView(sh) : null));
}

function campShotInputs(ready) {
  const file = h("input", {
    type: "file", accept: "image/*", disabled: !ready,
    onchange: (e) => { const f = e.target.files && e.target.files[0]; if (f) campShotFile(f); },
  });
  const keep = h("input", { type: "checkbox", onchange: (e) => { campState.keepImage = e.target.checked; } });
  keep.checked = campState.keepImage;
  return h("div", { class: "toolbar camp-line" },
    campSelect(CAMP_SCREENS, campState.screenType, (v) => { campState.screenType = v; }, { title: "Loại màn hình trong ảnh" }),
    h("label", { class: "row small", title: "Mặc định chỉ lưu dữ liệu đã xác nhận, không lưu ảnh" }, keep, "Giữ ảnh trên máy"),
    file,
    h("span", { class: "faint small", text: ready ? "hoặc dán ảnh (Ctrl+V) khi đang ở màn Tiến độ" : "" }));
}

function campShotFile(f) {
  if (!f.type || !f.type.startsWith("image/")) { toast("File không phải ảnh", true); return; }
  if (f.size > CAMP_IMAGE_MAX) { toast("Ảnh quá lớn (tối đa 20 MB)", true); return; }
  const reader = new FileReader();
  const scope = campScope();
  reader.onload = () => {
    if (scope.id !== campScope()?.id || scope.patch !== campScope()?.patch) return;
    campState.shot = { dataUrl: String(reader.result), name: f.name || "ảnh dán", preview: null, rows: [], busy: false, error: null };
    campGo("record");
    campRecognize();
  };
  reader.onerror = () => toast("Không đọc được ảnh", true);
  reader.readAsDataURL(f);
}

// Ctrl+V of an image while the Tiến độ screen is open; text pastes are left alone.
function campOnPaste(e) {
  if (state.view !== "campaign" || !campScope() || campState.root.querySelector("dialog[open]")) return;
  const items = (e.clipboardData && e.clipboardData.items) || [];
  for (const it of items) {
    if (it.kind === "file" && it.type && it.type.startsWith("image/")) {
      const f = it.getAsFile();
      if (!f) continue;
      e.preventDefault();
      campShotFile(f);
      return;
    }
  }
}

async function campRecognize() {
  const sh = campState.shot;
  if (!sh) return;
  sh.busy = true;
  sh.error = null;
  campDrawShot();
  try {
    sh.preview = await api("campaign_screen_recognize", campState.scopeId, sh.dataUrl, campState.screenType, campState.keepImage);
    sh.rows = (sh.preview.fields || []).map((f, i) => campShotRowState(f, i));
  } catch (e) {
    sh.error = e;
  }
  sh.busy = false;
  if (campState.shot === sh) campDrawShot();
}

function campShotRowState(f, i) {
  return {
    index: Number.isInteger(f.index) ? f.index : i, field: f.field, value: f.value, text: f.text, outcomeText: f.outcome_text,
    confidence: f.confidence, score: f.score, objective_id: f.objective_id || "", reward_id: f.reward_id || "",
    area_id: f.area_id || "", kind: f.kind || "", note: "", act: null,
    needs: Boolean(f.needs_confirmation), include: !f.needs_confirmation,
    alternatives: f.alternatives || [],
  };
}

function campShotView(sh) {
  const head = h("div", { class: "camp-shot" },
    h("img", { src: sh.dataUrl, alt: sh.name }),
    h("div", { class: "small" }, h("div", { text: sh.name }),
      h("div", { class: "row camp-line" },
        h("button", { class: "btn small", disabled: sh.busy, onclick: () => campRecognize() }, "Nhận dạng lại"),
        h("button", { class: "btn small", onclick: () => { campState.shot = null; campDrawShot(); } }, "Bỏ ảnh"))));
  if (sh.busy) return h("div", {}, head, campLoading("Đang nhận dạng ảnh…"));
  if (sh.error) return h("div", {}, head, campErr("Không nhận dạng được", sh.error, () => campRecognize()));
  if (!sh.preview) return head;
  return h("div", {}, head, campPreview(sh));
}

function campPreview(sh) {
  const p = sh.preview;
  const idx = campObjIndex();
  if (!idx.list && !idx.error) {
    idx.promise.then(() => { if (campState.shot === sh) campDrawShot(); });
    return campLoading("Đang tải danh mục để sửa kết quả…");
  }
  if (idx.error) return campErr("Không tải được danh mục", idx.error, () => { campState.objIdx = null; campDrawShot(); });
  sh.rows.forEach((r) => { if (r.act === null) r.act = campRowAct(r); });
  const screen = (CAMP_SCREENS.find(([k]) => k === p.screen) || [p.screen, p.screen || "?"])[1];
  const unsupported = p.unsupported || [];
  return h("div", { class: "camp-preview" },
    h("div", { class: "faint small camp-line", text: `Màn hình: ${screen} · đọc được ${p.lines_found ?? 0} dòng${p.kept_image ? " · đã giữ ảnh trên máy" : ""}. Sửa dòng nào sai. Chỉ dòng được tích mới được lưu; dòng tô vàng cần bạn tự kiểm tra rồi tích.` }),
    sh.rows.length ? h("table", { class: "list compact camp-table" },
      h("tr", {}, ["Lưu", "Đọc được", "Mục tiêu", "Sự kiện", "Phần thưởng", "Tin cậy", "Ghi chú"].map((t) => h("th", { text: t }))),
      sh.rows.map((r) => campShotRow(r))) : h("div", { class: "muted small camp-line", text: "Không đọc được trường nào trong ảnh. Ghi tay ở mục bên dưới." }),
    unsupported.length ? h("div", { class: "small warntext camp-line", text: `Lưu ý từ bộ nhận dạng: ${unsupported.map(String).join("; ")}` }) : null,
    sh.rows.length ? h("div", { class: "row camp-line" },
      h("button", { class: "btn primary", onclick: (e) => campShotSave(e.currentTarget, sh) }, "Lưu"),
      h("span", { class: "faint small", text: "Dòng bạn sửa được tính là lời bạn xác nhận (tin cậy cao); dòng giữ nguyên dùng độ tin cậy của bộ nhận dạng." })) : null);
}

function campRowAct(r) {
  const idx = campState.objIdx;
  const oid = r.objective_id || idx.rewardOwner[r.reward_id];
  if (oid && idx.byId[oid]) return idx.byId[oid].act;
  const sc = campScope();
  const cur = campState.ov.overview.current || {};
  return (sc && sc.current_act) || cur.act || null;
}

function campObjOptions(act, current) {
  const list = (campState.objIdx.list || []).filter((o) => o.act === act || o.id === current);
  return [["", "(không gắn mục tiêu)"], ...list.map((o) => [o.id, `${o.name} · ${campLabel(CAMP_CATEGORY_VI, o.category)}`])];
}

function campAltButton(r, a, redraw) {
  if (typeof a === "string") return h("span", { class: "chip", text: a });
  const label = a.value || campObjName(a.objective_id) || a.reward_id || a.area_id || "?";
  return h("button", {
    class: "chip toggle", title: `Dùng phương án này${a.score !== undefined ? ` (khớp ${Math.round(a.score * 100)}%)` : ""}`,
    onclick: () => {
      r.objective_id = a.objective_id || "";
      r.reward_id = a.reward_id || "";
      r.area_id = a.area_id || "";
      r.value = a.value || r.value;
      r.act = campRowAct(r);
      r.include = true;
      redraw();
    },
  }, label);
}

function campShotRow(r) {
  const tr = h("tr", { class: r.needs ? "camp-need" : "" });
  const redraw = () => tr.replaceWith(campShotRow(r));
  const idx = campState.objIdx;
  const tick = h("input", { type: "checkbox", title: r.needs ? "Cần bạn kiểm tra rồi tích" : "Lưu dòng này", onchange: (e) => { r.include = e.target.checked; } });
  tick.checked = r.include;
  const actSel = campSelect(campActOptions("Act?"), r.act ?? "", (v) => { r.act = v === "" ? null : Number(v); redraw(); });
  const objSel = campSelect(campObjOptions(r.act, r.objective_id), r.objective_id, (v) => { r.objective_id = v; r.reward_id = ""; redraw(); });
  const obj = idx.byId[r.objective_id || idx.rewardOwner[r.reward_id]];
  const rewards = obj ? obj.rewards : [];
  const rewardSel = rewards.length
    ? campSelect([["", "(không)"], ...rewards.map((x) => [x.id, campRewardText(x)])], r.reward_id, (v) => { r.reward_id = v; })
    : h("span", { class: "faint", text: "–" });
  const kindSel = campSelect([["", "(chọn)"], ...CAMP_KINDS], r.kind, (v) => { r.kind = v; });
  const note = h("input", { type: "text", value: r.note, placeholder: "tùy chọn", oninput: (e) => { r.note = e.target.value; } });
  const alts = (r.alternatives || []).map((a) => campAltButton(r, a, redraw));
  tr.append(
    h("td", {}, tick, r.needs ? h("div", { class: "warntext small", text: "cần xác nhận" }) : null),
    h("td", { class: "small" }, h("div", { class: "faint", text: r.field || "" }),
      h("div", { title: "Dòng chữ như đã đọc", text: r.text || "" }),
      r.outcomeText ? h("div", { class: "faint", text: `Kết quả đọc được: ${r.outcomeText}` }) : null,
      h("div", { class: "accent", text: r.value ? `→ ${r.value}` : "→ chưa chắc là mục nào" }),
      r.area_id && !r.objective_id ? h("div", { class: "faint", text: `khu vực ${r.area_id}` }) : null,
      alts.length ? h("div", { class: "camp-line" }, h("span", { class: "faint", text: "Hoặc: " }), alts) : null),
    h("td", { class: "small" }, actSel, objSel),
    h("td", {}, kindSel),
    h("td", { class: "small" }, rewardSel),
    h("td", { class: "small", text: `${campLabel(CAMP_CONF_VI, r.confidence)}${typeof r.score === "number" ? ` · khớp ${Math.round(r.score * 100)}%` : ""}` }),
    h("td", {}, note));
  return tr;
}

async function campShotSave(btn, sh) {
  const rows = sh.rows.filter((r) => r.include);
  if (!rows.length) { toast("Chưa tích dòng nào để lưu", true); return; }
  const bad = rows.find((r) => !r.kind || (!r.objective_id && !r.reward_id && !r.area_id));
  if (bad) { toast(`Dòng "${bad.text || bad.field}" cần chọn mục tiêu và sự kiện`, true); return; }
  const observations = rows.map((r) => ({
    index: r.index, objective_id: r.objective_id || null, reward_id: r.reward_id || null, area_id: r.area_id || null,
    kind: r.kind, confidence: r.confidence, note: r.note.trim() || null,
  }));
  const res = await campDo(btn, () => api("campaign_screen_confirm", campState.scopeId, sh.preview, observations));
  if (!res || sh !== campState.shot) return;
  campState.shot = null;
  campChanged(`Đã lưu ${observations.length} quan sát từ ảnh (hoàn tác được)`);
}

function campDrawManual() {
  const el = campState.manualEl;
  if (!el) return;
  const idx = campObjIndex();
  if (!idx.list && !idx.error) {
    el.replaceChildren(campLoading("Đang tải danh mục…"));
    idx.promise.then(() => { if (campState.manualEl === el) campDrawManual(); });
    return;
  }
  if (idx.error) {
    el.replaceChildren(campErr("Không tải được danh mục", idx.error, () => { campState.objIdx = null; campDrawManual(); }));
    return;
  }
  el.replaceChildren(campManualForm(idx));
}

function campManualMatches(idx, q) {
  const s = q.trim().toLowerCase();
  if (!s) return [];
  return idx.list.filter((o) => (o.name || "").toLowerCase().includes(s) || (o.location || "").toLowerCase().includes(s)
    || o.id.toLowerCase().includes(s)).slice(0, 30);
}

function campManualForm(idx) {
  const m = campState.manual;
  const results = h("div", { class: "camp-results" });
  const drawResults = () => {
    const found = campManualMatches(idx, m.query);
    if (m.query.trim() && !found.length) { results.replaceChildren(h("div", { class: "muted small", text: "Không thấy mục nào." })); return; }
    setChildren(results, found.map((o) => h("button", {
      class: "camp-pick",
      onclick: () => { m.objective = o.id; m.reward = ""; m.kind = "completed"; campDrawManual(); },
    }, h("span", { text: o.name }),
    h("span", { class: "faint small", text: ` · Act ${o.act ?? "?"} · ${campLabel(CAMP_CATEGORY_VI, o.category)}${o.location ? ` · ${o.location}` : ""}` }))));
  };
  const search = h("input", { type: "text", placeholder: "Tìm quest, boss, waypoint…", value: m.query,
    oninput: () => { m.query = search.value; drawResults(); } });
  const obj = idx.byId[m.objective];
  if (!obj) {
    drawResults();
    return h("div", { class: "card camp-manual" }, search, results);
  }
  const change = h("button", { class: "link", onclick: () => {
    m.objective = null;
    m.note = "";
    campDrawManual();
    campState.manualEl.querySelector("input").select();
  } }, "Chọn mục khác");
  const note = h("input", { type: "text", placeholder: "Ghi chú (tùy chọn)", value: m.note, oninput: () => { m.note = note.value; } });
  const rewards = m.kind === "troop_unlocked" ? obj.rewards.filter((r) => r.type === "troop_unlock") : obj.rewards;
  const pickReward = m.kind.startsWith("reward") || m.kind === "troop_unlocked" || m.kind === "choice_made";
  return h("div", { class: "card camp-manual" },
    h("div", { class: "row" }, h("b", { text: obj.name }), h("span", { class: "muted", text: `Act ${obj.act} · ${campLabel(CAMP_CATEGORY_VI, obj.category)}` }), change),
    h("div", { class: "toolbar camp-line" },
      campSelect(campManualKinds(obj), m.kind, (v) => { m.kind = v; m.reward = ""; campDrawManual(); }, { title: "Sự kiện" }),
      pickReward && rewards.length ? campSelect([["", "Không chỉ định phần thưởng"], ...rewards.map((r) => [r.id, campRewardText(r)])], m.reward, (v) => { m.reward = v; }) : null,
      note,
      h("button", { class: "btn primary", onclick: (e) => campManualSave(e.currentTarget) }, "Ghi nhận")));
}

async function campManualSave(btn) {
  const m = campState.manual;
  if (!m.objective || !m.kind) { toast("Chọn mục tiêu và sự kiện", true); return; }
  const obs = { objective_id: m.objective, kind: m.kind, reward_id: m.reward || null, note: m.note.trim() || null, confidence: "high" };
  if (m.kind === "choice_made") obs.value = m.reward || m.objective;
  const r = await campDo(btn, () => api("campaign_record", campState.scopeId, [obs]));
  if (!r || campState.manual !== m) return;
  const name = campObjName(m.objective);
  campState.manual = { query: m.query, objective: m.objective, kind: m.kind, reward: "", note: "" };
  campChanged(`Đã ghi: ${name} · ${campLabel(CAMP_KIND_VI, obs.kind)} (hoàn tác được)`);
}

function campActionsList() {
  return campPaged("actions", String(campState.scopeId), () => api("campaign_actions", campState.scopeId), (c) => {
    if (!c.items.length) return h("div", { class: "muted small", text: "Chưa có thao tác nào." });
    return h("table", { class: "list compact camp-table" }, c.items.map((a) => h("tr", { class: a.undone_at ? "camp-revoked" : "" },
      h("td", { class: "small" }, campTimeNode(a.created_at, true, true)),
      h("td", { class: "small", text: campActionText(a) }),
      h("td", { class: "small faint", text: a.evidence ? `${a.evidence} bằng chứng` : "" }),
      h("td", {}, a.undone_at ? h("span", { class: "camp-undone", text: "đã hoàn tác" })
        : h("button", { class: "btn small", onclick: (e) => campUndo(a.id, e.currentTarget) }, "Hoàn tác")))));
  });
}

/* ================================================================ registration */

VIEWS.campaign = renderCampaign;
document.addEventListener("paste", campOnPaste);
