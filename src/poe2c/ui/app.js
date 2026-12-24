"use strict";

// Uncaught errors are kept for `--self-test` and shown, so that a failed action never looks like
// nothing happened (most handlers report their own errors; these are the ones that slipped through).
window.__errors = [];
function uncaught(message) {
  window.__errors.push(message);
  if (document.getElementById("toast")) toast(`Lỗi: ${message}`, true);
}
window.addEventListener("error", (e) => uncaught(String(e.message)));
window.addEventListener("unhandledrejection", (e) => uncaught(String((e.reason && e.reason.message) || e.reason)));

/* ================================================================ helpers */

// Build DOM nodes. Text always goes through textContent: guide notes and item text come from
// third parties and must never be parsed as HTML.
function h(tag, props, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") el.className = v;
    else if (k === "text") el.textContent = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat(Infinity)) {
    if (kid === null || kid === undefined || kid === false) continue;
    el.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  }
  return el;
}

const $ = (sel) => document.querySelector(sel);

// replaceChildren() inserts null as the text "null"; like h(), skip empty kids (and flatten arrays).
function setChildren(el, ...kids) {
  el.replaceChildren(...kids.flat(Infinity).filter((k) => k !== null && k !== undefined && k !== false));
}

async function api(name, ...args) {
  const res = await window.pywebview.api[name](...args);
  if (res && typeof res === "object" && !Array.isArray(res) && res.error) throw Object.assign(new Error(res.error), { code: res.code });
  return res;
}

let toastTimer;
// action (optional): { label, run } drawn as a button in the toast, e.g. "Hoàn tác" after a delete.
function toast(msg, isError, action) {
  const t = $("#toast");
  setChildren(t, h("span", { text: msg }), action ? h("button", {
    class: "link", onclick: () => { t.hidden = true; action.run(); }, text: action.label,
  }) : null);
  t.className = "toast" + (isError ? " error" : "") + (action ? " has-action" : "");
  t.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (t.hidden = true), isError ? 7000 : action ? 8000 : 3500);
}

function ago(iso) {
  if (!iso) return "";
  const s = Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000);
  if (s < 60) return "vừa xong";
  if (s < 3600) return `${Math.floor(s / 60)} phút trước`;
  if (s < 86400) return `${Math.floor(s / 3600)} giờ trước`;
  return `${Math.floor(s / 86400)} ngày trước`;
}

function fmt(n, digits = 0) {
  if (n === null || n === undefined || Number.isNaN(n)) return "–";
  return Number(n).toLocaleString("en-US", { maximumFractionDigits: digits });
}

function section(title, meta, ...body) {
  return h("div", { class: "section" },
    h("div", { class: "section-head" }, h("h2", { text: title }), meta ? h("span", { class: "meta", text: meta }) : null),
    body);
}

function empty(...lines) {
  return h("div", { class: "empty" }, lines.map((l, i) => [i ? h("br") : null, l]));
}

function modText(m) { return typeof m === "string" ? m : m.text; }

/* ================================================================ state */

const state = {
  view: "compare",
  overview: null,     // last api.overview() result
  levelOverride: null,
  buildId: null,
  prefs: { resistPenalty: null },
  guideStage: null,   // selected stage index in the guide view
  gearSel: null,      // selected equipment slot (PoB slot name)
  weaponSet: 1,
  busy: false,
  importing: false,   // PoB is importing the character (Làm mới)
  renderAfterDialog: false, // a sync skipped drawing while a dialog was open
};

const PENALTIES = [
  [0, "Act 1 (0%)"], [-10, "Act 2 (-10%)"], [-20, "Act 3 (-20%)"], [-30, "Act 4 (-30%)"],
  [-40, "Act 5 (-40%)"], [-50, "Act 6 (-50%)"], [-60, "Endgame (-60%)"],
];

/* ================================================================ data loading */

// What the screens draw from the overview. The sync report is shown as a toast, not on the page.
function overviewSig(ov) {
  if (!ov) return "";
  return JSON.stringify({ ...ov, character: ov.character && { ...ov.character, sync: undefined } });
}

let overviewPending = null; // {sync, quiet} of loads asked for while one was running

// quiet: the window-focus sync. It redraws the screen only when the overview changed, so that
// returning from the game does not wipe text being typed, selections or the scroll position.
async function loadOverview(sync = true, quiet = false) {
  if (state.busy) {
    // A changed build, level or character must not be lost: load again when this one ends.
    overviewPending = { sync: sync || Boolean(overviewPending && overviewPending.sync),
                        quiet: quiet && (!overviewPending || overviewPending.quiet) };
    return;
  }
  state.busy = true;
  const before = overviewSig(state.overview);
  renderTopbar(true);
  try {
    state.overview = await api("overview", state.levelOverride, state.buildId, sync);
    const sync_ = state.overview.character && state.overview.character.sync;
    if (sync_ && sync_.new_snapshots > 0) toast(`Đã nhận ${sync_.new_snapshots} bản lưu mới từ Path of Building`);
    if (sync_ && sync_.errors && sync_.errors.length) toast(`Lỗi đọc file PoB: ${sync_.errors[0].error}`, true);
  } catch (e) {
    toast(e.message, true);
  } finally {
    state.busy = false;
  }
  renderTopbar(false);
  if (overviewPending) {
    const next = overviewPending;
    overviewPending = null;
    // Still quiet only if nothing changed so far: the next load compares with this result.
    return loadOverview(next.sync, quiet && next.quiet && overviewSig(state.overview) === before);
  }
  if (quiet && overviewSig(state.overview) === before) {
    if (state.view === "campaign") campFocusRefresh();
    return;
  }
  // A PoB sync on window focus must not discard an open dialog: draw when it closes.
  if ($("#view dialog[open]")) state.renderAfterDialog = true;
  else render();
}

document.addEventListener("close", (e) => { // dialog "close" does not bubble: listen while capturing
  if (!(e.target instanceof HTMLDialogElement) || !state.renderAfterDialog || $("#view dialog[open]")) return;
  state.renderAfterDialog = false;
  render();
}, true);

// Why Làm mới could not import, by code from pobimport.py / pob_import.lua.
const IMPORT_ERRORS = {
  pob_open: "PoB đang mở. Lưu và đóng PoB, rồi bấm Làm mới lại",
  not_logged_in: "PoB chưa đăng nhập game. Bấm Mở PoB → Import → Authorize, đóng PoB, rồi bấm Làm mới lại",
  rate_limited: "Máy chủ game báo gọi quá nhanh. Đợi một chút rồi thử lại",
  network: "Không kết nối được máy chủ game",
  character_not_found: "Không tìm thấy nhân vật này trên tài khoản đã đăng nhập trong PoB",
  no_save: "Chưa có bản Save của nhân vật. Lần đầu: Mở PoB → Import → Save",
  no_character: "Chưa chọn nhân vật. Vào Cài đặt để chọn",
  no_pob: "Không tìm thấy Path of Building. Chọn chương trình PoB trong Cài đặt",
  needs_player: "PoB cần bạn trả lời một câu hỏi về bản Save này. Mở bản Save trong PoB một lần",
  timeout: "PoB không phản hồi, đã dừng import",
};

// Làm mới: PoB imports tree, jewels, items and skills from the game into its save, then the save is
// read. When that fails the latest save is still read, as on window focus.
async function updateFromGame() {
  if (state.importing) return;
  state.importing = true;
  renderTopbar(state.busy);
  let failed = null;
  try {
    await api("update_from_game");
  } catch (e) {
    failed = IMPORT_ERRORS[e.code] || `Import không thành công: ${e.message}`;
  } finally {
    state.importing = false;
  }
  await loadOverview(true);
  if (failed) toast(failed, true);
  else toast("Đã cập nhật nhân vật từ game");
}

/* ================================================================ top bar */

function renderTopbar(loading) {
  const bar = $("#topbar");
  bar.replaceChildren();
  const ov = state.overview;
  const ch = ov && ov.character;
  if (ch && !ch.error) {
    const asc = ch.ascendancy ? `${ch.ascendancy} (${ch.class})` : ch.class;
    bar.append(h("div", {},
      h("div", { class: "char-name" }, ch.character || "Nhân vật", h("span", { class: "muted", text: `  ·  Lv ${ch.level}` })),
      h("div", { class: "char-sub", text: [asc, ch.league].filter(Boolean).join("  ·  ") })));
  } else {
    bar.append(h("div", {}, h("div", { class: "char-name", text: "Chưa có nhân vật" }),
      h("div", { class: "char-sub", text: ov && ov.settings && ov.settings.character ? `Đang theo dõi: ${ov.settings.character}` : "Vào Cài đặt để chọn nhân vật" })));
  }
  bar.append(h("div", { class: "spacer" }));
  if (ch && !ch.error) {
    const hours = (Date.now() - new Date(ch.saved_at).getTime()) / 3.6e6;
    bar.append(h("div", { class: "fresh" + (hours > 6 ? " stale" : ""), title: ch.source },
      `Lưu trong PoB ${ago(ch.saved_at)}`, h("br"), h("span", { class: "faint", text: "Bấm Làm mới để lấy dữ liệu từ game" })));
  }
  // PoB does the game login, import and save; this app only starts it and reads the saves.
  bar.append(h("button", {
    class: "btn", title: "Mở Path of Building (hoặc đưa lên trước nếu đang mở). Trong PoB: Import → Save, rồi quay lại đây.",
    onclick: async () => {
      try {
        const r = await api("open_pob");
        toast(r.status === "focused" ? "PoB đang mở: Import → Save rồi quay lại đây" : "Đang mở PoB: Import → Save rồi quay lại đây");
      } catch (e) { toast(e.message, true); }
    },
  }, "Mở PoB"));
  bar.append(h("button", {
    class: "btn", disabled: loading || state.importing, onclick: updateFromGame,
    title: "Lấy passive tree, jewel, đồ và skill mới nhất từ game vào bản Save của PoB (PoB chạy ngầm vài giây, cần đóng cửa sổ PoB trước)",
  }, state.importing ? [h("span", { class: "spinner" }), " Đang import…"] : loading ? [h("span", { class: "spinner" }), " Đang đọc…"] : "Làm mới"));

  const foot = $("#nav-foot");
  foot.replaceChildren();
  if (ov && ov.settings) {
    foot.append(h("div", { text: ov.settings.pob_builds_dir_exists ? "PoB: đã kết nối" : "PoB: chưa thấy thư mục" }));
  }
  const patch = ov && ov.pob_patch;
  if (patch && (patch.state === "missing" || patch.state === "partial")) {
    const label = patch.version_matches ? POB_PATCH_STATES[patch.state][1] : "chưa hỗ trợ phiên bản này";
    foot.append(h("div", { class: "warntext", title: "Xem Cài đặt → Bản vá PoB", text: `Bản vá PoB: ${label}` }));
  }
}

/* ================================================================ compare view */

function statusPill(status) {
  const map = {
    ok: ["ok", "Đúng guide"], supports_differ: ["warn", "Khác support"], missing: ["bad", "Chưa có"],
    disabled: ["muted", "Đang tắt"],
  };
  const [cls, label] = map[status] || ["muted", status];
  return h("span", { class: `pill ${cls}`, text: label });
}

const ROMAN = ["", "I", "II", "III"];
const SET_COLORS = ["#edc371", "#53c4ff", "#cb94ff", "#71e0ac"];
const setColor = (ws) => SET_COLORS[ws] || "#e5e7eb";
function treeSetLabel(ws) {
  return h("span", { class: "tree-set", style: `color:${setColor(ws)}`, text: ws ? `Bộ ${ROMAN[ws] || ws}` : "Dùng chung" });
}
const setNames = (sets) => sets.map((n) => ROMAN[n] || n).join(", ");

function skillCard(s) {
  const lines = [];
  const line = (k, v) => lines.push(h("div", {}, h("span", { class: "k", text: k }), h("span", { class: "v", text: v })));
  if (s.supports_missing) line("Thiếu support:", s.supports_missing.join(", "));
  if (s.supports_other_tier) line("Khác bậc:", s.supports_other_tier.map((t) => `có ${t.have}, guide dùng ${t.guide}`).join("; "));
  if (s.supports_not_in_guide) line("Ngoài guide:", s.supports_not_in_guide.join(", "));
  if (s.status === "missing") line("Guide link với:", s.guide_supports.length ? s.guide_supports.join(", ") : "không có support");
  return h("div", { class: "card skill" },
    h("div", {}, h("span", { class: "skill-name", text: s.skill }), s.gem_level ? h("span", { class: "faint small", text: `  gem lv ${s.gem_level}` }) : null,
      s.weapon_sets ? h("span", { class: "tag", title: "Path of Building chỉ cho dùng skill này ở bộ vũ khí đó", text: `chỉ bộ ${setNames(s.weapon_sets)}` }) : null,
      s.granted_by ? h("span", { class: "tag", title: "Skill có sẵn từ món đồ hoặc cây passive, không phải gem riêng", text: s.granted_by === "passive tree" ? "từ cây passive" : `từ ${s.granted_by}` }) : null),
    statusPill(s.status),
    lines.length ? h("div", { class: "skill-lines" }, lines) : null);
}

function notableCard(n, tag) {
  return h("div", { class: "card notable" },
    h("div", { class: "name" }, n.name, n.weapon_set ? h("span", { class: "tag", text: `bộ vũ khí ${ROMAN[n.weapon_set] || n.weapon_set}` }) : null, tag ? h("span", { class: "tag", text: tag }) : null),
    h("div", { class: "stats" }, (n.stats || []).map((s) => h("div", { text: s }))));
}

function smallChips(obj) {
  const entries = Object.entries(obj || {});
  if (!entries.length) return null;
  return h("div", {}, entries.map(([name, n]) => h("span", { class: "chip" }, name, n > 1 ? h("b", { text: `×${n}` }) : null)));
}

function passiveBlock(p) {
  const miss = p.missing_from_guide, extra = p.allocated_not_in_guide;
  const pct = p.guide_stage_points ? Math.min(100, (100 * p.your_points) / p.guide_stage_points) : 0;
  const parts = [
    h("div", { class: "row", style: "margin-bottom:14px" },
      h("div", { class: "progress" }, h("div", { style: `width:${pct}%` })),
      h("span", { text: `${p.your_points} / ${p.guide_stage_points} điểm thường` }),
      p.shared_points && Object.keys(p.weapon_set_points).length ? h("span", { class: "chip" },
        treeSetLabel(0), h("b", { text: `${p.shared_points.yours} / ${p.shared_points.guide}` })) : null,
      Object.entries(p.weapon_set_points || {}).map(([set, n]) => h("span", { class: "chip" },
        treeSetLabel(Number(set)), h("b", { text: `${n.yours} / ${n.guide}` }))),
      h("span", { class: "faint small", text: "(tính như PoB, tới cuối giai đoạn, chưa gồm ascendancy)" })),
  ];
  if ((p.weapon_set_mismatch || []).length) {
    const where = (n) => (n ? `bộ ${ROMAN[n] || n}` : "chung");
    parts.push(h("div", { class: "muted small", style: "margin:6px 0", text: "Cộng sai bộ vũ khí so với guide" }),
      h("div", {}, p.weapon_set_mismatch.map((m) => h("span", { class: "chip" }, m.name, h("b", { text: ` ${where(m.yours)} → ${where(m.guide)}` })))));
  }
  const missingNotables = [...miss.keystones.map((n) => [n, "keystone"]), ...miss.notables.map((n) => [n, null])];
  if (missingNotables.length) {
    parts.push(h("div", { class: "muted small", style: "margin:6px 0", text: "Notable / keystone còn thiếu" }),
      h("div", { class: "grid cols-3" }, missingNotables.map(([n, t]) => notableCard(n, t))));
  }
  if (Object.keys(miss.small_nodes).length) {
    parts.push(h("div", { class: "muted small", style: "margin:14px 0 6px", text: "Node nhỏ còn thiếu" }), smallChips(miss.small_nodes));
  }
  if (miss.ascendancy.length) {
    parts.push(h("div", { class: "muted small", style: "margin:14px 0 6px", text: "Ascendancy còn thiếu" }),
      h("div", { class: "grid cols-3" }, miss.ascendancy.map((n) => notableCard(n))));
  }
  const extraList = [...extra.keystones, ...extra.notables];
  if (extraList.length || Object.keys(extra.small_nodes).length) {
    parts.push(h("div", { class: "muted small", style: "margin:14px 0 6px", text: "Đã cộng nhưng guide không có" }),
      extraList.length ? h("div", { class: "grid cols-3" }, extraList.map((n) => notableCard(n))) : null,
      smallChips(extra.small_nodes));
  }
  if (p.ascendancy_not_unlocked) {
    parts.push(h("div", { class: "card", style: "margin-top:14px" },
      h("div", { class: "row" }, h("span", { class: "pill info", text: "Ascendancy" }),
        h("span", { class: "muted", text: "Chưa có ascendancy — làm Trial of Ascendancy đầu tiên. Guide sẽ lấy:" })),
      h("div", { style: "margin-top:8px" }, p.ascendancy_not_unlocked.guide_picks.map((n) => h("span", { class: "chip", title: (n.stats || []).join("\n"), text: n.name })))));
  }
  if (parts.length === 1) parts.push(h("div", { class: "muted", text: "Passive khớp guide." }));
  return parts;
}

/* ================================================================ equipment (in-game style) */

// Paper doll on an 8-column grid, slots sized like the game's (weapon 2x4, body 2x3, ring 1x1...).
// [slot key, grid-column, grid-row]; keys are Path of Building slot names.
const DOLL = [
  ["Weapon 1", "1/3", "1/5"], ["Helmet", "4/6", "1/3"], ["Weapon 2", "7/9", "1/5"],
  ["Amulet", "6/7", "2/3"], ["Ring 1", "3/4", "4/5"], ["Body Armour", "4/6", "3/6"], ["Ring 2", "6/7", "4/5"],
  ["Gloves", "1/3", "5/7"], ["Belt", "4/6", "6/7"], ["Boots", "7/9", "5/7"],
  ["Flask 1", "2/3", "8/10"], ["Flask 2", "7/8", "8/10"],
];
const CHARMS = ["Charm 1", "Charm 2", "Charm 3"];
const ONE_BY_ONE = new Set(["Amulet", "Ring 1", "Ring 2", ...CHARMS]);
const SLOT_SHORT = {
  "Weapon 1": "Main hand", "Weapon 2": "Off hand", "Weapon 1 Swap": "Main hand", "Weapon 2 Swap": "Off hand",
  Helmet: "Helmet", "Body Armour": "Body", Gloves: "Gloves", Boots: "Boots", Amulet: "Amulet",
  "Ring 1": "Ring", "Ring 2": "Ring", Belt: "Belt", "Flask 1": "Life flask", "Flask 2": "Mana flask",
  "Charm 1": "Charm", "Charm 2": "Charm", "Charm 3": "Charm",
};
const SWAP = { "Weapon 1": "Weapon 1 Swap", "Weapon 2": "Weapon 2 Swap" };
const MOD_TAGS = ["fractured", "crafted", "enchant", "rune", "desecrated", "mutated"];

function rarityClass(it) { return `r-${String((it && it.rarity) || "NORMAL").toLowerCase()}`; }

// Tooltip laid out like the game's: header in the rarity colour, properties, requirements, mods.
function itemTooltip(it, kicker) {
  const props = { ...(it.properties || {}) };
  const take = (k) => { const v = props[k]; delete props[k]; return v; };
  const itemLevel = take("Item Level"), levelReq = take("LevelReq"), quality = take("Quality");
  ["Unique ID", "other", "Radius", "Limited to"].forEach(take);
  const groups = [];
  const prop = (k, v) => h("div", {}, h("span", { class: "k", text: `${k}: ` }), h("span", { class: "v", text: v }));
  const top = [];
  if (Number(quality) > 0) top.push(prop("Quality", `+${quality}%`));
  Object.entries(props).forEach(([k, v]) => top.push(prop(k, v)));
  if (top.length) groups.push(top);
  const req = [];
  if (Number(levelReq) > 0) req.push(prop("Requires", `Level ${levelReq}`));
  if (itemLevel) req.push(prop("Item Level", itemLevel));
  if (req.length) groups.push(req);
  const modLine = (m, extra) => {
    const tags = typeof m === "string" ? [] : m.tags || [];
    const tag = tags.find((t) => MOD_TAGS.includes(t));
    return h("div", { class: `tt-mod${extra ? " " + extra : ""}${tag ? " " + tag : ""}`, title: tags.join(", ") || null, text: modText(m) });
  };
  if ((it.implicits || []).length) groups.push(it.implicits.map((m) => modLine(m, "implicit")));
  if ((it.explicits || []).length) groups.push(it.explicits.map((m) => modLine(m)));
  if ((it.flags || []).length) groups.push(it.flags.map((f) => h("div", { class: "tt-flag", text: f })));

  const showBase = it.base && it.base !== it.name;
  return h("div", { class: `tt ${rarityClass(it)}` },
    h("div", { class: "tt-head" },
      kicker ? h("div", { class: "tt-kicker", text: kicker }) : null,
      h("div", { class: "tt-name", text: it.name || "?" }),
      showBase ? h("div", { class: "tt-name", text: it.base }) : null),
    groups.length ? h("div", { class: "tt-body" }, groups.map((g, i) => [i ? h("div", { class: "tt-sep" }) : null, g])) : null);
}

// The guide author's free text, shown in the same frame: first line is the base, "1. ..." lines are
// the wanted mods in priority order, anything else is a note.
function guideTooltip(entries) {
  return entries.map((g) => {
    const lines = (g.text || "").split("\n").map((l) => l.trim());
    const title = lines.shift() || g.slot;
    const mods = [], notes = [];
    lines.filter(Boolean).forEach((l) => {
      const m = l.match(/^(\d+)[.)]\s*(.*)$/);
      if (m) mods.push(h("div", { class: "tt-mod" }, h("span", { class: "prio", text: m[1] }), m[2]));
      else notes.push(h("div", { text: l }));
    });
    const kicker = "Guide gợi ý" + (g.from_level ? ` · từ lv ${g.from_level}` : "");
    return h("div", { class: "tt guide" },
      h("div", { class: "tt-head" }, h("div", { class: "tt-kicker", text: kicker }), h("div", { class: "tt-name", text: title })),
      mods.length || notes.length ? h("div", { class: "tt-body" }, mods,
        mods.length && notes.length ? h("div", { class: "tt-sep" }) : null,
        notes.length ? h("div", { class: "tt-note" }, notes) : null) : null);
  });
}

function editDialog(title, action, save, ...children) {
  const error = h("div", { class: "error", role: "alert" });
  const close = h("button", { class: "btn", onclick: () => dialog.close() }, save ? "Hủy" : "Đóng");
  const submit = save ? h("button", { class: "btn primary", onclick: async () => {
    submit.disabled = true;
    try {
      const afterSave = await save();
      dialog.close();
      if (afterSave) afterSave();
    } catch (e) { error.textContent = e.message; }
    finally { submit.disabled = false; }
  } }, action) : null;
  const dialog = h("dialog", { class: "edit-dialog", "aria-label": title },
    h("div", { class: "stage-title", text: title }), children, error,
    h("div", { class: "row edit-actions" }, close, submit));
  $("#view").append(dialog);
  dialog.addEventListener("close", () => dialog.remove(), { once: true });
  dialog.showModal();
}

function editSharing(ch) {
  const pref = ch.sharing;
  const boxes = (pairs, selected) => pairs.map(([value, label]) =>
    h("label", { class: "row" }, h("input", { type: "checkbox", value, checked: selected.includes(value) }), label));
  const picked = (labels) => labels.map((l) => l.firstChild).filter((box) => box.checked).map((box) => box.value);
  const slots = boxes(Object.keys(SWAP).map((k, i) => {
    const item = ch.items.find((it) => it.slot === k);
    const occupied = ch.items.some((it) => it.slot === SWAP[k] && !it.shared_from);
    return [k, [i ? "Tay phụ" : "Tay chính", item?.name || "Trống", occupied ? "Bộ II đã có đồ riêng" : ""].filter(Boolean).join(" · ")];
  }), pref.slots);
  const skills = boxes(Object.entries(pref.choices), pref.skills);
  const all = h("input", { type: "checkbox", onchange: () => {
    skills.forEach((l) => { l.firstChild.checked = all.checked; });
  } });
  const skillBox = h("fieldset", {}, h("legend", { text: "Cho phép dùng thêm ở bộ II" }),
    h("label", { class: "row" }, all, "Tất cả skill bên dưới"), h("div", { class: "edit-checks" }, skills));
  const update = () => {
    skillBox.disabled = !picked(slots).length;
    all.checked = picked(skills).length === skills.length;
    all.indeterminate = !all.checked && picked(skills).length > 0;
  };
  all.addEventListener("change", update);
  for (const label of [...slots, ...skills]) label.addEventListener("change", update);
  update();
  editDialog("Dùng chung giữa bộ I và II", "Áp dụng", async () => {
    const ids = [...picked(skills), ...pref.skills.filter((id) => !Object.hasOwn(pref.choices, id))];
    await api("set_sharing", ch.snapshot_id, picked(slots), ids);
    return () => loadOverview(false);
  }, h("div", { class: "muted", text: pref.snapshot_only ? "Chỉ lưu cho bản PoB này vì thiếu nhân vật hoặc league."
    : `Lưu cho ${ch.character || "nhân vật này"} · ${ch.league}, kể cả khi nhập lại từ PoB.` }),
  slots, skills.length ? skillBox : null,
  h("div", { class: "muted small", text: "Chỉ dùng chung khi ô bộ II trống. Companion áp dụng cho so sánh và mô phỏng. File và chỉ số đã lưu trong PoB vẫn giữ nguyên." }));
}

async function showSharedCode(ch) {
  try {
    const { code } = await api("shared_pob_code", ch.snapshot_id);
    const field = h("textarea", { readonly: true, rows: 4, "aria-label": "Mã PoB" });
    field.value = code;
    editDialog("Mã PoB dùng chung hai bộ", null, null,
      h("div", { text: "Bấm Ctrl+C, sau đó nhập mã vào một build mới trong PoB để tính lại chỉ số." }), field);
    field.select();
  } catch (e) { toast(e.message, true); }
}

// mode: "char" (what you wear), "compare" (what you wear + the guide), "guide" (the guide only).
// guideGear: [{slot_key, slot, text, from_level}].
function equipmentPanel(items, guideGear, mode) {
  const ch = mode === "guide" ? null : state.overview.character;
  const bySlot = Object.fromEntries((items || []).map((it) => [it.slot, it]));
  const guide = {};
  (guideGear || []).forEach((g) => (guide[g.slot_key] = guide[g.slot_key] || []).push(g));
  const hasSwap = ch?.sharing?.available || Object.values(SWAP).some((k) => bySlot[k] || guide[k]);
  if (!hasSwap) state.weaponSet = 1;
  const keyFor = (k) => (state.weaponSet === 2 && SWAP[k]) || k;
  const filled = (k) => bySlot[k] || guide[k];
  if (!state.gearSel || !filled(state.gearSel)) {
    state.gearSel = [...DOLL.map((d) => keyFor(d[0])), ...CHARMS].find(filled) || keyFor("Weapon 1");
  }

  const root = h("div", { class: "equip" });
  let preview = null; // slot under the mouse

  const cell = (baseKey, col, row) => {
    const key = keyFor(baseKey);
    const it = bySlot[key], g = guide[key];
    const cls = ["slot-cell"];
    if (it) cls.push("has", rarityClass(it));
    else if (g && mode === "guide") cls.push("suggest");
    if (g && mode === "compare" && !it) cls.push("wanted");
    if (key === state.gearSel) cls.push("sel");
    if (ONE_BY_ONE.has(key)) cls.push("tiny");
    const text = it ? it.name : g && mode === "guide" ? (g[0].text || "").split("\n")[0] : SLOT_SHORT[key] || key;
    return h("button", {
      class: cls.join(" "), style: col ? `grid-column:${col};grid-row:${row}` : null,
      onclick: () => { state.gearSel = key; draw(); },
      onmouseenter: () => { preview = key; drawDetail(); },
      onmouseleave: () => { preview = null; drawDetail(); },
    },
      h("span", { class: "slot-text", text }),
      g && mode === "compare" ? h("span", { class: "mark", title: "Guide có gợi ý cho ô này", text: "◆" }) : null,
      g && mode === "guide" && g[0].from_level ? h("span", { class: "from", text: `lv ${g[0].from_level}` }) : null);
  };

  const detail = h("div", { class: "equip-detail" });
  const drawDetail = () => {
    const key = preview || state.gearSel;
    const it = bySlot[key], g = guide[key] || [];
    const label = (SLOT_SHORT[key] || key) + (SWAP["Weapon 1"] === key || SWAP["Weapon 2"] === key ? " (bộ II)" : "");
    const parts = [h("div", { class: "equip-slot-name", text: label + (it?.shared_from ? " · dùng chung với bộ I" : "") })];
    if (mode !== "guide") parts.push(it ? itemTooltip(it, mode === "compare" ? "Đang mặc" : null) : h("div", { class: "muted", text: "Ô trống." }));
    if (mode !== "char") parts.push(...(g.length ? guideTooltip(g) : [h("div", { class: "muted small", text: mode === "compare" ? "Guide không gợi ý ô này ở level này." : "Guide không gợi ý ô này." })]));
    setChildren(detail, parts);
  };

  const draw = () => {
    const doll = h("div", { class: "doll" },
      DOLL.map(([k, c, r]) => cell(k, c, r)),
      h("div", { class: "charms" }, CHARMS.map((k) => cell(k))));
    const top = h("div", { class: "doll-top" },
      hasSwap ? h("div", { class: "seg" }, [1, 2].map((n) => h("button", {
        class: state.weaponSet === n ? "active" : "", onclick: () => {
          const base = Object.keys(SWAP).find((k) => [k, SWAP[k]].includes(state.gearSel));
          state.weaponSet = n;
          if (base) state.gearSel = keyFor(base);
          preview = null;
          draw();
        }, text: n === 1 ? "Bộ I" : "Bộ II",
      }))) : null,
      ch?.sharing?.available ? h("button", { class: "btn small", onclick: () => editSharing(ch) },
        ch.sharing.slots.length ? `Dùng chung (${ch.sharing.applied.length}/${ch.sharing.slots.length})` : "Dùng chung…") : null,
      ch?.sharing?.applied.length ? h("button", { class: "link small", onclick: () => showSharedCode(ch) }, "Lấy mã PoB") : null,
      mode === "compare" ? h("span", { class: "faint small" }, h("span", { class: "accent", text: "◆" }), " guide có gợi ý  ·  viền đứt: ô trống mà guide cần") : null,
      mode === "guide" ? h("span", { class: "faint small", text: "Gợi ý của tác giả, không phải item thật. Bấm vào ô để xem." }) : null);
    root.replaceChildren(h("div", { class: "equip-left" }, top, doll), detail);
    drawDetail();
  };
  draw();
  return root;
}

function resistBlock(ks) {
  const rp = ks.resistance_penalty;
  if (!rp) return null;
  const chosen = state.prefs.resistPenalty ?? rp.applied;
  const select = h("select", {
    onchange: async (e) => {
      state.prefs.resistPenalty = Number(e.target.value);
      api("set_prefs", state.prefs).catch(() => {});
      render();
    },
  }, PENALTIES.map(([v, label]) => {
    const o = h("option", { value: v, text: label });
    if (v === chosen) o.selected = true;
    return o;
  }));
  const cell = (label, val) => {
    const cls = val >= 75 ? "good" : val >= 0 ? "mid" : "low";
    return h("div", { class: "card res" }, h("div", { class: `v ${cls}`, text: `${fmt(val)}%` }), h("div", { class: "l", text: label }));
  };
  const before = rp.before_penalty || {};
  return section("Kháng", "theo mức phạt bạn chọn",
    h("div", { class: "row", style: "margin-bottom:10px" }, h("span", { class: "muted", text: "Bạn đang ở:" }), select,
      h("span", { class: "faint small", text: `PoB tính với ${rp.applied}% (${rp.source})` })),
    h("div", { class: "res-grid" },
      ["Fire", "Cold", "Lightning"].filter((e) => e in before).map((e) => cell(e, Math.min(75, before[e] + chosen))),
      "ChaosResist" in ks ? cell("Chaos", ks.ChaosResist) : null),
    h("div", { class: "faint small", style: "margin-top:6px", text: "Giới hạn hiển thị 75%. Giá trị tính từ chỉ số PoB lưu, có thể lệch nếu đang vượt cap." }));
}

// The stage the player is at, kept for this guide (and used by the MCP tools too). "auto": follow the level.
function stagePicker(build) {
  const phasesOnly = build.stages.every((s) => s.phase);
  const auto = h("option", { value: "auto", text: phasesOnly ? "Chưa chọn (giai đoạn đầu)" : "Tự động theo level" });
  return h("label", { class: "row muted" }, "Đang ở",
    h("select", { "aria-label": "Giai đoạn đang chơi", onchange: async (e) => {
      try {
        await api("set_stage", build.id, e.target.value);
        state.levelOverride = null;
        await loadOverview(false);
      } catch (err) { toast(err.message, true); }
    } }, auto, build.stages.map((s) => h("option", { value: String(s.number), text: s.label, selected: s.key === build.chosen_stage }))));
}

function renderCompare() {
  const ov = state.overview;
  if (!ov) return empty("Đang tải…");
  if (!ov.builds || !ov.builds.length) return empty("Chưa có build guide nào.", "Vào Cài đặt → Import build (file zip tải từ Mobalytics).");
  const ch = ov.character;
  if (!ch || ch.error) return empty("Chưa có dữ liệu nhân vật.", ch && ch.error ? ch.error : "", "Lần đầu: mở Path of Building, Import nhân vật rồi Save. Sau đó chỉ cần bấm Làm mới.");
  const c = ov.compare;
  if (!c || c.error) return empty(c && c.error ? c.error : "Không so sánh được.");

  const levelInput = h("input", {
    type: "number", min: 1, max: 100, value: c.compared_at_level,
    onchange: (e) => { const v = parseInt(e.target.value, 10); state.levelOverride = v >= 1 && v <= 100 ? v : null; loadOverview(false); },
  });
  const buildSelect = ov.builds.length > 1 ? h("select", {
    onchange: (e) => { state.buildId = e.target.value; loadOverview(false); },
  }, ov.builds.map((b) => { const o = h("option", { value: b.id, text: b.title }); if (b.title === c.build) o.selected = true; return o; })) : null;
  const build = ov.builds.find((b) => b.title === c.build);

  const sk = c.skills;
  const counts = { ok: 0, supports_differ: 0, missing: 0, disabled: 0 };
  sk.guide_skills.forEach((s) => (counts[s.status] = (counts[s.status] || 0) + 1));

  return h("div", { class: "view-inner" },
    h("div", { class: "stage-bar" },
      h("div", { class: "stage-title" }, "Giai đoạn ", h("span", { class: "levels", text: c.stage.label })),
      h("span", { class: "muted", text: c.build }),
      h("span", { class: "spacer", style: "flex:1" }),
      buildSelect,
      build ? stagePicker(build) : null,
      h("label", { class: "row muted" }, "So ở level", levelInput),
      state.levelOverride ? h("button", { class: "link", onclick: () => { state.levelOverride = null; loadOverview(false); }, text: "dùng level nhân vật" }) : null),
    c.stage_hint ? h("div", { class: "card hint", style: "margin-bottom:16px",
      text: "Guide này chia theo giai đoạn (Early, Midgame…), không theo level. Đang so với giai đoạn đầu: chọn giai đoạn bạn đang chơi ở ô bên trên." }) : null,
    c.warning ? h("div", { class: "card error", style: "margin-bottom:16px", text: c.warning }) : null,
    guideNotes(c),

    section("Skill & support", `${counts.ok} đúng · ${counts.supports_differ} khác support · ${counts.missing} chưa có`,
      h("div", { class: "grid cols-2" }, sk.guide_skills.map(skillCard)),
      sk.your_skills_not_in_guide.length ? h("div", { class: "muted small", style: "margin-top:10px" }, "Skill bạn có mà guide không dùng: ", h("span", { class: "v", text: sk.your_skills_not_in_guide.join(", ") })) : null,
      sk.guide_skills_later.length ? h("div", { class: "muted small", style: "margin-top:6px" }, "Sắp có: ",
        sk.guide_skills_later.map((s) => h("span", { class: "chip" }, s.skill, h("b", { text: `lv ${s.from_level}` })))) : null),

    section("Passive", null, passiveBlock(c.passives)),
    resistBlock(c.key_stats),
    section("Trang bị", "đang mặc, đặt cạnh gợi ý của guide", equipmentPanel(ch.items, c.gear.map((g) => ({ ...g, text: g.guide_suggestion })), "compare")),
    c.unresolved_ids && c.unresolved_ids.length ? h("div", { class: "faint small", text: `Không tra được tên: ${c.unresolved_ids.join(", ")}` }) : null);
}

/* ================================================================ character view */

function renderCharacter() {
  const ch = state.overview && state.overview.character;
  if (!ch || ch.error) return empty("Chưa có dữ liệu nhân vật.", ch && ch.error ? ch.error : "");
  const ks = ch.key_stats || {};
  const stat = (label, v, digits) => (v === undefined ? null : h("div", { class: "card stat" }, h("div", { class: "v", text: fmt(v, digits) }), h("div", { class: "l", text: label })));
  const p = ch.passives;
  const root = h("div", { class: "view-inner" },
    section("Chỉ số", ch.stats_weapon_set ? `PoB tính cho bộ vũ khí ${setNames([ch.stats_weapon_set])}` : "do Path of Building tính khi lưu",
      h("div", { class: "stats" },
        stat("Life", ks.Life), stat("Energy Shield", ks.EnergyShield), stat("Mana", ks.Mana), stat("Spirit", ks.Spirit),
        stat("Spirit đã dành", ks.SpiritReserved), stat("Spirit còn trống", ks.SpiritUnreserved),
        stat("Evasion", ks.Evasion), stat("Armour", ks.Armour), stat("DPS (skill chính)", ks.CombinedDPS ?? ks.TotalDPS, 1),
        stat("EHP", ks.TotalEHP))),
    section("Skill", ch.sharing?.applied.length ? "Đang áp dụng thiết lập dùng chung" : null,
      h("div", { class: "grid cols-2" }, ch.skills.map((g) => h("div", { class: "card" },
        g.granted_by ? h("div", { class: "faint small", style: "margin-bottom:6px", text: g.granted_by }) : null,
        h("span", { class: "tag", text: g.weapon_sets ? `Bộ ${setNames(g.weapon_sets)}` : "Mọi bộ" }),
        g.gems.map((gem) => h("span", { class: `gem ${gem.support ? "support" : "active"}${gem.enabled === false ? " off" : ""}` },
          gem.name, gem.level ? h("span", { class: "lv", text: `${gem.level}${gem.quality ? "/" + gem.quality + "%" : ""}` }) : null)))))),
    section("Passive", `${p.total_points} điểm`,
      [...p.keystones, ...p.notables].length ? h("div", { class: "grid cols-3" }, [...p.keystones.map((n) => notableCard(n, "keystone")), ...p.notables.map((n) => notableCard(n))]) : null,
      p.ascendancy.length ? h("div", { style: "margin-top:10px" }, h("span", { class: "muted small", text: "Ascendancy: " }), p.ascendancy.map((n) => h("span", { class: "chip", title: (n.stats || []).join("\n"), text: n.name }))) : null,
      h("div", { style: "margin-top:10px" }, smallChips(p.small_nodes))),
    section("Trang bị", "di chuột hoặc bấm vào ô để xem", equipmentPanel(ch.items, null, "char")));
  const hist = h("div", {}, h("div", { class: "muted", text: "Đang tải…" }));
  root.append(section("Lịch sử", "mỗi lần Save trong PoB", hist));
  api("history").then((rows) => {
    hist.replaceChildren(h("table", { class: "list" },
      h("tr", {}, h("th", { text: "Thời điểm lưu" }), h("th", { text: "Level" }), h("th", { text: "Nguồn" })),
      rows.map((r) => h("tr", {}, h("td", { text: `${new Date(r.saved_at).toLocaleString("vi-VN")} (${ago(r.saved_at)})` }), h("td", { text: r.level }), h("td", { class: "faint small path", text: r.source })))));
  }).catch((e) => hist.replaceChildren(h("div", { class: "error", text: e.message })));
  return root;
}

/* ================================================================ passive tree map */

// Node kinds as sent by passivemap.py (KIND_CODES).
const KIND = { small: 0, notable: 1, keystone: 2, jewel: 3, start: 4, attribute: 5 };
const KIND_NAME = ["Node nhỏ", "Notable", "Keystone", "Ô jewel", "Điểm xuất phát", "Attribute"];
const NODE_R = [20, 34, 46, 30, 40, 20];      // radius in tree units
const NODE_MIN_PX = [1.2, 2.4, 3.4, 2.2, 3, 1.2];
// stage belongs to `build`; layoutLoad is shared by concurrent renders and dropped after a game data update.
const treeState = { layout: null, layoutLoad: null, build: null, stage: null, view: null, observer: null, seq: 0 };

function prepareLayout(raw) {
  const nodes = raw.nodes.map(([id, x, y, k, g, o, a, name, stats]) => ({ id, x, y, k, g, o, a, name, stats }));
  return { nodes, byId: new Map(nodes.map((n) => [n.id, n])), edges: raw.edges, groups: raw.groups, radii: raw.radii };
}

async function treeLayout() {
  treeState.layoutLoad = treeState.layoutLoad || api("tree_layout").then(prepareLayout);
  try {
    treeState.layout = await treeState.layoutLoad;
  } catch (e) {
    treeState.layoutLoad = null;
    throw e;
  }
}

function forgetTreeLayout() { // node ids change with the game data
  treeState.layout = treeState.layoutLoad = treeState.view = null;
}

function renderTree() {
  const ov = state.overview;
  if (!ov || !ov.builds || !ov.builds.length) return empty("Chưa có build guide nào.", "Vào Cài đặt → Import build.");
  const buildId = state.buildId || ov.builds[0].id; // none picked: the latest imported, as in Guide
  if (treeState.build !== buildId) { // a stage index of another guide means nothing here
    treeState.build = buildId;
    treeState.stage = treeState.view = null;
  }
  const root = h("div", { class: "tree-page" }, h("div", { class: "muted", text: "Đang tải cây passive…" }));
  const seq = ++treeState.seq;
  (async () => {
    try {
      await treeLayout();
      let plan;
      try {
        plan = await api("passive_plan", treeState.stage, buildId);
      } catch (e) {
        if (treeState.stage === null) throw e;
        treeState.stage = null; // the guide was re-imported with fewer stages
        plan = await api("passive_plan", null, buildId);
      }
      if (seq !== treeState.seq || !root.isConnected) return; // a newer render, or the screen was left
      setChildren(root, treeBody(plan));
    } catch (e) {
      if (seq === treeState.seq) root.replaceChildren(empty(e.message));
    }
  })();
  return root;
}

function treeBody(plan) {
  const L = treeState.layout;
  const charStage = plan.current; // the stage chosen, else the one for the character's level
  const pick = (idx) => { treeState.stage = idx; treeState.view = null; render(); };
  const map = treeCanvas(plan);
  const { yours, guide } = plan.points;
  const sets = [...new Set([0, 1, 2, ...Object.keys({ ...yours.weapon_sets, ...guide.weapon_sets }).map(Number)])].sort((a, b) => a - b);
  const count = (p, ws) => ws ? p.weapon_sets[ws] || 0 : p.shared;
  function select(ws) {
    rows.forEach((row, i) => row.setAttribute("aria-pressed", String(ws === sets[i])));
    map.select(ws);
  }
  const rows = sets.map((ws) => h("button", {
    class: "tree-count", "aria-pressed": "false", title: "Bấm để làm nổi bật trên cây · Bấm lần nữa để xem tất cả",
    onclick: (e) => select(e.currentTarget.getAttribute("aria-pressed") === "true" ? null : ws),
  }, treeSetLabel(ws), h("b", { text: plan.character ? count(yours, ws) : "—" }), h("b", { text: count(guide, ws) })));
  const summary = h("div", { class: "tree-summary" },
    h("div", { class: "tree-count muted small" }, "Phân bổ điểm", h("span", { text: "Bạn" }), h("span", { text: "Guide" })),
    rows,
    h("div", { class: "tree-count total" }, "Điểm thường", h("b", { text: plan.character ? yours.normal : "—" }), h("b", { text: guide.normal })),
    h("div", { class: "muted small", text: "Điểm chung + bộ dùng nhiều điểm nhất" }));
  const changes = plan.mismatch.map((id) => h("button", {
    class: "tree-step", onclick: () => { select(null); map.focus(L.byId.get(id)); },
  }, h("span", { class: "t" }, L.byId.get(id).name,
    h("div", { class: "small" }, treeSetLabel(plan.owners.yours[id]), " → ", treeSetLabel(plan.owners.guide[id])))));
  const steps = plan.steps.map((s) => {
    const node = L.byId.get(s.skill);
    return h("button", {
      class: "tree-step",
      onclick: () => { select(null); map.focus(node); },
      onmouseenter: () => map.highlight(s.from_step, s.to_step),
      onmouseleave: () => map.highlight(null),
    },
      h("span", { class: "n", text: s.from_step === s.to_step ? s.to_step : `${s.from_step}–${s.to_step}` }),
      h("span", { class: "t" }, h("b", { text: s.to || node.name || "Node nhỏ" }),
        h("div", { class: "muted small" }, treeSetLabel(s.weapon_set), ` · ${s.points} node`)));
  });
  const legend = (cls, text) => h("span", {}, h("i", { class: "dot " + cls }), text);
  return [
    h("div", { class: "tabs" }, plan.stages.map((s) => h("button", {
      class: s.idx === plan.stage.idx ? "active" : "", onclick: () => pick(s.idx),
    }, s.label, charStage && s.idx === charStage.idx ? h("span", { class: "cur", text: "●" }) : null))),
    h("div", { class: "tree-legend" },
      legend("alloc", "Đã cộng"), legend("target", `Cần thêm ${plan.order.length} node`),
      plan.next.length ? legend("next", "Cộng được ngay") : null,
      changes.length ? legend("mismatch", `Khác bộ ${changes.length}`) : null,
      plan.extra.length ? legend("extra", `Ngoài guide ${plan.extra.length}`) : null,
      h("span", { text: "Bấm một dòng phân bổ để tô sáng" })),
    h("div", { class: "tree-main" },
      map.el,
      h("div", { class: "tree-side" },
        summary,
        changes.length ? [h("div", { class: "section-head" }, h("h2", { text: "Đổi bộ theo guide" })), changes] : null,
        steps.length ? [h("div", { class: "section-head" }, h("h2", { text: "Thứ tự cộng" }),
          !changes.length && !plan.extra.length ? h("span", { class: "meta", text: `+${plan.points_to_take} điểm thường` }) : null), steps] : null,
        !steps.length && !changes.length && !plan.unresolved_ids.length ? h("div", { class: "muted", text: "Đã cộng đủ passive của giai đoạn này." }) : null,
        plan.unresolved_ids.length ? h("div", { class: "muted small", text: `Không tra được: ${plan.unresolved_ids.join(", ")}` }) : null)),
  ];
}

function treeCanvas(plan) {
  const L = treeState.layout;
  const alloc = new Set(plan.allocated), extra = new Set(plan.extra), next = new Set(plan.next);
  const mismatch = new Set(plan.mismatch);
  const owners = { ...plan.owners.guide, ...plan.owners.yours };
  const step = new Map(plan.order.map((n, i) => [n, i + 1]));
  const edges = new Map();
  for (const e of L.edges) {
    const [a, b] = e, x = owners[a], y = owners[b];
    if (x == null || y == null || (x && y && x !== y)) continue;
    if (!edges.has(x || y)) edges.set(x || y, { taken: [], path: [] });
    const group = edges.get(x || y);
    if (alloc.has(a) && alloc.has(b)) group.taken.push(e);
    else if (step.has(a) || step.has(b)) group.path.push(e);
  }
  let selected = null, band = null;
  const opacity = (ws) => selected == null || selected === ws ? 1 : ws === 0 ? 0.45 : 0.14;

  const canvas = h("canvas", {});
  const tip = h("div", { class: "tree-tip", hidden: true });
  const wrap = h("div", { class: "tree-wrap" }, canvas, tip,
    h("div", { class: "tree-tools" },
      h("button", { class: "btn small", title: "Phóng to", text: "+", onclick: () => zoomBy(1.5) }),
      h("button", { class: "btn small", title: "Thu nhỏ", text: "−", onclick: () => zoomBy(1 / 1.5) }),
      h("button", { class: "btn small", text: "Vừa khung", onclick: () => { fit(); draw(); } })));
  const ctx = canvas.getContext("2d");
  let W = 0, H = 0, dpr = 1, v = treeState.view;
  let frame = 0;
  const requestDraw = () => { frame = frame || requestAnimationFrame(() => { frame = 0; draw(); }); };

  const sx = (x) => (x - v.cx) * v.scale + W / 2;
  const sy = (y) => (y - v.cy) * v.scale + H / 2;
  const radius = (n) => Math.max((NODE_MIN_PX[n.k] || 1.2) + (owners[n.id] != null ? 2 : 0), (NODE_R[n.k] || 20) * v.scale);

  function fit() {
    let pts = [...plan.allocated, ...plan.guide].map((id) => L.byId.get(id)).filter(Boolean);
    if (!pts.length) pts = L.nodes;
    const xs = pts.map((n) => n.x), ys = pts.map((n) => n.y), pad = 500;
    const minx = Math.min(...xs) - pad, maxx = Math.max(...xs) + pad, miny = Math.min(...ys) - pad, maxy = Math.max(...ys) + pad;
    v = treeState.view = { auto: true, cx: (minx + maxx) / 2, cy: (miny + maxy) / 2, scale: Math.min(W / (maxx - minx), H / (maxy - miny)) };
  }

  function edgePath(list) {
    ctx.beginPath();
    for (const [ia, ib] of list) {
      const a = L.byId.get(ia), b = L.byId.get(ib);
      const ax = sx(a.x), ay = sy(a.y), bx = sx(b.x), by = sy(b.y);
      if ((ax < -60 && bx < -60) || (ax > W + 60 && bx > W + 60) || (ay < -60 && by < -60) || (ay > H + 60 && by > H + 60)) continue;
      ctx.moveTo(ax, ay);
      const c = a.g === b.g && a.o === b.o && a.o > 0 ? L.groups[a.g] : null;
      if (c) { // same orbit of the same group: the game draws these as arcs
        const ta = a.a - Math.PI / 2, tb = b.a - Math.PI / 2;
        let d = tb - ta;
        while (d > Math.PI) d -= 2 * Math.PI;
        while (d < -Math.PI) d += 2 * Math.PI;
        ctx.arc(sx(c[0]), sy(c[1]), L.radii[a.o] * v.scale, ta, ta + d, d < 0);
      } else {
        ctx.lineTo(bx, by);
      }
    }
    ctx.stroke();
  }

  function circle(x, y, r, color, width = 0) {
    ctx.beginPath();
    ctx.arc(x, y, r, 0, Math.PI * 2);
    if (width) {
      ctx.lineWidth = width; ctx.strokeStyle = color; ctx.stroke();
    } else {
      ctx.fillStyle = color; ctx.fill();
    }
  }

  function draw() {
    if (!W || !H) return;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, W, H);
    const lw = Math.max(1, Math.min(4, 9 * v.scale));
    ctx.lineCap = "round";
    // ~5,900 links: under 2 device px Skia's general stroker costs 15-18 ms a frame at 150 % scaling,
    // a 1-device-px hairline about 2 ms. The coloured passes have few links and keep their width.
    ctx.strokeStyle = "#25272b"; ctx.lineWidth = lw * dpr < 2 ? 1 / dpr : lw; edgePath(L.edges);
    edges.forEach(({ path, taken }, ws) => {
      ctx.strokeStyle = setColor(ws);
      ctx.globalAlpha = opacity(ws) * 0.7;
      ctx.lineWidth = lw * 1.8;
      edgePath(taken);
      ctx.setLineDash([3, 4]);
      edgePath(path);
      ctx.setLineDash([]);
    });
    ctx.globalAlpha = 1;
    ctx.textAlign = "center"; ctx.textBaseline = "middle";
    for (const n of L.nodes) {
      const x = sx(n.x), y = sy(n.y), id = n.id;
      if (x < -60 || x > W + 60 || y < -60 || y > H + 60) continue;
      const big = n.k === KIND.notable || n.k === KIND.keystone || n.k === KIND.jewel;
      const ws = owners[id], r = radius(n);
      if (ws == null) {
        circle(x, y, r, big ? "#4b4d53" : "#34363b");
        continue;
      }
      const s = step.get(id), color = setColor(ws);
      ctx.globalAlpha = opacity(ws) * (s && band && (s < band[0] || s > band[1]) ? 0.2 : 1);
      circle(x, y, r + 1, "#0c0e12");
      if (s) circle(x, y, r, color, 1.7);
      else circle(x, y, r, color);
      if (next.has(id)) circle(x, y, r + 3, "#fff", 1.2);
      if (extra.has(id)) circle(x, y, r + 2, "#ff7669", 1.6);
      if (mismatch.has(id)) circle(x, y, r + 3, setColor(plan.owners.guide[id]), 2);

      if (s && r >= (s < 10 ? 6 : 8)) {
        ctx.font = `600 ${Math.min(13, r * 1.1)}px Segoe UI`;
        ctx.fillStyle = color;
        ctx.fillText(String(s), x, y + 0.5);
      }
      if (big && v.scale > 0.2) {
        ctx.font = "11px Segoe UI";
        ctx.lineWidth = 3;
        ctx.strokeStyle = "#0b0c0e";
        ctx.strokeText(n.name, x, y + r + 11);
        ctx.fillStyle = color;
        ctx.fillText(n.name, x, y + r + 11);
      }
      ctx.globalAlpha = 1;
    }
  }

  function zoomAt(f, px, py) {
    if (!v) return; // not laid out yet
    v.auto = false;
    const wx = (px - W / 2) / v.scale + v.cx, wy = (py - H / 2) / v.scale + v.cy;
    v.scale = Math.max(0.01, Math.min(1.2, v.scale * f));
    v.cx = wx - (px - W / 2) / v.scale; v.cy = wy - (py - H / 2) / v.scale;
    requestDraw();
  }
  const zoomBy = (f) => zoomAt(f, W / 2, H / 2);

  function nodeAt(px, py) {
    let best = null, bestD = 1e9;
    for (const n of L.nodes) {
      const dx = sx(n.x) - px, dy = sy(n.y) - py, d = dx * dx + dy * dy, r = Math.max(8, radius(n) + 3);
      if (d < r * r && d < bestD) { best = n; bestD = d; }
    }
    return best;
  }

  function showTip(n, px, py) {
    if (!n) { tip.hidden = true; return; }
    const s = step.get(n.id);
    const status = alloc.has(n.id) ? (extra.has(n.id) ? "Đã cộng · không có trong guide giai đoạn này" : "Đã cộng")
      : s ? `Guide cần · bước ${s}${next.has(n.id) ? " · cộng được ngay" : ""}` : "Chưa cộng";
    setChildren(tip, h("div", { class: "nm", text: n.name || "?" }), h("div", { class: "kd", text: `${KIND_NAME[n.k] || ""} · ${status}` }),
      n.k === KIND.start ? "Không tốn điểm" : [
        alloc.has(n.id) ? h("div", {}, "Bạn · ", treeSetLabel(plan.owners.yours[n.id])) : null,
        plan.owners.guide[n.id] != null ? h("div", {}, "Guide · ", treeSetLabel(plan.owners.guide[n.id])) : null],
      n.stats ? h("div", { class: "st" }, n.stats.split("\n").map((l) => h("div", { text: l }))) : null);
    tip.hidden = false;
    const tw = tip.offsetWidth, th = tip.offsetHeight;
    tip.style.left = `${Math.max(4, Math.min(px + 14, W - tw - 6))}px`;
    tip.style.top = `${Math.max(4, Math.min(py + 14, H - th - 6))}px`;
  }

  let drag = null;
  canvas.addEventListener("pointerdown", (e) => { drag = { x: e.clientX, y: e.clientY }; canvas.setPointerCapture(e.pointerId); wrap.classList.add("dragging"); });
  canvas.addEventListener("pointerup", (e) => { drag = null; canvas.releasePointerCapture(e.pointerId); wrap.classList.remove("dragging"); });
  canvas.addEventListener("pointermove", (e) => {
    const r = canvas.getBoundingClientRect();
    if (drag) {
      v.auto = false;
      v.cx -= (e.clientX - drag.x) / v.scale; v.cy -= (e.clientY - drag.y) / v.scale;
      drag.x = e.clientX; drag.y = e.clientY;
      tip.hidden = true;
      requestDraw();
    } else {
      showTip(nodeAt(e.clientX - r.left, e.clientY - r.top), e.clientX - r.left, e.clientY - r.top);
    }
  });
  canvas.addEventListener("pointerleave", () => (tip.hidden = true));
  canvas.addEventListener("wheel", (e) => {
    e.preventDefault();
    const r = canvas.getBoundingClientRect();
    zoomAt(e.deltaY < 0 ? 1.2 : 1 / 1.2, e.clientX - r.left, e.clientY - r.top);
  }, { passive: false });
  canvas.addEventListener("dblclick", (e) => { const r = canvas.getBoundingClientRect(); zoomAt(1.8, e.clientX - r.left, e.clientY - r.top); });

  if (treeState.observer) treeState.observer.disconnect();
  const observer = treeState.observer = new ResizeObserver(() => {
    if (!wrap.isConnected) { // the screen was left: let the canvas and the plan go
      observer.disconnect();
      if (treeState.observer === observer) treeState.observer = null;
      return;
    }
    const w = wrap.clientWidth, hgt = wrap.clientHeight;
    if (!w || !hgt) return;
    dpr = window.devicePixelRatio || 1;
    W = w; H = hgt;
    canvas.width = Math.round(W * dpr); canvas.height = Math.round(H * dpr);
    canvas.style.width = `${W}px`; canvas.style.height = `${H}px`;
    if (!v || v.auto) fit();
    draw();
  });
  observer.observe(wrap);

  return {
    el: wrap,
    select(ws) { selected = ws; requestDraw(); },
    focus(n) { if (!n || !v) return; v.auto = false; v.cx = n.x; v.cy = n.y; v.scale = Math.max(v.scale, 0.42); requestDraw(); },
    highlight(from, to) { band = from == null ? null : [from, to]; requestDraw(); },
  };
}

/* ================================================================ guide view */

const stageNoteLabel = (stage) => stage.phase ? `Giai đoạn ${stage.phase}` : `Cấp ${stage.levels}`;

function editGuideNote(st, common) {
  const key = common ? "" : st.stage.key;
  const field = h("textarea", { rows: 12, maxlength: 100000, autofocus: true,
    "aria-label": "Nội dung ghi chú", placeholder: "Dán đoạn hướng dẫn từ Mobalytics hoặc nhập ghi chú của bạn…" });
  field.value = common ? st.guide_notes.common : st.guide_notes.stage;
  const status = h("div", { class: "muted small", role: "status" });
  const file = h("input", { type: "file", hidden: true, accept: ".html,.htm,.txt,.md", onchange: async () => {
    const selected = file.files[0];
    if (!selected) return;
    file.value = "";
    field.readOnly = true;
    file.disabled = true;
    status.textContent = "Đang đọc file…";
    try {
      if (selected.size > 8000000) throw new Error("File tối đa 8 MB.");
      const raw = await selected.text();
      const page = /\.html?$/i.test(selected.name) ? await api("guide_html_preview", raw) : { text: raw.trim() };
      const body = page.text;
      if (!body) throw new Error("File trống.");
      const next = [field.value.trim(), body].filter(Boolean).join("\n\n");
      if (next.length > 100000) throw new Error("Nội dung quá dài. Hãy dán riêng phần bạn cần.");
      field.value = next;
      // A saved page shows the stage tab that was open: warn when it is not the stage being edited.
      const tabLevel = page.variant && page.variant.match(/\d+/);
      const mismatch = !common && page.variant && (st.stage.phase
        ? page.variant.trim().toLowerCase() !== st.stage.phase.toLowerCase()
        : tabLevel && parseInt(tabLevel[0], 10) !== parseInt(st.stage.levels, 10));
      status.textContent = mismatch
        ? `Chú ý: trang này lưu ở tab “${page.variant}”, không phải ${stageNoteLabel(st.stage).toLowerCase()}. Kiểm tra lại trước khi lưu.`
        : "Đã thêm vào cuối ghi chú" + (page.variant ? ` (tab “${page.variant}”)` : "") + ". Kiểm tra và sửa nội dung trước khi lưu.";
    } catch (e) { status.textContent = e.message; }
    finally { field.readOnly = false; file.disabled = false; }
  } });
  editDialog(common ? "Ghi chú chung cho cả guide" : `Ghi chú ${stageNoteLabel(st.stage).toLowerCase()}`, "Lưu ghi chú", async () => {
    if (field.readOnly) throw new Error("Đang đọc file, vui lòng đợi.");
    await api("save_guide_note", st.build.id, key, field.value);
    return () => loadOverview(false);
  }, h("div", { class: "row" },
    h("button", { class: "btn small", onclick: () => file.click() }, "Thêm từ HTML hoặc file chữ…"), file,
    st.build.link ? h("button", { class: "link", onclick: () => api("open_url", st.build.link).catch((e) => { status.textContent = e.message; }) }, "Mở guide ↗") : null),
  field, status, h("div", { class: "small muted", text: "Chỉ lưu chữ trên máy. Để trống rồi lưu nếu muốn xóa ghi chú này." }));
}

function guideNotes(st, editable = false) {
  const notes = st.guide_notes || {};
  if (!editable && !notes.common && !notes.stage) return null;
  const entry = (common) => {
    const body = common ? notes.common : notes.stage;
    const label = common ? "Cả guide" : stageNoteLabel(st.stage);
    return body ? h("details", { open: !common },
      h("summary", { text: label }), h("div", { class: "guide-note-body", text: body })) : null;
  };
  return h("div", { class: "card guide-notes" },
    h("div", { class: "row" }, h("b", { text: "Ghi chú" }),
      editable ? [false, true].map((common) => h("button", { class: "btn small", onclick: () => editGuideNote(st, common) },
        common ? (notes.common ? "Sửa ghi chú chung" : "+ Ghi chú chung") : (notes.stage ? "Sửa giai đoạn này" : "+ Giai đoạn này"))) : null),
    entry(false), entry(true));
}

function renderGuide() {
  const ov = state.overview;
  if (!ov || !ov.builds || !ov.builds.length) return empty("Chưa có build guide nào.", "Vào Cài đặt → Import build.");
  const build = ov.builds.find((b) => String(b.id) === String(state.buildId)) || ov.builds[0];
  const current = build.current ? build.current.idx : -1; // the stage chosen, else the one for the character's level
  if (state.guideStage === null || state.guideStage >= build.stages.length) state.guideStage = Math.max(0, current);
  const idx = state.guideStage;
  const stage = build.stages[idx];
  const chosen = stage.key === build.chosen_stage;
  const choose = async (value) => {
    try {
      await api("set_stage", build.id, value);
      await loadOverview(false);
    } catch (e) { toast(e.message, true); }
  };

  const body = h("div", {}, h("div", { class: "muted", text: "Đang tải…" }));
  const root = h("div", { class: "view-inner" },
    h("div", { class: "stage-bar" },
      ov.builds.length > 1 ? h("select", { "aria-label": "Chọn guide", onchange: (e) => {
        state.buildId = e.target.value;
        state.guideStage = null;
        loadOverview(false);
      } }, ov.builds.map((b) => h("option", { value: b.id, text: b.title, selected: b.id === build.id })))
        : h("div", { class: "stage-title", text: build.title }),
      h("span", { class: "muted", text: [build.author, build.ascendancy].filter(Boolean).join(" · ") }),
      build.link ? h("button", { class: "link", onclick: () => api("open_url", build.link).catch((e) => toast(e.message, true)), text: "Mở guide ↗" }) : null),
    h("div", { class: "tabs" }, build.stages.map((s, i) => h("button", {
      class: i === idx ? "active" : "", onclick: () => { state.guideStage = i; render(); },
      title: i === current ? "Giai đoạn bạn đang ở" : "",
    }, s.label, i === current ? h("span", { class: "cur", text: "●" }) : null))),
    h("div", { class: "row muted small", style: "margin:-8px 0 16px" },
      chosen ? [h("span", { text: "Bạn đã chọn giai đoạn này." }), h("button", { class: "link", onclick: () => choose("auto"),
        text: build.stages.every((s) => s.phase) ? "Bỏ chọn" : "Bỏ chọn (theo level)" })]
        : h("button", { class: "link", onclick: () => choose(String(stage.number)), text: `Tôi đang ở giai đoạn ${stage.label}` })),
    body);

  const calls = [api("stage", null, build.id, stage.number)];
  if (idx > 0) calls.push(api("stage_changes", null, null, build.id, build.stages[idx - 1].number, stage.number));
  Promise.all(calls).then(([st, ch2]) => setChildren(body, guideStageBody(st, ch2))).catch((e) => body.replaceChildren(h("div", { class: "error", text: e.message })));
  return root;
}

function guideStageBody(st, changes) {
  const p = st.passives;
  const out = [guideNotes(st, true)];
  if (changes) {
    const items = [];
    if (changes.skills_added.length) items.push(["Skill mới", changes.skills_added.map((s) => s.name + (s.from_level ? ` (lv ${s.from_level})` : "")).join(", ")]);
    if (changes.skills_removed.length) items.push(["Bỏ skill", changes.skills_removed.join(", ")]);
    changes.supports_changed.forEach((s) => items.push([`${s.skill}`, [s.add.length ? "+ " + s.add.join(", ") : "", s.remove.length ? "− " + s.remove.join(", ") : ""].filter(Boolean).join("   ")]));
    const pa = changes.passives_added;
    if (pa.notables.length || pa.keystones.length) items.push(["Notable mới", [...pa.keystones, ...pa.notables].map((n) => n.name).join(", ")]);
    if (pa.ascendancy.length) items.push(["Ascendancy", pa.ascendancy.map((n) => n.name).join(", ")]);
    if (changes.gear_changed.length) items.push(["Đổi đồ", changes.gear_changed.map((g) => g.slot).join(", ")]);
    out.push(section("Thay đổi so với giai đoạn trước", null,
      items.length ? h("div", { class: "card skill-lines" }, items.map(([k, v]) => h("div", {}, h("span", { class: "k", text: k + ":" }), h("span", { class: "v", text: v })))) : h("div", { class: "muted", text: "Không đổi." })));
  }
  out.push(section("Skill & support", null, h("div", { class: "grid cols-2" }, st.skills.map((s) => h("div", { class: "card" },
    h("div", { class: "row" }, h("span", { class: "skill-name", text: s.name }), s.from_level ? h("span", { class: "faint small", text: `từ lv ${s.from_level}` }) : null),
    h("div", { style: "margin-top:6px" }, s.supports.length ? s.supports.map((x) => h("span", { class: "gem support", text: x })) : h("span", { class: "faint small", text: "không có support" })))))));
  out.push(section("Passive", `${p.total_points} điểm`,
    h("div", { class: "grid cols-3" }, [...p.keystones.map((n) => notableCard(n, "keystone")), ...p.notables.map((n) => notableCard(n))]),
    p.ascendancy.length ? h("div", { style: "margin-top:10px" }, h("span", { class: "muted small", text: "Ascendancy: " }), p.ascendancy.map((n) => h("span", { class: "chip", title: (n.stats || []).join("\n"), text: n.name }))) : null,
    h("div", { style: "margin-top:10px" }, smallChips(p.small_nodes))));
  out.push(section("Trang bị", "gợi ý của tác giả", equipmentPanel([], st.gear.map((g) => ({ ...g, text: g.suggestion })), "guide")));
  return out;
}

/* ================================================================ settings view */

function renderSettings() {
  const root = h("div", { class: "view-inner" }, h("div", { class: "muted", text: "Đang tải…" }));
  api("settings").then((s) => setChildren(root, settingsBody(s))).catch((e) => root.replaceChildren(h("div", { class: "error", text: e.message })));
  return root;
}

const POB_PATCH_STATES = {
  applied: ["ok", "đã vá"], partial: ["warn", "vá một phần"], missing: ["bad", "chưa vá"], no_pob: ["muted", "không thấy PoB"],
};
const POB_PATCH_FIXES = {
  quest_rewards: "Import giữ phần thưởng quest khi API không gửi",
  skill_weapon_set: "Skill giữ bộ vũ khí khi đổi support",
  stats_weapon_set: "File save ghi bộ vũ khí PoB dùng để tính chỉ số",
  resistance_penalty: "Import giữ mức trừ kháng (Act) bạn đã chọn",
};

// btn: settingsBody's button maker (disables the button while it runs, toasts errors).
function pobPatchField(p, btn) {
  if (!p) return null;
  const [cls, label] = POB_PATCH_STATES[p.state] || ["muted", p.state];
  const needsPatch = p.state === "missing" || p.state === "partial";
  const fixMark = (f) => f.applied === true ? "✓" : f.applied === false ? "✗" : "?";
  return h("div", { class: "field" }, h("label", { text: "Bản vá PoB" }),
    h("div", {},
      h("div", { class: "row" },
        h("span", { class: `pill ${cls}`, text: label }),
        p.pob_version ? h("span", { class: "faint small", text: `PoB ${p.pob_version}` }) : null),
      (p.fixes || []).map((f) => h("div", { class: "small", text: `${fixMark(f)} ${POB_PATCH_FIXES[f.id] || f.label}` })),
      needsPatch && !p.version_matches ? h("div", { class: "warntext small",
        text: p.pob_version ? `Chưa có bản vá cho PoB ${p.pob_version}. Hỗ trợ ${p.supported_versions.join(", ")}.` :
          "Không đọc được phiên bản PoB. Kiểm tra file manifest.xml trong thư mục PoB." }) : null,
      (p.errors || []).map((e) => h("div", { class: "warntext small", text: e })),
      needsPatch && p.version_matches ? h("div", { class: "row", style: "margin-top:6px" },
        p.can_apply ? btn("Vá PoB", async () => {
          const r = await api("apply_pob_patch");
          toast(!r.changed ? "PoB đã có đủ bản vá" :
            r.pob_running ? "Đã vá PoB. Khởi động lại PoB để dùng bản vá." : "Đã vá PoB");
          render(); loadOverview(false, true);
        }, "btn primary") : h("span", { class: "warntext small", text: "Thiếu file bản vá trong bản cài app." }),
        p.can_apply ? h("span", { class: "faint small", text: "Nên đóng PoB trước khi vá hoặc mở lại PoB sau khi vá." }) : null) : null,
      p.version_matches ? h("div", { class: "faint small", text: "Cập nhật PoB sẽ ghi đè bản vá." }) : null));
}

function settingsBody(s) {
  const nameInput = h("input", { type: "text", value: s.character || "", placeholder: "tên nhân vật trong game" });
  const codeInput = h("textarea", { placeholder: "Dán PoB code, link pobb.in / poe.ninja, hoặc đường dẫn file .xml" });
  const cleanOut = h("div", { class: "small muted", style: "margin-top:8px" });
  const gd = s.game_data || {};

  const run = (btn, fn) => async () => {
    btn.disabled = true;
    try { await fn(); } catch (e) { toast(e.message, true); } finally { btn.disabled = false; }
  };
  const btn = (label, fn, cls = "btn") => { const b = h("button", { class: cls, text: label }); b.onclick = run(b, fn); return b; };

  return [
    section("Nhân vật", null, h("div", { class: "card" },
      h("div", { class: "field" }, h("label", { text: "Theo dõi nhân vật" }),
        h("div", { class: "row" }, nameInput, btn("Lưu", async () => { await api("set_character", nameInput.value); toast("Đã lưu"); await loadOverview(true); }))),
      h("div", { class: "field" }, h("label", { text: "Thư mục build của PoB" }),
        h("div", {}, h("div", { class: "path", text: s.pob_builds_dir }),
          h("div", { class: "row", style: "margin-top:6px" },
            h("span", { class: `pill ${s.pob_builds_dir_exists ? "ok" : "bad"}`, text: s.pob_builds_dir_exists ? "có" : "không thấy" }),
            btn("Chọn thư mục…", async () => { const r = await api("choose_pob_folder"); if (r) { toast("Đã đổi thư mục"); render(); loadOverview(true); } })))),
      h("div", { class: "field" }, h("label", { text: "Chương trình PoB" }),
        h("div", {}, h("div", { class: "path", text: s.pob_exe || "Không tìm thấy" }),
          h("div", { class: "row", style: "margin-top:6px" },
            h("span", { class: `pill ${s.pob_exe ? "ok" : "bad"}`, text: s.pob_exe ? "có" : "không thấy" }),
            btn("Chọn file…", async () => { const r = await api("choose_pob_exe"); if (r) { toast("Đã lưu"); render(); } }),
            h("span", { class: "faint small", text: "Dùng cho nút “Mở PoB” ở thanh trên." })))),
      pobPatchField(s.pob_patch, btn),
      h("div", { class: "field" }, h("label", { text: "Import thủ công" }),
        h("div", {}, codeInput, h("div", { class: "row", style: "margin-top:6px" },
          btn("Import nhân vật", async () => {
            const r = await api("import_character", codeInput.value);
            toast(r.status === "unchanged" ? "Bản này đã có" : `Đã import (lv ${r.level})`);
            codeInput.value = ""; await loadOverview(false);
          })))),
      h("div", { class: "field" }, h("label", { text: "Snapshot đã lưu" }), h("div", { text: String(s.snapshots) })))),

    section("Build guide", null, h("div", { class: "card" },
      s.builds.length ? h("table", { class: "list" },
        h("tr", {}, h("th", { text: "Guide" }), h("th", { text: "Giai đoạn" }), h("th", { text: "Import lúc" })),
        s.builds.map((b) => h("tr", {}, h("td", { text: b.title }), h("td", { text: b.stages.map((x) => x.label).join(", ") }), h("td", { class: "small muted", text: ago(b.imported_at) })))) : h("div", { class: "muted", text: "Chưa có guide nào." }),
      h("div", { class: "row", style: "margin-top:10px" },
        btn("Import build (.zip / .build)…", async () => {
          const r = await api("import_build_dialog");
          if (!r) return;
          const msgs = r.results.map((x) => x.error ? `Lỗi: ${x.error}` : x.status === "unchanged" ? `${x.title}: không đổi` :
            x.status === "updated" ? `${x.title}: cập nhật ${x.changes.length} thay đổi` : `${x.title}: đã import ${x.stages} giai đoạn`);
          toast(msgs.join("\n"), r.results.some((x) => x.error));
          render(); loadOverview(false);
        }, "btn primary"),
        h("span", { class: "faint small", text: "Trên Mobalytics: Download build → chọn file zip. Import lại bản mới sẽ báo thay đổi." })))),

    section("Dữ liệu game", null, h("div", { class: "card" },
      h("div", { class: "field" }, h("label", { text: "Nguồn" }), h("div", { class: "path", text: gd.origin || "chưa tải" })),
      h("div", { class: "field" }, h("label", { text: "Cập nhật lúc" }), h("div", { text: gd.updated_at ? `${new Date(gd.updated_at).toLocaleString("vi-VN")} (${ago(gd.updated_at)})` : "–" })),
      h("div", { class: "field" }, h("label", { text: "Số lượng" }), h("div", { text: `${fmt(gd.gems)} gem · ${fmt(gd.passives)} passive · cây ${gd.tree_version || "?"}` })),
      h("div", { class: "row", style: "margin-top:10px" },
        btn("Cập nhật từ Path of Building", async () => {
          const r = await api("update_gamedata");
          forgetTreeLayout();
          toast(`Đã cập nhật: ${r.gems} gem, ${r.passives} passive${r.note ? " (dùng nhánh dev)" : ""}`);
          render();
        }),
        h("span", { class: "faint small", text: "Làm sau mỗi patch lớn. Cần mạng (GitHub)." })))),

    section("Dọn dẹp", null, h("div", { class: "card" },
      h("div", { class: "row" },
        btn("Xem trước", async () => {
          const r = await api("clean", true, null);
          cleanOut.textContent = r.would_remove.length ? `Sẽ xoá ${r.would_remove.length} mục (${fmt(r.bytes_to_free / 1024)} KB):\n${r.would_remove.join("\n")}` : "Không có file tạm nào để xoá. Database vẫn được nén khi bấm Dọn.";
          cleanOut.className = "small muted pre";
        }),
        btn("Dọn", async () => {
          const r = await api("clean", false, null);
          const d = r.database;
          setChildren(cleanOut,
            h("div", { text: `Đã xoá ${r.removed.length} mục (${fmt(r.bytes_freed / 1024)} KB).` }),
            d.bytes_after != null ? h("div", { text: `Database: ${fmt(d.bytes_before / 1024)} → ${fmt(d.bytes_after / 1024)} KB.` }) : null,
            d.error ? h("div", { class: "warntext", text: `Chưa nén được database (có thể app khác đang dùng): ${d.error}` }) : null,
            r.errors.length ? h("div", { class: "warntext pre", text: `Không xoá được ${r.errors.length} mục (đang được dùng?):\n${r.errors.map((e) => `${e.path}: ${e.error}`).join("\n")}` }) : null);
          cleanOut.className = "small muted";
        }),
        h("span", { class: "faint small", text: "File tạm còn sót khi app bị tắt đột ngột (PoB, ảnh đang đọc, trình duyệt của cửa sổ) và cache khi chạy từ mã nguồn; nén database. Không xoá snapshot." })),
      cleanOut,
      h("div", { class: "field", style: "margin-top:8px" }, h("label", { text: "Database" }), h("div", { class: "path", text: s.database })))),
  ];
}

/* ================================================================ stash (Kho đồ) */

const GEAR = ["Weapon 1", "Weapon 2", "Helmet", "Body Armour", "Gloves", "Boots", "Amulet", "Ring 1", "Ring 2", "Belt"];
const SLOT_VI = {
  "Weapon 1": "Vũ khí chính", "Weapon 2": "Tay phụ", "Weapon 1 Swap": "Vũ khí chính (bộ II)", "Weapon 2 Swap": "Tay phụ (bộ II)",
  Helmet: "Mũ", "Body Armour": "Giáp thân", Gloves: "Găng tay", Boots: "Giày", Amulet: "Dây chuyền", "Ring 1": "Nhẫn 1",
  "Ring 2": "Nhẫn 2", Belt: "Thắt lưng", "Flask 1": "Bình máu", "Flask 2": "Bình mana",
  "Charm 1": "Charm 1", "Charm 2": "Charm 2", "Charm 3": "Charm 3",
};
// Sections and groups of the stash list, in display order (stash.SECTIONS and stash._GROUP).
const STASH_SECTIONS = [["", "Tất cả"], ["gear", "Trang bị"], ["jewel", "Jewel"], ["relic", "Relic"], ["map", "Đồ map"], ["other", "Khác"]];
const STASH_GROUPS = {
  weapon: { section: "gear", label: "Vũ khí" },
  offhand: { section: "gear", label: "Tay phụ" },
  Helmet: { section: "gear", label: "Mũ" },
  "Body Armour": { section: "gear", label: "Giáp thân" },
  Gloves: { section: "gear", label: "Găng tay" },
  Boots: { section: "gear", label: "Giày" },
  Amulet: { section: "gear", label: "Dây chuyền" },
  Ring: { section: "gear", label: "Nhẫn" },
  Belt: { section: "gear", label: "Thắt lưng" },
  Flask: { section: "gear", label: "Bình" },
  Charm: { section: "gear", label: "Charm" },
  jewel: { section: "jewel", label: "Jewel" },
  relic: { section: "relic", label: "Relic" },
  waystone: { section: "map", label: "Waystone" },
  tablet: { section: "map", label: "Tablet" },
  other: { section: "other", label: "Khác" },
};
const REVIEW_VI = {
  equipped: "Giống món nhân vật đang mặc", duplicate: "Có thể trùng một món đã lưu", changed: "Có thể là bản đã craft lại của một món cũ",
  unidentified: "Chưa identify: chưa biết mod", unknown_base: "Không nhận ra loại đồ (base)",
};
const ARCHIVE_VI = { sold: "Đã bán", discarded: "Đã vứt", replaced: "Đã thay bằng bản mới", merged: "Trùng, đã gộp", not_owned: "Không phải đồ của tôi" };
const STATUS_VI = { available: "Có sẵn", pending: "Chờ xem lại", archived: "Đã cất" };
const ADD_VI = { added: "Đã thêm", review: "Cần xem lại", already: "Đã có trong kho", ignored: "Bỏ qua (loại item chưa hỗ trợ)" };
const EVENT_VI = { add: "Thêm", update: "Sửa", archive: "Cất", restore: "Khôi phục", resolve: "Xử lý", delete: "Xoá" };

const stashState = {
  // scopeId: the stash shown; scopePicked: one the player chose (else the current league's follows the character)
  scopeId: null, scopePicked: null, pendingSel: null, ov: null, filters: { status: "", section: "", q: "", group: "", tab: "", rarity: "", max_level: "" },
  listing: null, collapsedGroups: new Set(), sel: null, detail: null, raw: false, cmp: null, scanTimer: null, lastAdded: -1,
  panel: null, // "paste" | "pob" | null
  checked: new Map(), lastChecked: null, // checked item IDs and their groups, and the last checked ID
  deleting: false,
  lastBatch: null, // { scopeId, eventIds } of the last quick delete: the toast's "Hoàn tác" and Ctrl+Z take it back
  eventsOpen: false,
};
// "Đã cất" only holds items archived by older versions of the app (deleting is for good now).
const STATUS_TABS = [["", "Trong kho"], ["pending", "Chờ xem"], ["archived", "Đã cất (bản cũ)"]];
const SCAN_HELP = "Bấm Bắt đầu quét → chuyển sang PoE2 → rê chuột lên món đồ → Ctrl+C. Chỉ đọc clipboard khi cửa sổ game đang ở trước; thứ đang có trong clipboard lúc bắt đầu bị bỏ qua. Tự dừng sau 5 phút không có món mới. Ứng dụng không gửi phím vào game và không đọc bộ nhớ game.";

function slotName(s) { return SLOT_VI[s] || s; }
function slotShort(s) { return s === "Ring 1" || s === "Ring 2" ? "Nhẫn" : slotName(s); }

// Tooltip for a stash item (parsed game text): same frame as worn items, full requirements.
// value (optional, from appraise): lines at the best (★) or second (☆) tier are highlighted.
function stashTooltip(it, kicker, value) {
  const marks = (value && value.marks) || {};
  const req = it.requirements || {};
  const reqParts = [req.level ? `Level ${req.level}` : null, req.str ? `${req.str} Str` : null, req.dex ? `${req.dex} Dex` : null, req.int ? `${req.int} Int` : null].filter(Boolean);
  const props = { ...(it.properties || {}) };
  delete props.pob;
  const prop = (k, v) => h("div", {}, h("span", { class: "k", text: `${k}: ` }), h("span", { class: "v", text: v }));
  const groups = [];
  const top = Object.entries(props).filter(([, v]) => typeof v === "string" || typeof v === "number").map(([k, v]) => prop(k, String(v)));
  if ((it.sockets || []).length) top.push(prop("Sockets", it.sockets.join(" ")));
  if (top.length) groups.push(top);
  const meta = [];
  if (reqParts.length) meta.push(prop("Requires", reqParts.join(", ")));
  if (it.item_level) meta.push(prop("Item Level", String(it.item_level)));
  if (meta.length) groups.push(meta);
  const mods = it.mods || [];
  const line = (m) => {
    const tag = MOD_TAGS.find((t) => t === m.kind || (m.tags || []).includes(t));
    const mark = m.kind === "explicit" ? marks[m.text] : null;
    const hi = mark && mark.grade ? ` hi-${mark.grade}` : "";
    return h("div", { class: `tt-mod${m.kind === "implicit" ? " implicit" : ""}${tag ? " " + tag : ""}${hi}`,
      title: mark ? mark.label : [m.affix, m.tier ? `tier ${m.tier}` : null].filter(Boolean).join(" · ") || null, text: m.text });
  };
  const enchants = mods.filter((m) => m.kind === "enchant" || m.kind === "rune");
  const implicits = mods.filter((m) => m.kind === "implicit");
  const explicits = mods.filter((m) => !["enchant", "rune", "implicit"].includes(m.kind));
  [enchants, implicits, explicits].forEach((g) => g.length && groups.push(g.map(line)));
  if ((it.unknown_lines || []).length) groups.push(it.unknown_lines.map((l) => h("div", { class: "tt-note", title: "Dòng chưa hiểu, giữ nguyên", text: l })));
  if ((it.flags || []).length) groups.push(it.flags.map((f) => h("div", { class: "tt-flag", text: f })));
  const showBase = it.base && (!it.name || showsBase(it));
  return h("div", { class: `tt ${rarityClass(it)}` },
    h("div", { class: "tt-head" },
      kicker ? h("div", { class: "tt-kicker", text: kicker }) : null,
      h("div", { class: "tt-name", text: it.name || it.base || "?" }),
      showBase ? h("div", { class: "tt-name", text: it.base }) : null),
    groups.length ? h("div", { class: "tt-body" }, groups.map((g, i) => [i ? h("div", { class: "tt-sep" }) : null, g])) : null);
}

const MARKET_VI = {
  sell: ["ok", "Đáng treo market"], check_price: ["warn", "Nên check giá"], low: ["muted", "Giá trị thấp"],
  unknown: ["muted", "Chưa đánh giá được"],
};

// Sell verdict and craft ideas under a stash tooltip (appraise.for_ui). No prices: a hint to check trade.
function marketBox(v) {
  if (!v) return null;
  if (v.error) return h("div", { class: "faint small", text: `Không đánh giá tier được: ${v.error}` });
  const [cls, label] = MARKET_VI[v.verdict.level] || ["muted", v.verdict.level];
  const open = v.open ? [v.open.prefix ? `${v.open.prefix} prefix` : null, v.open.suffix ? `${v.open.suffix} suffix` : null].filter(Boolean) : [];
  return h("div", { class: "market-box" },
    h("div", { class: "row" }, h("span", { class: `pill ${cls}`, text: label }),
      h("span", { class: "faint small", text: v.verdict.why })),
    open.length ? h("div", { class: "small", text: `Còn trống: ${open.join(", ")}` }) : null,
    (v.craft || []).length ? h("ul", { class: "craft-list small" }, v.craft.map((c) => h("li", { text: c }))) : null,
    h("div", { class: "faint small", text: "★ tier cao nhất base roll được · ☆ tier thứ hai · di chuột vào dòng để xem tier. Không có giá: kiểm tra trên trade." }));
}

function renderStash() {
  const root = h("div", { class: "view-inner wide" }, h("div", { class: "muted", text: "Đang tải kho đồ…" }));
  loadStash(root);
  return root;
}

async function loadStash(root) {
  try {
    const ov = await api("stash_overview", stashState.scopePicked);
    stashState.ov = ov;
    if (!ov.scope) { root.replaceChildren(stashNoLeague(ov)); return; }
    stashState.scopeId = ov.scope.scope_id;
    setChildren(root, stashBody(ov));
    loadStashList();
    if (stashState.pendingSel != null) { // opened from another screen (openInStash)
      const id = stashState.pendingSel;
      stashState.pendingSel = null;
      selectItem(id);
    }
    if (ov.scan && ov.scan.running) pollScan();
  } catch (e) {
    root.replaceChildren(h("div", { class: "card error", text: `Không mở được kho đồ: ${e.message}` }));
  }
}

function stashNoLeague(ov) {
  const input = h("input", { type: "text", placeholder: "vd. Standard, Rise of the Abyssal", value: "" });
  return h("div", { class: "card" },
    h("div", { style: "margin-bottom:8px", text: "Chưa biết kho đồ thuộc league nào." }),
    h("div", { class: "muted small", style: "margin-bottom:10px", text: "League lấy từ bản Save của PoB. Import nhân vật trong PoB rồi Save, hoặc nhập tên league:" }),
    h("div", { class: "row" }, input, h("button", {
      class: "btn primary", onclick: async () => {
        try { await api("stash_set_league", input.value); render(); } catch (e) { toast(e.message, true); }
      },
    }, "Dùng league này")));
}

function stashBody(ov) {
  const sc = ov.scope;
  const leagueSel = ov.scopes.length > 1 ? h("select", {
    onchange: (e) => { stashState.scopePicked = stashState.scopeId = Number(e.target.value); stashState.sel = null; render(); },
  }, ov.scopes.map((s) => { const o = h("option", { value: s.scope_id, text: s.league }); if (s.scope_id === sc.scope_id) o.selected = true; return o; })) : null;
  const confirmBtn = h("button", {
    class: "btn small", title: "Bấm khi danh sách đã khớp với kho trong game. Thời điểm này hiện cạnh mọi kết quả tối ưu.",
    onclick: async () => { try { await api("stash_confirm", sc.scope_id); toast("Đã ghi nhận kho đồ đầy đủ"); render(); } catch (e) { toast(e.message, true); } },
  }, "Kho đã đủ");
  const head = h("div", { class: "stage-bar stash-head" },
    h("div", { class: "stage-title" }, "Kho đồ ", h("span", { class: "levels", text: sc.league })),
    leagueSel,
    h("span", { class: "spacer", style: "flex:1" }),
    h("span", { class: "faint small", text: sc.confirmed_at ? `xác nhận đủ ${ago(sc.confirmed_at)}` : "chưa xác nhận kho đủ" }),
    confirmBtn);
  // Every way to add items in one bar: clipboard scan on the left, paste and PoB import on the right.
  stashState.scanEl = h("div", { class: "scan" });
  drawScan(ov.scan, ov.scan_platform);
  const panelBtn = (key, label) => h("button", {
    class: `btn small${stashState.panel === key ? " on" : ""}`, "data-panel": key,
    onclick: () => { stashState.panel = stashState.panel === key ? null : key; drawAddPanel(); },
  }, label);
  stashState.addEl = h("div", {});
  const addBar = h("div", { class: "card add-bar" },
    h("div", { class: "add-row" }, stashState.scanEl,
      h("div", { class: "row add-btns" }, panelBtn("paste", "Dán item"), panelBtn("pob", "Nhập từ PoB"))),
    stashState.addEl);
  drawAddPanel();
  stashState.sectionEl = h("div", { class: "stash-sections" });
  stashState.toolbarEl = h("div", {});
  drawToolbar();
  stashState.listEl = h("div", { class: "stash-list" });
  stashState.detailEl = h("div", { class: "stash-detail" });
  drawDetail();
  return [head, addBar, stashState.sectionEl, stashState.toolbarEl, h("div", { class: "stash-main" }, stashState.listEl, stashState.detailEl),
    stashEvents(ov.events || [])];
}

/* ---------------- clipboard scanning */

function drawScan(scan, platformProblem) {
  const el = stashState.scanEl;
  if (!el) return;
  scan = scan || { running: false };
  if (platformProblem) {
    el.replaceChildren(h("div", { class: "muted", text: `Quét clipboard: ${platformProblem}` }));
    return;
  }
  if (!scan.running) {
    const prefs = state.prefs;
    const tab = h("input", { type: "text", placeholder: "Tên tab (tuỳ chọn)", value: prefs.scanTab || "", class: "compact", style: "width:140px" });
    const sound = h("input", { type: "checkbox" });
    sound.checked = prefs.scanSound !== false;
    const last = scan.session;
    el.replaceChildren(
      h("div", { class: "row" },
        h("button", {
          class: "btn primary small", onclick: async () => {
            state.prefs.scanTab = tab.value; state.prefs.scanSound = sound.checked;
            api("set_prefs", state.prefs).catch(() => {});
            try { const s = await api("scan_start", stashState.scopeId, tab.value || null, sound.checked); drawScan(s); pollScan(); }
            catch (e) { toast(e.message, true); }
          },
        }, "Bắt đầu quét"),
        tab, h("label", { class: "row muted small", style: "gap:4px" }, sound, "Âm báo"),
        h("span", { class: "help", title: SCAN_HELP, text: "?" }),
        last ? h("span", { class: "faint small", text: `Lần trước: +${last.added} món, ${last.review} cần xem, ${last.duplicates} trùng (${scanEndVi(last.end_reason)})` }) : null));
    return;
  }
  const s = scan.session || {};
  const sk = scan.skipped || {};
  setChildren(el,
    h("div", { class: "row" },
      h("span", { class: "pill ok live", text: "Đang quét" }),
      scan.tab ? h("span", { class: "chip", text: `Tab: ${scan.tab}` }) : null,
      h("span", { class: "small", text: `+${s.added || 0} món mới · ${s.review || 0} cần xem · ${s.duplicates || 0} đã có` }),
      sk.other_app ? h("span", { class: "faint small", text: `${sk.other_app} lần copy ngoài game (không đọc)` }) : null,
      h("span", { class: "spacer", style: "flex:1" }),
      h("span", { class: "faint small", text: `tự dừng sau ${Math.ceil((scan.stops_in_seconds || 0) / 60)} phút nếu không có món mới` }),
      h("button", { class: "btn small", onclick: async () => { const r = await api("scan_stop"); drawScan(r); toast(`Đã dừng quét: +${(r.session || {}).added || 0} món`); refreshStashCounts(); } }, "Dừng quét")),
    (scan.events || []).length ? h("div", { class: "scan-events" }, scan.events.slice(0, 4).map((ev) => h("div", { class: "row small" },
      h("span", { class: `pill ${ev.status === "added" ? "ok" : ev.status === "review" ? "warn" : "muted"}`, text: ADD_VI[ev.status] || ev.status }),
      h("span", { class: rarityClass(ev), text: ev.name || "?" }),
      ev.reason && REVIEW_VI[ev.reason] ? h("span", { class: "faint", text: REVIEW_VI[ev.reason] }) : null,
      h("span", { class: "faint", text: ago(ev.at) })))) : h("div", { class: "faint small", style: "margin-top:8px", text: "Chưa có món nào. Trong game: rê chuột lên món đồ, nhấn Ctrl+C." }));
}

function scanEndVi(r) { return { stopped: "đã dừng", timeout: "tự dừng", app_closed: "đóng ứng dụng", interrupted: "bị ngắt" }[r] || r || ""; }

function pollScan() {
  clearInterval(stashState.scanTimer);
  stashState.scanTimer = setInterval(async () => {
    if (state.view !== "stash") { clearInterval(stashState.scanTimer); return; }
    try {
      const s = await api("scan_status");
      drawScan(s);
      const added = s.session ? s.session.added + s.session.review : 0;
      // Keep the current list and selection while the player is working through a batch.
      if (added !== stashState.lastAdded && !stashState.checked.size) { stashState.lastAdded = added; loadStashList(); refreshCountsQuiet(); }
      if (!s.running) { clearInterval(stashState.scanTimer); refreshStashCounts(); }
    } catch (e) { clearInterval(stashState.scanTimer); }
  }, 1000);
}

async function refreshStashCounts() {
  if (state.view === "stash") render();
}

/* ---------------- list and filters */

// Section tabs: one per family of items, with its count and a mark when something waits for review.
function drawSections(counts) {
  const el = stashState.sectionEl;
  if (!el) return;
  const f = stashState.filters;
  const n = (status, section) => section ? counts[status][section] : Object.values(counts[status]).reduce((a, b) => a + b, 0);
  setChildren(el, STASH_SECTIONS.filter(([v]) => v !== "other" || n("available", v) + n("pending", v) + n("archived", v) || f.section === v)
    .map(([v, label]) => h("button", {
      class: f.section === v ? "active" : "", "aria-pressed": String(f.section === v), onclick: () => {
        if (f.section === v) return;
        setStashSection(v);
        stashState.sel = null;
        stashState.detail = null;
        drawDetail();
        loadStashList();
      },
    }, h("span", { text: label }), h("b", { text: String(n("available", v) + n("pending", v)) }),
    n("pending", v) ? h("span", { class: "wait", title: `${n("pending", v)} món chờ xem lại`, text: String(n("pending", v)) }) : null)));
}

// Show a section with the filters that make sense in it; the caller loads the list.
function setStashSection(section) {
  const f = stashState.filters;
  f.section = section;
  f.group = "";
  if (!sectionHasLevel(section)) f.max_level = "";
  drawToolbar();
}

function sectionHasLevel(section) { return section === "" || section === "gear" || section === "jewel"; }

// The section tabs and the filter row, drawn from the stash's current counts and filters.
function drawToolbar() {
  const sc = stashState.ov.scope;
  setChildren(stashState.toolbarEl, stashToolbar(sc));
  drawStashCounts(sc);
}

function drawStashCounts(sc) {
  drawSections(sc.section_counts);
  drawStatusTabs(sc.section_counts);
}

function stashToolbar(sc) {
  const f = stashState.filters;
  const FILTER_KEYS = ["q", "group", "tab", "rarity", "max_level"];
  const filtered = () => FILTER_KEYS.some((k) => f[k] !== "" && f[k] !== null);
  const clear = h("button", { class: "link small", text: "Bỏ lọc", onclick: () => {
    FILTER_KEYS.forEach((k) => { f[k] = ""; });
    drawToolbar();
    loadStashList();
  } });
  const changed = () => { clear.hidden = !filtered(); loadStashList(); };
  let timer;
  const search = h("input", { type: "text", class: "compact search", placeholder: "Tìm tên, base hoặc mod…", value: f.q,
    oninput: (e) => { clearTimeout(timer); timer = setTimeout(() => { f.q = e.target.value; changed(); }, 250); } });
  const opt = (v, t, on) => { const o = h("option", { value: v, text: t }); if (on) o.selected = true; return o; };
  const sel = (key, options, label) => h("select", { class: "compact", title: label, onchange: (e) => { f[key] = e.target.value; changed(); } },
    [["", label], ...options].map(([v, t]) => opt(v, t, String(f[key]) === String(v))));
  const groups = Object.entries(STASH_GROUPS).filter(([, g]) => !f.section || g.section === f.section).map(([v, g]) => [v, g.label]);
  const lvl = h("input", { type: "number", class: "compact", min: 1, max: 100, value: f.max_level, placeholder: "Lv ≤",
    title: "Chỉ hiện đồ yêu cầu level ≤ số này", onchange: (e) => { f.max_level = e.target.value; changed(); } });
  const charLv = state.overview && state.overview.character && state.overview.character.level;
  const layout = h("select", { class: "compact", "aria-label": "Cách sắp xếp kho", onchange: (e) => {
    state.prefs.stashLayout = e.target.value;
    savePrefs();
    loadStashList();
  } }, opt("category", "Theo nhóm", state.prefs.stashLayout !== "recent"),
  opt("recent", "Mới nhất", state.prefs.stashLayout === "recent"));
  clear.hidden = !filtered();
  stashState.statusEl = h("div", { class: "seg status-tabs" });
  return h("div", { class: "toolbar" },
    stashState.statusEl, search,
    groups.length > 1 ? sel("group", groups, "Mọi loại") : null,
    sel("rarity", [["NORMAL", "Normal"], ["MAGIC", "Magic"], ["RARE", "Rare"], ["UNIQUE", "Unique"]], "Mọi độ hiếm"),
    sc.tabs.length ? sel("tab", sc.tabs.map((t) => [t, t]), "Mọi tab") : null,
    sectionHasLevel(f.section) ? [lvl,
      charLv ? h("button", { class: "link small", title: "Chỉ hiện đồ nhân vật mặc được bây giờ",
        onclick: () => { f.max_level = charLv; lvl.value = charLv; changed(); }, text: `≤ lv nhân vật (${charLv})` }) : null] : null,
    clear, h("span", { class: "spacer" }), layout);
}

// Status tabs with the counts of the section shown: Trong kho (available + waiting for review), Chờ xem, Đã cất.
function drawStatusTabs(counts) {
  const el = stashState.statusEl;
  if (!el) return;
  const f = stashState.filters;
  const of = (status) => f.section ? counts[status][f.section] : Object.values(counts[status]).reduce((a, b) => a + b, 0);
  const n = { "": of("available") + of("pending"), pending: of("pending"), archived: of("archived") };
  setChildren(el, STATUS_TABS.filter(([v]) => !v || n[v] || f.status === v).map(([v, label]) =>
    h("button", {
      class: `${f.status === v ? "active" : ""}${v === "pending" && n.pending ? " warn" : ""}`,
      onclick: () => {
        if (f.status === v) return;
        f.status = v;
        stashState.sel = null;
        stashState.detail = null;
        drawStatusTabs(counts);
        drawDetail();
        loadStashList();
      },
    }, label, h("b", { text: String(n[v]) }))));
}

function clearStashChecks() {
  stashState.checked = new Map();
  stashState.lastChecked = null;
}

function stashRows(visibleOnly = false) {
  const listing = stashState.listing;
  if (!listing) return [];
  if (listing.recent) return listing.recent.items;
  return (listing.groups || []).filter((group) => !visibleOnly || !stashState.collapsedGroups.has(group.group))
    .flatMap((group) => group.items);
}

function stashGroup(item) {
  return item.group || "other";
}

// The column that tells similar items apart: slot, Waystone tier, uses left on a tablet, or base.
function stashKind(it) {
  if (it.category === "waystone") return it.tier ? `Tier ${it.tier}` : "";
  if (it.category === "tablet") return it.uses_remaining === undefined ? "" : `${it.uses_remaining} lượt`;
  if (it.category === "relic" || it.category === "jewel") return (it.base || "").replace(/ Relic$/, "");
  return (it.slots || []).filter((s) => !s.endsWith("Swap")).slice(0, 1).map(slotShort).join("");
}

// A magic item's name already contains its base.
function showsBase(it) { return Boolean(it.name && it.base && !it.name.includes(it.base)); }

async function loadStashList() {
  const el = stashState.listEl;
  if (!el) return;
  const f = stashState.filters;
  const filters = {};
  if (f.status) filters.status = [f.status]; else filters.status = ["available", "pending"];
  ["section", "q", "group", "tab", "rarity", "max_level"].forEach((k) => { if (f[k] !== "" && f[k] !== null) filters[k] = f[k]; });
  const listing = { scopeId: stashState.scopeId, filters, total: 0, groups: null, recent: null, changes: 0 };
  stashState.listing = listing;
  clearStashChecks();
  el.replaceChildren(h("div", { class: "muted small", style: "padding:12px", text: "Đang tải…" }));
  try {
    if (state.prefs.stashLayout === "recent") {
      listing.recent = await api("stash_list", listing.scopeId, filters, null, 60);
      listing.total = listing.recent.total;
    } else {
      const result = await api("stash_groups", listing.scopeId, filters);
      const order = Object.keys(STASH_GROUPS);
      const rank = (group) => order.includes(group) ? order.indexOf(group) : order.length;
      listing.groups = result.groups.sort((a, b) => rank(a.group) - rank(b.group));
      listing.total = result.total;
    }
    if (listing === stashState.listing && el === stashState.listEl) drawList();
  } catch (e) {
    if (listing === stashState.listing) el.replaceChildren(h("div", { class: "error", style: "padding:12px", text: e.message }));
  }
}

async function loadMoreStashRows(page) {
  if (page.loading || !page.next_cursor) return;
  const listing = stashState.listing;
  const changes = listing.changes;
  const filters = page.group ? { ...listing.filters, group: page.group } : listing.filters;
  page.loading = true;
  drawList();
  try {
    const more = await api("stash_list", listing.scopeId, filters, page.next_cursor, page.group ? 40 : 60);
    if (listing !== stashState.listing || listing.changes !== changes) return;
    listing.total += more.total - page.total;
    page.total = more.total;
    page.items.push(...more.items);
    page.next_cursor = more.next_cursor;
  } catch (e) {
    if (listing === stashState.listing) toast(e.message, true);
  } finally {
    page.loading = false;
    if (listing === stashState.listing) drawList();
  }
}

async function checkStashGroup(group, on) {
  const listing = stashState.listing;
  const checked = stashState.checked;
  const changes = listing.changes;
  stashState.lastChecked = null;
  if (!on) {
    for (const [id, key] of checked) if (key === group.group) checked.delete(id);
    drawList();
    return;
  }
  group.selecting = true;
  drawList();
  try {
    const ids = await api("stash_matching_ids", listing.scopeId, { ...listing.filters, group: group.group });
    if (listing === stashState.listing && checked === stashState.checked && listing.changes === changes) {
      ids.forEach((id) => checked.set(id, group.group));
    }
  } catch (e) {
    if (listing === stashState.listing) toast(e.message, true);
  } finally {
    group.selecting = false;
    if (listing === stashState.listing) drawList();
  }
}

function stashLoadMore(page) {
  return page.next_cursor ? h("button", { class: "btn small", disabled: page.loading,
    onclick: () => loadMoreStashRows(page) }, page.loading ? "Đang tải…" : "Tải thêm") : null;
}

function stashGroupRows(group, renderRow, selected) {
  const name = STASH_GROUPS[group.group]?.label || group.group;
  const collapsed = stashState.collapsedGroups.has(group.group);
  const cb = h("input", { type: "checkbox", disabled: group.selecting, "aria-label": `Chọn cả nhóm ${name}`,
    title: `Chọn cả nhóm ${name} theo bộ lọc hiện tại`, onchange: (e) => checkStashGroup(group, e.target.checked) });
  cb.checked = selected > 0 && selected >= group.total;
  cb.indeterminate = group.selecting || (selected > 0 && !cb.checked);
  const count = group.items.length < group.total && !collapsed ? `${group.items.length} / ${group.total}` : group.total;
  const toggle = h("button", { class: "stash-group-toggle", "aria-expanded": String(!collapsed), onclick: () => {
    if (collapsed) stashState.collapsedGroups.delete(group.group); else stashState.collapsedGroups.add(group.group);
    stashState.lastChecked = null;
    drawList();
    stashState.listEl.querySelector(`[data-group="${CSS.escape(group.group)}"] .stash-group-toggle`)?.focus();
  } }, h("span", { class: "stash-group-arrow", "aria-hidden": "true", text: collapsed ? "▸" : "▾" }),
    h("b", { text: name }), h("span", { class: "faint small", text: `${count} món` }));
  return h("tbody", {},
    h("tr", { class: "stash-group-heading", "data-group": group.group },
      h("td", { class: "cb" }, cb), h("th", { colspan: 5, scope: "rowgroup" }, toggle)),
    collapsed ? null : [group.items.map(renderRow), group.next_cursor ? h("tr", {},
      h("td", { colspan: 6, class: "stash-group-more" }, stashLoadMore(group))) : null]);
}

function drawList() {
  const el = stashState.listEl;
  const listing = stashState.listing;
  if (!el || !listing || (!listing.groups && !listing.recent)) return;
  const items = stashRows(true);
  const checked = stashState.checked;
  const archivedView = stashState.filters.status === "archived";
  if (!listing.groups?.length && !listing.recent?.items.length && !listing.recent?.next_cursor) {
    const c = stashState.ov && stashState.ov.scope && stashState.ov.scope.counts;
    const any = c && (c.available + c.pending + c.archived);
    el.replaceChildren(h("div", { class: "empty" }, any ? (archivedView ? "Không còn món nào đã cất." : "Chưa có món nào ở mục này, hoặc không món nào khớp bộ lọc.") : "Kho đồ trống.",
      any ? null : [h("br"), "Bấm “Bắt đầu quét” rồi Ctrl+C trong game, hoặc “Dán item” / “Nhập từ PoB”.",
        h("div", { class: "faint small", style: "max-width:520px;margin:8px auto 0", text: SCAN_HELP })]));
    return;
  }
  const visibleChecked = items.filter((it) => checked.has(it.id)).length;
  const all = h("input", { type: "checkbox", disabled: !items.length, "aria-label": "Chọn mọi món đang hiện",
    title: "Chọn mọi món đang hiện", onchange: (e) => {
    for (const it of items) {
      if (e.target.checked) checked.set(it.id, stashGroup(it)); else checked.delete(it.id);
    }
    stashState.lastChecked = null;
    drawList();
  } });
  all.checked = visibleChecked > 0 && visibleChecked === items.length;
  all.indeterminate = visibleChecked > 0 && visibleChecked < items.length;
  const bar = checked.size
    ? h("div", { class: "list-bar bulk" },
      h("b", { text: `Đã chọn ${checked.size} món` }),
      h("button", { class: "btn small danger", title: "Xoá khỏi kho (hoàn tác được)", onclick: () => stashDelete([...checked.keys()]) }, "Xoá"),
      h("button", { class: "link small", text: "Bỏ chọn", onclick: () => { clearStashChecks(); drawList(); } }),
      h("span", { class: "spacer" }),
      h("span", { class: "faint small", text: "Delete: xoá · Esc: bỏ chọn" }))
    : h("div", { class: "list-bar" },
      h("span", { class: "faint small", text: `${listing.total} món` }),
      h("span", { class: "spacer" }),
      archivedView
        ? h("button", { class: "link small danger", text: "Xoá hết", onclick: stashDeleteArchived })
        : h("span", { class: "faint small", text: "↑ ↓ chọn món · Delete xoá · Shift+click chọn nhiều" }));
  const row = (it) => {
    const cb = h("input", { type: "checkbox", "aria-label": `Chọn ${it.name || it.base || "món đồ"}`,
      onclick: (e) => { e.stopPropagation(); toggleCheck(it.id, e.target.checked, e.shiftKey); } });
    cb.checked = checked.has(it.id);
    const quick = h("button", { class: "row-act del", title: "Xoá khỏi kho (hoàn tác được)", text: "Xoá",
      onclick: (e) => { e.stopPropagation(); stashDelete([it.id]); } });
    const loose = !(it.slots || []).length; // jewels, relics, map items: chosen by their modifiers, not by slot
    return h("tr", {
      class: `clickable${it.id === stashState.sel ? " sel" : ""}${checked.has(it.id) ? " checked" : ""}`,
      "data-id": it.id, onclick: () => selectItem(it.id),
    },
      h("td", { class: "cb" }, cb),
      h("td", { class: "iname-cell" },
        h("div", { class: "iline" },
          h("span", { class: rarityClass(it) + " iname", text: it.name || it.base }),
          showsBase(it) ? h("span", { class: "faint small ibase", text: it.base }) : null,
          it.status === "pending" ? h("span", { class: "pill warn", text: "chờ xem" }) : null,
          it.status === "archived" ? h("span", { class: "pill muted", text: ARCHIVE_VI[it.archived_reason] || "đã cất" }) : null,
          it.corrupted ? h("span", { class: "tt-flag small", text: "Corrupted" }) : null),
        loose && (it.mods || []).length ? h("div", { class: "imods", title: it.mods.join("\n"), text: it.mods.join(" · ") }) : null),
      h("td", { class: "small", text: stashKind(it) }),
      loose && !it.required_level ? h("td", { class: "small num faint", title: "Item Level", text: it.item_level ? `i${it.item_level}` : "" })
        : h("td", { class: "small num", title: "Level yêu cầu", text: it.required_level || "" }),
      h("td", { class: "small muted", text: it.tab || "" }),
      h("td", { class: "act" }, quick));
  };
  const selectedByGroup = new Map();
  for (const key of checked.values()) selectedByGroup.set(key, (selectedByGroup.get(key) || 0) + 1);
  setChildren(el, bar,
    h("table", { class: "list stash-table" },
      h("thead", {}, h("tr", {}, h("th", { class: "cb" }, all), h("th", { text: "Món đồ" }), h("th", { text: "Loại" }), h("th", { text: "Lv" }), h("th", { text: "Tab" }), h("th", {}))),
      listing.groups ? listing.groups.map((group) => stashGroupRows(group, row, selectedByGroup.get(group.group) || 0))
        : h("tbody", {}, items.map(row))),
    listing.recent?.next_cursor ? h("div", { class: "list-more" }, stashLoadMore(listing.recent)) : null);
}

// Tick a row; with Shift, every row between it and the one ticked before.
function toggleCheck(id, on, range) {
  const items = stashRows(true);
  const index = items.findIndex((it) => it.id === id);
  const last = range ? items.findIndex((it) => it.id === stashState.lastChecked) : -1;
  const [from, to] = last >= 0 ? [Math.min(last, index), Math.max(last, index)] : [index, index];
  for (const it of items.slice(from, to + 1)) {
    if (on) stashState.checked.set(it.id, stashGroup(it)); else stashState.checked.delete(it.id);
  }
  stashState.lastChecked = id;
  drawList();
}

/* ---------------- quick delete */

// Answer a review. Keeping the item reloads it; "same" and "not mine" delete it (undo brings it back).
async function resolveReview(d, action) {
  try {
    const r = await api("stash_resolve", d.id, action, d.version);
    if (r.deleted) {
      dropFromList([d.id]);
      toast(`Đã xoá ${d.name || d.base || "món này"}`, false, setBatch([r.event_id]));
      return;
    }
    toast("Đã xử lý");
    await selectItem(d.id);
    loadStashList();
    refreshCountsQuiet();
  } catch (e) { toast(e.message, true); }
}

// Rows that left the current view (deleted, restored): drop them in place, so the list keeps the
// pages loaded and its scroll; the selection moves to the next row for deleting one after another.
function dropFromList(ids, selected = stashState.checked) {
  const listing = stashState.listing;
  const gone = new Set(ids);
  const items = stashRows(true);
  const selIndex = items.findIndex((it) => it.id === stashState.sel);
  const removed = new Map(ids.map((id) => [id, selected.get(id)]));
  for (const it of stashRows()) if (gone.has(it.id)) removed.set(it.id, stashGroup(it));
  if (listing) {
    listing.changes++;
    if (listing.groups) {
      const removedByGroup = new Map();
      for (const key of removed.values()) {
        removedByGroup.set(key, (removedByGroup.get(key) || 0) + 1);
      }
      for (const group of listing.groups) {
        group.items = group.items.filter((it) => !gone.has(it.id));
        group.total = Math.max(group.items.length, group.total - (removedByGroup.get(group.group) || 0));
      }
      listing.groups = listing.groups.filter((group) => group.total > 0);
      listing.total = listing.groups.reduce((total, group) => total + group.total, 0);
    } else if (listing.recent) {
      const page = listing.recent;
      const previousCount = page.items.length;
      page.items = page.items.filter((it) => !gone.has(it.id));
      page.total -= previousCount - page.items.length;
      listing.total = page.total;
    }
  }
  ids.forEach((id) => stashState.checked.delete(id));
  stashState.lastChecked = null;
  if (gone.has(stashState.sel)) {
    const rest = stashRows(true);
    const next = rest[Math.max(0, Math.min(selIndex, rest.length - 1))];
    if (next) selectItem(next.id);
    else { stashState.sel = null; stashState.detail = null; drawDetail(); drawList(); }
  } else drawList();
  refreshCountsQuiet();
}

function itemsLabel(ids) {
  if (ids.length !== 1) return `${ids.length} món`;
  const it = stashRows().find((x) => x.id === ids[0]) || (stashState.detail && stashState.detail.id === ids[0] ? stashState.detail : null);
  return it ? `“${it.name || it.base}”` : "1 món";
}

function setBatch(eventIds, scopeId = stashState.scopeId) {
  stashState.lastBatch = eventIds && eventIds.length ? { scopeId, eventIds } : null;
  return stashState.lastBatch ? { label: "Hoàn tác", run: undoLastBatch } : null;
}

// Delete: the items leave the stash for good, with no question asked. A slip is taken back with the
// toast's "Hoàn tác", Ctrl+Z, or later from Thay đổi gần đây (the event keeps the deleted item).
async function stashDelete(ids) {
  if (!ids.length || stashState.deleting) return;
  const label = itemsLabel(ids);
  const { listing, scopeId } = stashState;
  const selected = new Map(stashState.checked);
  stashState.deleting = true;
  try {
    const r = await api("stash_delete", scopeId, ids);
    if (scopeId === stashState.scopeId && state.view === "stash") {
      if (listing === stashState.listing && (listing?.groups || listing?.recent)) dropFromList(ids, selected);
      else { loadStashList(); refreshCountsQuiet(); }
    }
    toast(`Đã xoá ${label}`, false, setBatch(r.event_ids, scopeId));
  } catch (e) { toast(e.message, true); }
  finally { stashState.deleting = false; }
}

// Items archived by an older version of the app: all of them in one go.
async function stashDeleteArchived() {
  try {
    const r = await api("stash_delete_archived", stashState.scopeId);
    const undo = setBatch(r.event_ids);
    stashState.filters.status = "";
    stashState.sel = null;
    stashState.detail = null;
    render();
    toast(`Đã xoá ${r.deleted} món đã cất`, false, undo);
  } catch (e) { toast(e.message, true); }
}

async function undoLastBatch() {
  const b = stashState.lastBatch;
  if (!b) return;
  stashState.lastBatch = null;
  try {
    const r = await api("stash_undo_many", b.scopeId, b.eventIds);
    toast(`Đã hoàn tác ${r.undone} món`);
    if (state.view === "stash" && b.scopeId === stashState.scopeId) {
      loadStashList(); refreshCountsQuiet(); if (stashState.sel) selectItem(stashState.sel);
    }
  } catch (e) { toast(e.message, true); }
}

// Keys on the Kho đồ screen (not while typing): ↑/↓ move the selection, Delete deletes the ticked
// rows or the selected one, Esc clears the ticks, Ctrl+Z takes back the last delete.
document.addEventListener("keydown", (e) => {
  if (state.view !== "stash" || !stashState.listEl || !stashState.listEl.isConnected || document.querySelector("dialog[open]")) return;
  const t = e.target;
  if (t && (t.isContentEditable || t.tagName === "TEXTAREA" || t.tagName === "SELECT" || (t.tagName === "INPUT" && t.type !== "checkbox"))) return;
  const items = stashRows(true);
  if (e.key === "ArrowDown" || e.key === "ArrowUp") {
    if (!items.length) return;
    e.preventDefault();
    const i = items.findIndex((it) => it.id === stashState.sel);
    const next = items[i < 0 ? 0 : Math.max(0, Math.min(items.length - 1, i + (e.key === "ArrowDown" ? 1 : -1)))];
    if (next.id === stashState.sel) return;
    selectItem(next.id);
    const row = stashState.listEl.querySelector(`tr[data-id="${next.id}"]`);
    if (row) row.scrollIntoView({ block: "nearest" });
  } else if (e.key === "Delete") {
    const ids = stashState.checked.size ? [...stashState.checked.keys()]
      : items.some((it) => it.id === stashState.sel) ? [stashState.sel] : [];
    if (!ids.length) return;
    e.preventDefault();
    stashDelete(ids);
  } else if (e.key === "Escape" && stashState.checked.size) {
    clearStashChecks();
    drawList();
  } else if ((e.ctrlKey || e.metaKey) && !e.shiftKey && e.key.toLowerCase() === "z" && stashState.lastBatch) {
    e.preventDefault();
    undoLastBatch();
  }
});

async function selectItem(id) {
  stashState.sel = id;
  stashState.cmp = null;
  stashState.raw = false;
  drawList();
  const loading = { loading: true };
  stashState.detail = loading;
  drawDetail();
  let detail;
  try { detail = await api("stash_item", id, false); }
  catch (e) { detail = { error: e.message }; }
  if (stashState.sel !== id || stashState.detail !== loading) return;
  stashState.detail = detail;
  drawDetail();
}

/* ---------------- item detail */

function drawDetail() {
  const el = stashState.detailEl;
  if (!el) return;
  const d = stashState.detail;
  if (!stashState.sel || !d) { el.replaceChildren(h("div", { class: "empty small", text: "Chọn một món để xem chi tiết và so sánh." })); return; }
  if (d.loading) { el.replaceChildren(h("div", { class: "muted", text: "Đang tải…" })); return; }
  if (d.error) { el.replaceChildren(h("div", { class: "error", text: d.error })); return; }
  const act = async (fn, msg) => {
    try { await fn(); if (msg) toast(msg); await selectItem(d.id); loadStashList(); refreshCountsQuiet(); }
    catch (e) { toast(e.message, true); }
  };
  const parts = [stashTooltip(d, `${STATUS_VI[d.status] || d.status}${d.status === "archived" && d.archived_reason ? " · " + (ARCHIVE_VI[d.archived_reason] || d.archived_reason) : ""}`, d.value)];
  if (d.status === "pending") {
    const choices = [["distinct", "Là món khác, giữ cả hai"], ["same", "Là cùng một món, xoá bản này"]];
    if (d.review_reason === "changed") choices.push(["replace", "Bản mới của món cũ (xoá món cũ)"]);
    choices.push(["not_owned", "Không phải đồ của tôi"]);
    if (d.review_reason === "unidentified" || d.review_reason === "unknown_base" || d.review_reason === "equipped") choices[0] = ["distinct", "Vẫn lưu vào kho"];
    parts.push(h("div", { class: "card warnbox" },
      h("div", { class: "row", style: "margin-bottom:8px" }, h("span", { text: d.type === "Tablet" && d.review_reason === "changed" ? "Giống một tablet đã lưu nhưng khác số lượt còn lại"
        : REVIEW_VI[d.review_reason] || "Cần xem lại" }),
        d.duplicate_of ? h("button", { class: "link small", onclick: () => selectItem(d.duplicate_of), text: `Xem món đã lưu (#${d.duplicate_of})` }) : null),
      h("div", { class: "row", style: "gap:6px" }, choices.map(([a, label]) => h("button", {
        class: "btn small", onclick: () => resolveReview(d, a),
      }, label)))));
  }
  const canCompare = (d.slots || []).some((s) => !s.endsWith("Swap") && !s.startsWith("Flask") && !s.startsWith("Charm"));
  parts.push(h("div", { class: "row detail-actions" },
    d.status === "archived"
      ? [h("button", { class: "btn small", title: "Đưa lại vào kho",
        onclick: () => act(() => api("stash_set_status", d.id, "available", null, d.version), "Đã khôi phục") }, "Khôi phục"),
        h("button", { class: "btn small danger", title: "Xoá khỏi kho (hoàn tác được) · phím Delete", onclick: () => stashDelete([d.id]) }, "Xoá")]
      : [canCompare ? h("button", { class: "btn primary small", onclick: () => runCompare({ item_id: d.id }) }, "So sánh với đồ đang mặc") : null,
        h("span", { class: "spacer" }),
        h("button", { class: "btn small danger", title: "Xoá khỏi kho (hoàn tác được) · phím Delete", onclick: () => stashDelete([d.id]) }, "Xoá")]));
  parts.push(marketBox(d.value));
  // The tab is saved when the field is left or Enter is pressed: no separate button.
  const tabInput = h("input", { type: "text", class: "compact", value: d.tab || "", placeholder: "chưa đặt", style: "width:110px",
    title: "Tab trong kho game. Enter để lưu.", onkeydown: (e) => { if (e.key === "Enter") e.target.blur(); },
    onchange: async (e) => {
      try {
        const it = await api("stash_set_tab", d.id, e.target.value, d.version);
        Object.assign(d, { tab: it.tab, version: it.version });
        const row = stashRows().find((x) => x.id === d.id);
        if (row) Object.assign(row, { tab: it.tab, version: it.version });
        drawList();
        toast(it.tab ? `Đã chuyển sang tab ${it.tab}` : "Đã bỏ tab");
      } catch (err) { toast(err.message, true); e.target.value = d.tab || ""; }
    } });
  parts.push(h("div", { class: "row detail-meta" },
    h("label", { class: "row small muted", style: "gap:6px" }, "Tab", tabInput),
    h("button", { class: "link small", onclick: async () => {
      stashState.raw = !stashState.raw;
      if (stashState.raw && !d.raw) { try { Object.assign(d, await api("stash_item", d.id, true)); } catch (e) { toast(e.message, true); } }
      drawDetail();
    }, text: stashState.raw ? "Ẩn văn bản gốc" : "Văn bản gốc" }),
    h("span", { class: "spacer" }),
    h("span", { class: "faint small", text: `thêm ${ago(d.created_at)} · ${d.source === "clipboard" ? "Ctrl+C" : d.source === "pob" ? "từ PoB" : "dán tay"}` })));
  if (stashState.raw && d.raw) parts.push(h("pre", { class: "rawtext", text: d.raw }));
  if (stashState.cmp) parts.push(compareView(stashState.cmp));
  else if ((d.equipped || []).length) {
    parts.push(h("div", { class: "muted small", text: "Đang mặc ở ô tương ứng:" }),
      ...d.equipped.map((e) => itemTooltip(e, `Đang mặc · ${slotName(e.slot)}`)));
  }
  setChildren(el, parts);
}

async function refreshCountsQuiet() {
  try {
    const ov = await api("stash_overview", stashState.scopeId);
    stashState.ov = ov;
    if (ov.scope) drawStashCounts(ov.scope);
    drawEvents(ov.events || []);
  } catch (e) { /* the list stays usable */ }
}

/* ---------------- comparison (raw text + PoB simulation) */

function compareCall(what) {
  return api("compare_item", what.item_id ?? null, what.text ?? null, null, calcRequest(), 1);
}

async function runCompare(what) {
  stashState.cmp = { loading: true };
  drawDetail();
  try { stashState.cmp = await compareCall(what); } catch (e) { stashState.cmp = { error: e.message }; }
  if (state.view === "stash") drawDetail();
}

const KEY_METRICS = ["dps", "hit_dps", "life", "energy_shield", "ehp", "armour", "evasion", "fire_res", "cold_res", "lightning_res", "chaos_res", "str", "dex", "int", "spirit", "spirit_unreserved", "mana", "movement_speed", "attack_rate", "crit_chance"];

function deltaCell(m, digits) {
  if (m.change === null || m.change === undefined) return h("td", { class: "faint", text: "–" });
  const good = m.change === 0 ? "" : (m.change > 0) === m.higher_is_better ? "up" : "down";
  const pct = m.percent === null || m.percent === undefined ? "" : ` (${m.percent > 0 ? "+" : ""}${fmt(m.percent, 1)}%)`;
  return h("td", { class: `delta ${good}`, text: `${m.change > 0 ? "+" : ""}${fmt(m.change, digits)}${pct}` });
}

function metricsTable(metrics, showAll) {
  const rows = KEY_METRICS.filter((k) => metrics[k] && (showAll || metrics[k].change) && (metrics[k].before !== null || metrics[k].after !== null));
  if (!rows.length) return h("div", { class: "muted small", text: "Không chỉ số nào thay đổi." });
  return h("table", { class: "list metrics" },
    h("tr", {}, h("th", { text: "Chỉ số" }), h("th", { text: "Trước" }), h("th", { text: "Sau" }), h("th", { text: "Thay đổi" })),
    rows.map((k) => {
      const m = metrics[k];
      const digits = ["dps", "hit_dps", "attack_rate", "crit_chance", "movement_speed"].includes(k) ? 1 : 0;
      return h("tr", {}, h("td", { text: m.label }), h("td", { text: fmt(m.before, digits) }), h("td", { text: fmt(m.after, digits) }), deltaCell(m, digits));
    }));
}

const PROBLEM_VI = { level_too_low: "chưa đủ level", not_valid_for_slot: "không lắp được vào ô này với đồ hiện tại", item_not_parsed: "PoB không đọc được món này", unknown_slot: "ô không tồn tại" };

function compareView(c) {
  if (c.loading) return h("div", { class: "card" }, h("span", { class: "spinner" }), " Đang tính bằng Path of Building…");
  if (c.error) return h("div", { class: "card error", text: c.error });
  const setup = c.setup;
  return h("div", { class: "cmp" },
    setup ? h("div", { class: "faint small", text: `Skill tính: ${setup.skill || "?"}${setup.skill_part ? " (" + setup.skill_part + ")" : ""} · kháng phạt ${setup.resistance_penalty} · bản lưu PoB ${ago(c.snapshot.saved_at)}` }) : null,
    c.slots.map((s) => {
      const sim = s.simulation || {};
      const head = h("div", { class: "row cmp-head" }, h("b", { text: slotName(s.slot) }),
        s.equipped ? h("span", { class: "muted small" }, "thay ", h("span", { class: rarityClass(s.equipped), text: s.equipped.name || s.equipped.base })) : h("span", { class: "muted small", text: "ô đang trống" }));
      let simBlock;
      if (sim.status === "verified") {
        const warn = [];
        (sim.problems || []).forEach((p) => warn.push(PROBLEM_VI[p.reason] || p.reason));
        (sim.attribute_failures || []).forEach((f) => warn.push(`${f.name || slotName(f.slot)} cần ${f.need} ${f.attribute.toUpperCase()}, sẽ có ${fmt(f.have)}`));
        simBlock = h("div", {},
          h("div", { class: "row small" }, h("span", { class: "pill ok", text: "PoB tính" }), sim.wearable ? null : h("span", { class: "pill bad", text: "không mặc được" }),
            sim.cached ? h("span", { class: "faint", text: "(kết quả đã lưu)" }) : null),
          warn.length ? h("div", { class: "error small", text: warn.join(" · ") }) : null,
          (sim.build_requirements_worse || []).length ? h("div", { class: "small warntext", text: `Thiếu thuộc tính cho gem/đồ khác: ${sim.build_requirements_worse.map((u) => `${u.attribute} ${fmt(u.have)}/${u.need}`).join(", ")}` }) : null,
          (sim.unsupported_mods || []).length ? h("div", { class: "small warntext", title: sim.unsupported_mods.join("\n"), text: `PoB không tính ${sim.unsupported_mods.length} dòng mod (di chuột để xem)` }) : null,
          metricsTable(sim.metrics));
      } else {
        const why = sim.status === "invalid" ? `Không lắp được: ${(sim.problems || []).map((p) => PROBLEM_VI[p.reason] || p.reason).join(", ") || sim.reason}`
          : sim.status === "unavailable" ? `Chưa tính được bằng PoB: ${sim.reason}` : sim.status === "failed" ? `PoB báo lỗi: ${sim.reason}`
          : sim.reason && sim.reason.startsWith("unidentified") ? "Item chưa giám định (Unidentified): mod còn ẩn nên không tính. Giám định trong game rồi Ctrl+C lại." : "Chưa tính.";
        simBlock = h("div", { class: "small muted", text: why });
      }
      const raw = s.raw || {};
      const rawBlock = h("details", { class: "rawdiff" }, h("summary", { text: "So sánh dòng mod (chỉ là văn bản, không phải tính toán)" }),
        raw.gained && raw.gained.length ? raw.gained.map((l) => h("div", { class: "delta up", text: `+ ${l}` })) : null,
        raw.lost && raw.lost.length ? raw.lost.map((l) => h("div", { class: "delta down", text: `− ${l}` })) : null,
        (raw.changed || []).map((ch) => h("div", { class: `delta ${ch.better ? "up" : "down"}`, text: `${ch.old}  →  ${ch.new}` })),
        !(raw.gained || []).length && !(raw.lost || []).length && !(raw.changed || []).length ? h("div", { class: "faint", text: "Giống nhau." }) : null);
      return h("div", { class: "card cmp-slot" }, head, simBlock, rawBlock);
    }));
}

/* ---------------- adding items */

function drawAddPanel() {
  const el = stashState.addEl;
  if (!el) return;
  document.querySelectorAll(".add-btns button[data-panel]").forEach((b) => b.classList.toggle("on", b.dataset.panel === stashState.panel));
  if (stashState.panel === "paste") el.replaceChildren(pastePanel());
  else if (stashState.panel === "pob") el.replaceChildren(pobImportPanel());
  else el.replaceChildren();
}

// A panel under the add bar (paste, PoB import), closed again with its ✕ or its button.
function addPanel(title, meta, ...body) {
  return h("div", { class: "add-panel" },
    h("div", { class: "section-head" }, h("h2", { text: title }), meta ? h("span", { class: "meta", text: meta }) : null,
      h("span", { class: "spacer", style: "flex:1" }),
      h("button", { class: "link small", title: "Đóng", onclick: () => { stashState.panel = null; drawAddPanel(); }, text: "Đóng" })),
    body);
}

function pastePanel() {
  const ta = h("textarea", { placeholder: "Dán văn bản item (Ctrl+C trong game, hoặc item từ PoB)…", style: "min-height:140px" });
  const tab = h("input", { type: "text", placeholder: "Tab (tuỳ chọn)", class: "compact", style: "width:140px" });
  const out = h("div", {});
  const preview = async () => {
    out.replaceChildren(h("div", { class: "muted small", text: "Đang đọc…" }));
    try {
      const p = await api("stash_preview", ta.value);
      const would = p.would || {};
      out.replaceChildren(h("div", { class: "paste-preview" }, stashTooltip({ ...p.item, mods: [...(p.item.implicits || []).map((t) => ({ text: t, kind: "implicit" })), ...(p.item.runes || []).map((t) => ({ text: t, kind: "rune" })), ...(p.item.explicits || []).map((t) => ({ text: t, kind: "explicit" }))] }, "Xem trước", p.value),
        h("div", {}, marketBox(p.value),
          h("div", { class: "small", text: would.action === "add" ? "Sẽ thêm vào kho." : would.action === "review" ? `Sẽ lưu và chờ xem lại: ${REVIEW_VI[would.reason] || would.reason}` : would.action === "already" ? "Món này đã có trong kho." : "Loại item này chưa được hỗ trợ." }),
          (p.item.slots || []).length ? h("div", { class: "faint small", text: `Ô: ${p.item.slots.filter((s) => !s.endsWith("Swap")).map(slotName).join(", ")}` }) : null,
          (p.item.warnings || []).length ? h("div", { class: "faint small", text: `Lưu ý: ${p.item.warnings.join(", ")}` }) : null,
          h("div", { class: "row", style: "margin-top:8px" },
            would.action === "add" || would.action === "review" ? h("button", { class: "btn primary small", onclick: save }, "Lưu vào kho") : null,
            (p.item.slots || []).some((s) => GEAR.includes(s)) ? h("button", { class: "btn small", onclick: async () => {
              const box = h("div", { style: "margin-top:10px" }, compareView({ loading: true }));
              out.append(box);
              try { box.replaceChildren(compareView(await compareCall({ text: ta.value }))); }
              catch (e) { box.replaceChildren(compareView({ error: e.message })); }
            } }, "So sánh với đồ đang mặc") : null))));
    } catch (e) { out.replaceChildren(h("div", { class: "error small", text: e.message })); }
  };
  const save = async () => {
    try {
      const r = await api("stash_add", ta.value, stashState.scopeId, tab.value || null);
      toast(ADD_VI[r.status] || r.status, r.status === "ignored");
      if (r.status === "added" || r.status === "review") {
        stashState.collapsedGroups.delete(r.group);
        if (stashState.filters.section && stashState.filters.section !== r.section) setStashSection(r.section);
        ta.value = ""; out.replaceChildren(); loadStashList(); refreshCountsQuiet(); if (r.item_id) selectItem(r.item_id);
      }
    } catch (e) { toast(e.message, true); }
  };
  return addPanel("Dán item", "văn bản Ctrl+C trong game hoặc item của PoB",
    ta, h("div", { class: "row", style: "margin-top:8px" }, h("button", { class: "btn small", onclick: preview }, "Xem trước"), tab), out);
}

function pobImportPanel() {
  const body = h("div", {}, h("div", { class: "muted small", text: "Đang đọc bản Save PoB mới nhất…" }));
  const ROLE_VI = { unused: "Không dùng trong build", other_set: "Ở bộ đồ khác (item set)", socketed: "Gắn trên cây passive", equipped: "Đang mặc", weapon_swap: "Bộ vũ khí II" };
  api("stash_import_preview", stashState.scopeId, null).then((p) => {
    const choices = p.items.filter((e) => e.importable);
    const boxes = new Map();
    const tab = h("input", { type: "text", placeholder: "Tab (tuỳ chọn)", class: "compact", style: "width:140px" });
    body.replaceChildren(
      h("div", { class: "faint small", style: "margin-bottom:8px", text: `Bản Save ${ago(p.saved_at)}. Đồ đang mặc được đọc trực tiếp từ bản Save nên không cần nhập. Chỉ chọn món bạn thật sự còn giữ: PoB có thể chứa đồ thử nghiệm.` }),
      choices.length ? h("table", { class: "list" },
        h("tr", {}, h("th", {}), h("th", { text: "Món đồ" }), h("th", { text: "Trong PoB" }), h("th", { text: "Ghi chú" })),
        choices.map((e) => {
          const cb = h("input", { type: "checkbox" });
          boxes.set(e.xml_id, cb);
          return h("tr", {}, h("td", {}, cb), h("td", {}, h("span", { class: rarityClass(e.item), text: e.item.name || e.item.base })),
            h("td", { class: "small", text: ROLE_VI[e.role] || e.role }),
            h("td", { class: "small faint", text: e.would && e.would.action === "review" ? REVIEW_VI[e.would.reason] || e.would.reason : "" }));
        })) : h("div", { class: "muted", text: "Bản Save không có món nào ngoài đồ đang mặc (hoặc tất cả đã có trong kho)." }),
      h("div", { class: "row", style: "margin-top:8px" },
        choices.length ? h("button", { class: "btn primary small", onclick: async () => {
          const ids = [...boxes].filter(([, cb]) => cb.checked).map(([id]) => id);
          if (!ids.length) { toast("Chưa chọn món nào", true); return; }
          try {
            const r = await api("stash_import_confirm", stashState.scopeId, p.snapshot_id, ids, tab.value || null);
            toast(`Đã nhập ${r.added} món${r.review ? `, ${r.review} món cần xem lại` : ""}`);
            stashState.panel = null; render();
          } catch (e) { toast(e.message, true); }
        } }, "Nhập các món đã chọn") : null, choices.length ? tab : null));
  }).catch((e) => body.replaceChildren(h("div", { class: "error small", text: e.message })));
  return addPanel("Nhập từ Path of Building", "xem trước, chưa lưu gì", body);
}

// Recent changes, folded away: each can be undone on its own (the list is the stash's history).
function stashEvents(events) {
  stashState.eventsEl = h("details", { class: "stash-events", ontoggle: (e) => { stashState.eventsOpen = e.target.open; } });
  if (stashState.eventsOpen) stashState.eventsEl.open = true;
  drawEvents(events);
  return stashState.eventsEl;
}

function drawEvents(events) {
  const el = stashState.eventsEl;
  if (!el) return;
  el.hidden = !events.length;
  setChildren(el, h("summary", {}, "Thay đổi gần đây ", h("span", { class: "faint small", text: `(${events.length})` })),
    h("table", { class: "list compact" }, events.map((e) => h("tr", {},
      h("td", { class: "small", text: EVENT_VI[e.kind] || e.kind }),
      h("td", { class: "small", text: e.name || e.base || `#${e.item_id}` }),
      h("td", { class: "small faint", text: ago(e.created_at) }),
      h("td", { class: "act" }, e.undone_at ? h("span", { class: "faint small", text: "đã hoàn tác" }) : h("button", {
        class: "link small", onclick: async () => {
          try { await api("stash_undo", stashState.scopeId, e.id); toast("Đã hoàn tác"); stashState.lastBatch = null; stashState.sel = null; render(); }
          catch (err) { toast(err.message, true); }
        }, text: "Hoàn tác",
      }))))));
}

/* ================================================================ optimiser (Tối ưu đồ) */

const OBJECTIVE_VI = { dps: "Tối đa DPS", balanced: "Cân bằng", survival: "Sống sót" };
const PHASE_VI = { starting: "Đang khởi động PoB…", baseline: "Tính bộ đồ hiện tại", singles: "Thử từng món", exhaustive: "Thử mọi tổ hợp", pairs: "Thử cặp đồ bổ trợ", beam: "Mở rộng các bộ tốt nhất", done: "Xong", cancelled: "Đã huỷ", failed: "Lỗi" };
const optState = { run: null, stopRun: null, buildRun: null, stopBuildRun: null, buildSel: new Set(), guideSel: new Set() };

function optPrefs() {
  state.prefs.opt = Object.assign({ objective: "balanced", min_life: "", res: { fire: "", cold: "", lightning: "", chaos: "" }, locked: [], excluded: [], budget: 1500, max_changes: "" }, state.prefs.opt || {});
  return state.prefs.opt;
}

function calcRequest() {
  const c = state.prefs.calc || {};
  const out = { config: {} };
  if (c.socket_group) out.socket_group = Number(c.socket_group);
  if (c.penalty !== undefined && c.penalty !== null && c.penalty !== "") out.config.resistancePenalty = Number(c.penalty);
  return out;
}

function savePrefs() { api("set_prefs", state.prefs).catch(() => {}); }

function renderOptimize() {
  const root = h("div", { class: "view-inner" });
  const setupEl = h("div", {}, h("div", { class: "card muted" }, h("span", { class: "spinner" }), " Đang mở Path of Building để đọc skill và cấu hình…"));
  const runEl = h("div", {});
  optState.runEl = runEl;
  root.append(setupEl, optForm(), runEl, buildCompareSection());
  api("calc_setup", calcRequest()).then((s) => setupEl.replaceChildren(setupCard(s)))
    .catch((e) => {
      const bad = /socket group|active skill/.test(e.message);
      setupEl.replaceChildren(h("div", { class: "card error" }, `Không tính được: ${e.message}`,
        bad ? h("button", { class: "btn small", style: "margin-left:10px", onclick: () => { state.prefs.calc = {}; savePrefs(); render(); } }, "Dùng skill của bản Save") : null));
    });
  if (optState.run) drawRun(optState.run);
  else api("runs_recent").then((runs) => { const r = (runs || []).find((x) => x.kind !== "compare_builds" && x.state === "running"); if (r) watchRun(r.run_id); }).catch(() => {});
  return root;
}

function setupCard(s) {
  if (!s.available) {
    return h("div", { class: "card warnbox" },
      h("div", { text: "Chưa dùng được bộ tính của Path of Building: " + (s.reason || "") }),
      h("div", { class: "faint small", style: "margin-top:6px", text: "Vào Cài đặt → Chương trình PoB → chọn file Path of Building-PoE2.exe. Khi chưa có, chỉ so sánh được dòng mod (không có DPS/EHP)." }));
  }
  const st = s.setup;
  const calc = state.prefs.calc || {};
  const groupSel = h("select", {
    onchange: (e) => { state.prefs.calc = { ...calc, socket_group: Number(e.target.value) || null }; savePrefs(); render(); },
  }, st.socket_groups.filter((g) => g.skills.length).map((g) => {
    const o = h("option", { value: g.index, text: `${g.skills.join(" / ")}${g.source ? " (" + g.source + ")" : ""}${g.enabled === false ? " [tắt]" : ""}` });
    if (g.index === st.socket_group) o.selected = true;
    return o;
  }));
  const pen = h("select", {
    onchange: (e) => { state.prefs.calc = { ...calc, penalty: e.target.value === "" ? null : Number(e.target.value) }; savePrefs(); render(); },
  }, [["", `Theo bản Save (${st.resistance_penalty})`], ...PENALTIES].map(([v, label]) => {
    const o = h("option", { value: v, text: label });
    if (String(calc.penalty ?? "") === String(v)) o.selected = true;
    return o;
  }));
  const m = s.metrics || {};
  return section("Thiết lập tính toán", `bản Save PoB ${ago(s.snapshot.saved_at)} · lv ${s.snapshot.level}`, h("div", { class: "card" },
    h("div", { class: "row" }, h("span", { class: "muted", text: "Skill chính:" }), groupSel, h("span", { class: "muted", text: "Kháng bị phạt:" }), pen),
    h("div", { class: "row small", style: "margin-top:10px" },
      ["dps", "life", "energy_shield", "ehp", "fire_res", "cold_res", "lightning_res", "chaos_res"].map((k) => h("span", { class: "chip" }, (KEY_LABEL[k] || k) + " ", h("b", { text: fmt(m[k], k === "dps" ? 1 : 0) })))),
    h("div", { class: "faint small", style: "margin-top:6px", text: "Số liệu do Path of Building tính lại từ bản Save (không phải ước lượng). Đổi skill/cấu hình ở đây không sửa file PoB của bạn." }),
    s.verified ? h("div", { class: "faint small", text: `Engine phiên bản này đã được đối chiếu với PoB ${ago(s.verified.at)}: ${s.verified.stats_matched ?? "?"} chỉ số khớp.` }) : null));
}

const KEY_LABEL = { dps: "DPS", life: "Life", energy_shield: "ES", ehp: "EHP", fire_res: "Fire", cold_res: "Cold", lightning_res: "Light.", chaos_res: "Chaos" };

function optForm() {
  const p = optPrefs();
  const num = (val, onchange, attrs = {}) => h("input", { type: "number", value: val, onchange: (e) => { onchange(e.target.value); savePrefs(); }, ...attrs });
  const seg = h("div", { class: "seg" }, Object.entries(OBJECTIVE_VI).map(([k, label]) => h("button", {
    class: p.objective === k ? "active" : "", onclick: () => { p.objective = k; savePrefs(); render(); }, text: label,
  })));
  const locks = h("div", { class: "row" }, GEAR.map((s) => h("button", {
    class: `chip toggle${p.locked.includes(s) ? " on" : ""}`, title: "Khoá: giữ nguyên món đang mặc ở ô này",
    onclick: (e) => {
      p.locked = p.locked.includes(s) ? p.locked.filter((x) => x !== s) : [...p.locked, s];
      e.currentTarget.classList.toggle("on"); savePrefs();
    },
  }, slotName(s))));
  const start = (kind) => async () => {
    const req = {
      objective: p.objective, calc: calcRequest(), locked_slots: p.locked, excluded_items: p.excluded,
      constraints: { min_life: p.min_life === "" ? null : Number(p.min_life), min_resists: Object.fromEntries(Object.entries(p.res).filter(([, v]) => v !== "").map(([k, v]) => [k, Number(v)])) },
      budget: Number(p.budget) || 1500, top: kind === "upgrades" ? 15 : 5,
    };
    if (p.max_changes) req.max_changes = Number(p.max_changes);
    try {
      const r = await api("run_start", kind, req);
      if (r.reused) toast("Dùng lại kết quả đã tính (kho và bản Save chưa đổi)");
      watchRun(r.run_id, r);
    } catch (e) { toast(e.message, true); }
  };
  return section("Tối ưu trang bị", "dùng đồ trong kho đồ + đồ đang mặc", h("div", { class: "card opt-form" },
    h("div", { class: "row" }, h("span", { class: "muted", text: "Mục tiêu:" }), seg),
    h("div", { class: "row" },
      h("label", { class: "row muted small" }, "Life tối thiểu", num(p.min_life, (v) => (p.min_life = v), { style: "width:80px" })),
      ["fire", "cold", "lightning", "chaos"].map((k) => h("label", { class: "row muted small" }, `${{ fire: "Fire", cold: "Cold", lightning: "Lightning", chaos: "Chaos" }[k]} ≥`,
        num(p.res[k], (v) => (p.res[k] = v), { style: "width:60px", placeholder: "%" })))),
    h("div", {}, h("div", { class: "muted small", style: "margin-bottom:4px", text: "Khoá ô (không đổi):" }), locks),
    h("div", { class: "row" },
      h("label", { class: "row muted small", title: "Số lần PoB tính tối đa. Ít tổ hợp thì thử hết; nhiều thì tìm có giới hạn." }, "Ngân sách tính", num(p.budget, (v) => (p.budget = v), { style: "width:90px", min: 10, max: 20000 })),
      h("label", { class: "row muted small" }, "Đổi tối đa", num(p.max_changes, (v) => (p.max_changes = v), { style: "width:60px", min: 1, max: 10, placeholder: "∞" }), "món"),
      p.excluded.length ? h("span", { class: "chip" }, `Loại ${p.excluded.length} món`, h("button", { class: "link small", onclick: () => { p.excluded = []; savePrefs(); render(); }, text: "bỏ loại" })) : null),
    h("div", { class: "row" },
      h("button", { class: "btn", onclick: start("upgrades") }, "Tìm nâng cấp từng món"),
      h("button", { class: "btn primary", onclick: start("optimize") }, "Tối ưu cả bộ"))));
}

// Poll a run until it ends, one request at a time: each bridge call runs on its own thread, so with a
// fixed interval a late "running" reply could arrive after the final result and replace it.
// onUpdate(run) or onUpdate(null, error); returns a function that stops polling.
function pollRun(runId, delay, onUpdate) {
  let stopped = false, timer = 0;
  const step = async () => {
    try {
      const r = await api("run_get", runId, false);
      if (stopped) return;
      if (r.state === "running") { onUpdate(r); timer = setTimeout(step, delay); return; }
      const done = await api("run_get", runId, true);
      if (!stopped) onUpdate(done);
    } catch (e) {
      if (!stopped) onUpdate(null, e);
    }
  };
  timer = setTimeout(step, delay);
  return () => { stopped = true; clearTimeout(timer); };
}

function watchRun(runId, first) {
  if (optState.stopRun) optState.stopRun();
  optState.run = first || { run_id: runId, state: "running", progress: { phase: "starting" } };
  drawRun(optState.run);
  if (first && first.state !== "running") return;
  optState.stopRun = pollRun(runId, 700, (r, err) => {
    if (err) { toast(err.message, true); return; }
    optState.run = r;
    drawRun(r);
  });
}

function drawRun(r) {
  const el = r.kind === "compare_builds" ? optState.buildRunEl : optState.runEl;
  if (!el || state.view !== "optimize") return;
  if (r.state === "running") {
    const p = r.progress || {};
    const pct = p.budget ? Math.min(100, (100 * (p.evaluated || 0)) / p.budget) : p.total ? (100 * p.done) / p.total : 5;
    el.replaceChildren(h("div", { class: "card" },
      h("div", { class: "row" }, h("span", { class: "spinner" }), h("span", { text: PHASE_VI[p.phase] || p.phase || "Đang tính…" }),
        p.build ? h("span", { class: "muted small", text: `build ${p.build}/${p.builds}` }) : null,
        h("span", { class: "muted small", text: p.evaluated !== undefined ? `${p.evaluated} lần tính${p.budget ? " / " + p.budget : ""}` : p.total ? `${p.done}/${p.total}` : "" }),
        h("span", { class: "spacer", style: "flex:1" }),
        h("button", { class: "btn small", onclick: async () => { try { await api("run_cancel", r.run_id); toast("Đang huỷ…"); } catch (e) { toast(e.message, true); } } }, "Huỷ")),
      h("div", { class: "progress", style: "margin-top:10px;max-width:none" }, h("div", { style: `width:${pct}%` }))));
    return;
  }
  if (r.state !== "done") {
    el.replaceChildren(h("div", { class: `card ${r.state === "failed" ? "error" : "muted"}`, text: r.state === "cancelled" ? "Đã huỷ." : r.state === "interrupted" ? "Bị ngắt (ứng dụng đã đóng khi đang tính)." : `Lỗi: ${r.error || "?"}` }));
    return;
  }
  const res = r.result || {};
  setChildren(el, (r.kind === "upgrades" ? upgradesView(res, r) : r.kind === "optimize" ? optimizeView(res, r) : buildsView(res, r)));
}

function resultMeta(res, r) {
  const bits = [];
  if (res.setup) bits.push(`Skill: ${res.setup.skill || "?"}`);
  if (res.stash) bits.push(`kho rev ${res.stash.revision}${res.stash.confirmed_at ? ", xác nhận đủ " + ago(res.stash.confirmed_at) : ", chưa xác nhận đủ"}`);
  if (res.snapshot) bits.push(`bản Save ${ago(res.snapshot.saved_at)}`);
  return h("div", {},
    h("div", { class: "faint small", text: bits.join(" · ") }),
    (r.stale || []).length ? h("div", { class: "warntext small", text: `Có thể đã cũ: ${r.stale.map((s) => STALE_VI[s] || s).join("; ")}. Bấm tính lại.` }) : null);
}
const STALE_VI = { "the stash changed since this run": "kho đồ đã thay đổi", "a newer PoB save is used now": "có bản Save PoB mới hơn", "Path of Building or the calculation adapter changed": "PoB đã cập nhật" };

function notReady(res) {
  if (res.status === "engine_unavailable") return h("div", { class: "card warnbox", text: `Chưa tính được bằng PoB: ${res.reason}` });
  if (res.status === "objective_unavailable") return h("div", { class: "card warnbox", text: "Skill chính không có DPS/EHP trong PoB: chọn skill khác ở trên hoặc mục tiêu khác." });
  return null;
}

function leftOutView(list) {
  if (!list || !list.length) return null;
  const later = list.filter((x) => x.later);
  const other = list.filter((x) => !x.later);
  return h("details", { class: "small" }, h("summary", { class: "muted", text: `${list.length} món không đưa vào tính${later.length ? ` (${later.length} món để dành cho level sau)` : ""}` }),
    later.map((x) => h("div", { class: "faint", text: `${x.name}: ${x.reason.replace("requires level", "cần level")} — để dành` })),
    other.map((x) => h("div", { class: "faint", text: `${x.name}: ${LEFT_OUT_VI(x.reason)}` })));
}
function LEFT_OUT_VI(reason) {
  if (reason === "excluded") return "đã loại";
  if (reason.startsWith("waiting for review")) return "đang chờ xem lại trong Kho đồ";
  if (reason.startsWith("looks like the item worn")) return "giống món đang mặc";
  return reason;
}

function diffChips(diff, keys) {
  return keys.filter((k) => diff[k]).map((k) => {
    const m = diff[k];
    const good = (m.change > 0) === m.higher_is_better;
    const digits = k === "dps" ? 1 : 0;
    return h("span", { class: `chip delta ${good ? "up" : "down"}`, title: `${fmt(m.before, digits)} → ${fmt(m.after, digits)}` },
      `${KEY_LABEL[k] || m.label} ${m.change > 0 ? "+" : ""}${fmt(m.change, digits)}${m.percent !== null && m.percent !== undefined ? ` (${m.percent > 0 ? "+" : ""}${fmt(m.percent, 1)}%)` : ""}`);
  });
}

function upgradesView(res, r) {
  const nr = notReady(res);
  if (nr) return [nr];
  const ups = res.upgrades || [];
  const shortfall = (res.baseline && res.baseline.shortfalls || []).map((x) => `${x.what} ${fmt(x.have)} < ${x.need}`);
  const empty = res.not_better ? `Không món nào tốt hơn đồ đang mặc (${res.not_better} món đã thử).`
    : (res.below_thresholds || []).length ? "Không món nào đạt các ngưỡng đã đặt." : "Không có món nào để thử.";
  return [section("Nâng cấp từng món", `${res.tried} lần thử · mục tiêu: ${OBJECTIVE_VI[res.objective]}`,
    resultMeta(res, r),
    shortfall.length ? h("div", { class: "warntext small", text: `Bộ đồ hiện tại chưa đạt ngưỡng: ${shortfall.join(", ")}` }) : null,
    ups.length ? h("table", { class: "list" },
      h("tr", {}, h("th", { text: "Món" }), h("th", { text: "Ô" }), h("th", { text: "Thay" }), h("th", { text: "Thay đổi (PoB tính)" })),
      ups.map((u) => h("tr", {},
        h("td", {}, h("button", { class: `link ${rarityClass(u)}`, onclick: () => openInStash(u.item_id), text: u.name }), u.tab ? h("div", { class: "faint small", text: u.tab }) : null,
          u.meets_thresholds_current_misses ? h("span", { class: "pill ok", title: u.note ? "Mục tiêu thấp hơn đồ đang mặc, nhưng đồ đang mặc không đạt ngưỡng" : "", text: "đạt ngưỡng" }) : null),
        h("td", { class: "small", text: slotName(u.slot) }),
        h("td", { class: "small muted", text: u.replaces ? u.replaces.name || u.replaces.base : "ô trống" }),
        h("td", {}, diffChips(u.metrics || {}, ["dps", "life", "energy_shield", "ehp", "fire_res", "cold_res", "lightning_res", "chaos_res"]))))) :
      h("div", { class: "muted", text: empty }),
    (res.invalid || []).length ? h("details", { class: "small" }, h("summary", { class: "muted", text: `${res.invalid.length} món không mặc được` }),
      res.invalid.map((x) => h("div", { class: "faint", text: `${x.name} (${slotName(x.slot)}): ${invalidWhy(x)}` }))) : null,
    leftOutView(res.left_out))];
}

function invalidWhy(x) {
  const parts = [];
  (Array.isArray(x.problems) ? x.problems : []).forEach((p) => parts.push(PROBLEM_VI[p.reason] || p.reason));
  if (typeof x.problems === "string") parts.push(x.problems);
  (x.attribute_failures || []).forEach((f) => parts.push(`cần ${f.need} ${f.attribute.toUpperCase()} (có ${fmt(f.have)})`));
  return parts.join(", ") || x.status;
}

function optimizeView(res, r) {
  const nr = notReady(res);
  if (nr) return [nr];
  const s = res.searched || {};
  const claim = res.claim === "optimal_in_space"
    ? h("span", { class: "pill ok", title: "Đã tính mọi tổ hợp của các món dùng được", text: "Tốt nhất với đồ trong kho" })
    : h("span", { class: "pill warn", title: `Dừng vì: ${s.stop_reason}`, text: "Tốt nhất trong các bộ đã thử" });
  const p = optPrefs();
  const props = (res.proposals || []).map((pr) => h("div", { class: "card proposal" },
    h("div", { class: "row" }, h("b", { text: `#${pr.rank}` }), h("span", { class: "muted small", title: "Mức thay đổi của mục tiêu so với bộ đồ hiện tại", text: `${OBJECTIVE_VI[res.objective]} ${pr.score >= 1 ? "+" : ""}${fmt((pr.score - 1) * 100, 2)}%` }),
      pr.meets_thresholds_current_misses ? h("span", { class: "pill ok", title: pr.note ? "Mục tiêu thấp hơn đồ đang mặc, nhưng đồ đang mặc không đạt ngưỡng" : "", text: "đạt ngưỡng" }) : null,
      pr.equip_order.status !== "ok" ? h("span", { class: "pill warn", title: pr.equip_order.note, text: "cần kiểm tra thuộc tính" }) : null),
    h("table", { class: "list compact" }, pr.changes.map((c) => h("tr", {},
      h("td", { class: "small muted", text: slotName(c.slot) }),
      h("td", {}, h("button", { class: `link ${rarityClass(c)}`, onclick: () => openInStash(c.item_id), text: c.name }), c.tab ? h("span", { class: "faint small", text: `  ${c.tab}` }) : null,
        (c.unsupported_mods || []).length ? h("span", { class: "warntext small", title: c.unsupported_mods.join("\n"), text: "  (có mod PoB không tính)" }) : null),
      h("td", { class: "small faint", text: c.replaces ? `thay ${c.replaces}` : "ô trống" }),
      h("td", {}, h("button", { class: "link small", title: "Loại món này khỏi lần tối ưu sau", onclick: () => { if (!p.excluded.includes(c.item_id)) p.excluded.push(c.item_id); savePrefs(); toast("Đã loại. Bấm Tối ưu lại."); render(); }, text: "loại" }))))),
    h("div", { style: "margin-top:6px" }, diffChips(pr.diff || {}, ["dps", "life", "energy_shield", "ehp", "fire_res", "cold_res", "lightning_res", "chaos_res", "str", "dex", "int", "spirit"])),
    pr.equip_order.status === "ok" && pr.equip_order.order.length > 1 ? h("div", { class: "faint small", text: `Thứ tự mặc: ${pr.equip_order.order.map((o) => o.name).join(" → ")}` }) : null,
    pr.equip_order.status !== "ok" ? h("div", { class: "warntext small", text: `${pr.equip_order.stuck.join(", ")}: chỉ đủ thuộc tính nhờ chính món đó/món khác trong bộ — thử mặc trong game trước.` }) : null));
  const shortfall = (res.baseline && res.baseline.shortfalls || []).map((x) => `${x.what} ${fmt(x.have)} < ${x.need}`);
  return [section("Kết quả tối ưu", `mục tiêu: ${OBJECTIVE_VI[res.objective]}`,
    h("div", { class: "row", style: "margin-bottom:6px" }, claim,
      h("span", { class: "faint small", text: `${s.evaluated} lần tính · ${s.mode === "exhaustive" ? "thử mọi tổ hợp" : "tìm có giới hạn"} · ${s.candidates} món trong kho được xét` })),
    resultMeta(res, r),
    shortfall.length ? h("div", { class: "warntext small", text: `Bộ đồ hiện tại chưa đạt ngưỡng: ${shortfall.join(", ")}` }) : null,
    props.length ? props : h("div", { class: "card muted" }, res.message === "nothing tried beats the current gear while meeting the thresholds"
      ? "Không bộ nào tốt hơn đồ đang mặc mà vẫn đạt các ngưỡng đã đặt." : "Bộ đồ hiện tại chưa đạt ngưỡng, và không bộ nào đã thử đạt được.",
      (res.closest_below_thresholds || []).length ? h("div", { class: "small", style: "margin-top:6px" }, "Gần nhất: ",
        res.closest_below_thresholds[0].changes.map((c) => `${slotName(c.slot)}: ${c.name}`).join(", "), " — thiếu ",
        res.closest_below_thresholds[0].shortfalls.map((x) => `${x.what} ${fmt(x.have)}/${x.need}`).join(", ")) : null),
    leftOutView(res.left_out))];
}

async function openInStash(itemId) {
  state.view = "stash";
  Object.assign(stashState.filters, { section: "", group: "" });
  stashState.pendingSel = itemId; // selected once loadStash has drawn the list
  render();
}

/* ---------------- build comparison */

function buildCompareSection() {
  const body = h("div", {}, h("div", { class: "muted small", text: "Đang tải danh sách bản Save…" }));
  optState.buildRunEl = h("div", {});
  const ov = state.overview || {};
  Promise.all([api("snapshots")]).then(([snaps]) => {
    if (snaps.length < 2 && !(ov.builds || []).length) {
      body.replaceChildren(h("div", { class: "muted small", text: "Cần ít nhất 2 bản Save PoB (vd. import thêm PoB code của build khác trong Cài đặt)." }));
      return;
    }
    const rows = snaps.map((s) => {
      const cb = h("input", { type: "checkbox", onchange: (e) => (e.target.checked ? optState.buildSel.add(s.id) : optState.buildSel.delete(s.id)) });
      cb.checked = optState.buildSel.has(s.id);
      return h("tr", {}, h("td", {}, cb), h("td", { text: s.character || "(PoB code)" }), h("td", { text: `lv ${s.level}` }), h("td", { class: "small faint", text: ago(s.saved_at) }));
    });
    const guides = (ov.builds || []).map((b) => {
      const cb = h("input", { type: "checkbox", onchange: (e) => (e.target.checked ? optState.guideSel.add(b.id) : optState.guideSel.delete(b.id)) });
      return h("label", { class: "row small" }, cb, b.title);
    });
    setChildren(body,
      h("div", { class: "faint small", style: "margin-bottom:6px", text: "Mỗi build dùng cùng đồ đang mặc + kho đồ, cùng mục tiêu, ngưỡng và cấu hình kháng. Bản Save mới nhất của nhân vật là đồ bạn đang có." }),
      h("table", { class: "list" }, rows),
      guides.length ? h("details", { class: "small", style: "margin-top:6px" }, h("summary", { class: "muted", text: "Thêm guide (chỉ so skill/passive, không tính vì guide không có bản PoB)" }), guides) : null,
      h("div", { class: "row", style: "margin-top:8px" }, h("button", {
        class: "btn", onclick: async () => {
          const ids = [...optState.buildSel];
          if (ids.length < 1 || (ids.length < 2 && !optState.guideSel.size)) { toast("Chọn ít nhất 2 bản Save (hoặc 1 bản + guide)", true); return; }
          const p = optPrefs();
          const req = { snapshot_ids: ids, objective: p.objective, calc: { config: calcRequest().config }, guide_builds: [...optState.guideSel],
            constraints: { min_life: p.min_life === "" ? null : Number(p.min_life), min_resists: Object.fromEntries(Object.entries(p.res).filter(([, v]) => v !== "").map(([k, v]) => [k, Number(v)])) },
            budget: Math.min(Number(p.budget) || 1500, 3000) };
          try { const r = await api("run_start", "compare_builds", req); watchBuildRun(r); } catch (e) { toast(e.message, true); }
        },
      }, "So sánh build")));
  }).catch((e) => body.replaceChildren(h("div", { class: "error small", text: e.message })));
  if (optState.buildRun) setTimeout(() => drawRun(optState.buildRun), 0);
  return section("So sánh build bằng đồ bạn có", null, h("div", { class: "card" }, body), optState.buildRunEl);
}

function watchBuildRun(first) {
  if (optState.stopBuildRun) optState.stopBuildRun();
  optState.buildRun = { ...first, kind: "compare_builds" };
  drawRun(optState.buildRun);
  if (first.state !== "running") return;
  optState.stopBuildRun = pollRun(first.run_id, 900, (r, err) => {
    if (err) { toast(err.message, true); return; }
    optState.buildRun = r;
    drawRun(r);
  });
}

function buildsView(res, r) {
  const rows = res.builds || [];
  return [h("div", { class: "card" },
    res.comparable ? null : h("div", { class: "warntext small", style: "margin-bottom:6px", text: `Không xếp hạng được: ${(res.not_comparable_because || []).join("; ")}` }),
    h("table", { class: "list" },
      h("tr", {}, h("th", { text: "Build" }), h("th", { text: "Skill" }), h("th", { text: "DPS" }), h("th", { text: "Life" }), h("th", { text: "EHP" }), h("th", { text: "Thiếu" })),
      rows.map((b) => {
        const o = b.optimisation || {};
        const m = b.best_metrics || {};
        return h("tr", {},
          h("td", {}, h("div", { text: `${b.character || "PoB code"} · lv ${b.level}` }), h("div", { class: "faint small", text: b.gear_used === "its own PoB save" ? "đồ của chính bản Save" : "đồ bạn đang mặc + kho" })),
          h("td", { class: "small", text: (o.setup || {}).skill || (o.status !== "done" ? `không tính được: ${o.reason || o.status}` : "?") }),
          h("td", { text: fmt(m.dps, 1) }), h("td", { text: fmt(m.life) }), h("td", { text: fmt(m.ehp) }),
          h("td", { class: "small" },
            b.missing_gems.length ? h("div", { title: b.missing_gems.join(", "), text: `${b.missing_gems.length} gem` }) : null,
            b.passives.to_allocate ? h("div", { title: b.passives.notables_to_allocate.join(", "), text: `${b.passives.to_allocate} passive cần cộng, ${b.passives.to_refund} cần trả` }) : null,
            b.build_items_not_owned.length ? h("div", { title: b.build_items_not_owned.map((i) => `${slotName(i.slot)}: ${i.name}`).join("\n"), text: `${b.build_items_not_owned.length} món chưa có` }) : null));
      })),
    (res.guides || []).length ? h("div", { class: "small", style: "margin-top:8px" }, res.guides.map((g) => h("div", { class: "faint", text: g.error ? `${g.build}: ${g.error}` : `${g.build}: guide không có bản PoB nên không tính DPS; xem tab So sánh guide.` }))) : null,
    h("div", { class: "faint small", style: "margin-top:6px", text: "Mỗi build tính với skill chính của chính nó. Đồ ghi trong guide là gợi ý, không được coi là đồ bạn có." }))];
}

/* ================================================================ routing */

const VIEWS = { compare: renderCompare, character: renderCharacter, stash: renderStash, optimize: renderOptimize, tree: renderTree, guide: renderGuide, settings: renderSettings };

function render() {
  const view = $("#view");
  const scroll = view.scrollTop;
  const sameView = view.dataset.view === state.view;
  view.replaceChildren(VIEWS[state.view]());
  view.dataset.view = state.view;
  view.scrollTop = sameView ? scroll : 0;
  document.querySelectorAll(".nav nav button").forEach((b) => b.classList.toggle("active", b.dataset.view === state.view));
}

document.querySelectorAll(".nav nav button").forEach((b) => b.addEventListener("click", () => {
  state.view = b.dataset.view;
  if (state.view === "guide") state.guideStage = null;
  render();
}));

// Pick up new PoB saves when the window comes back to the front (e.g. alt-tab from the game).
let lastFocusSync = 0;
window.addEventListener("focus", () => {
  if (Date.now() - lastFocusSync < 5000) return;
  lastFocusSync = Date.now();
  loadOverview(true, true);
});

async function boot() {
  try { state.prefs = Object.assign(state.prefs, await api("get_prefs")); } catch (e) { /* defaults */ }
  lastFocusSync = Date.now();
  await loadOverview(true);
}

if (window.pywebview && window.pywebview.api) boot();
else window.addEventListener("pywebviewready", boot, { once: true });
