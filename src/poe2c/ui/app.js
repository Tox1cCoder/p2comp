"use strict";

// Uncaught errors are kept for `--self-test` (and are visible with `poe2c app --debug`).
window.__errors = [];
window.addEventListener("error", (e) => window.__errors.push(String(e.message)));
window.addEventListener("unhandledrejection", (e) => window.__errors.push(String(e.reason)));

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

async function api(name, ...args) {
  const res = await window.pywebview.api[name](...args);
  if (res && typeof res === "object" && !Array.isArray(res) && res.error) throw new Error(res.error);
  return res;
}

let toastTimer;
function toast(msg, isError) {
  const t = $("#toast");
  t.textContent = msg;
  t.className = "toast" + (isError ? " error" : "");
  t.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (t.hidden = true), isError ? 7000 : 3500);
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
};

const PENALTIES = [
  [0, "Act 1 (0%)"], [-10, "Act 2 (-10%)"], [-20, "Act 3 (-20%)"], [-30, "Act 4 (-30%)"],
  [-40, "Act 5 (-40%)"], [-50, "Act 6 (-50%)"], [-60, "Endgame (-60%)"],
];

/* ================================================================ data loading */

async function loadOverview(sync = true) {
  if (state.busy) return;
  state.busy = true;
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
  render();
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
      `Lưu trong PoB ${ago(ch.saved_at)}`, h("br"), h("span", { class: "faint", text: "Import + Save trong PoB để cập nhật" })));
  }
  // PoB does the game login, import and save; this app only opens it and reads the saves.
  bar.append(h("button", {
    class: "btn", title: "Mở Path of Building (hoặc đưa lên trước nếu đang mở). Trong PoB: Import → Save, rồi quay lại đây.",
    onclick: async () => {
      try {
        const r = await api("open_pob");
        toast(r.status === "focused" ? "PoB đang mở: Import → Save rồi quay lại đây" : "Đang mở PoB: Import → Save rồi quay lại đây");
      } catch (e) { toast(e.message, true); }
    },
  }, "Mở PoB"));
  bar.append(h("button", { class: "btn", disabled: loading, title: "Đọc bản Save mới nhất của PoB", onclick: () => loadOverview(true) },
    loading ? [h("span", { class: "spinner" }), " Đang đọc…"] : "Làm mới"));

  const foot = $("#nav-foot");
  foot.replaceChildren();
  if (ov && ov.settings) {
    foot.append(h("div", { text: ov.settings.pob_builds_dir_exists ? "PoB: đã kết nối" : "PoB: chưa thấy thư mục" }));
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

function skillCard(s) {
  const lines = [];
  const line = (k, v) => lines.push(h("div", {}, h("span", { class: "k", text: k }), h("span", { class: "v", text: v })));
  if (s.supports_missing) line("Thiếu support:", s.supports_missing.join(", "));
  if (s.supports_other_tier) line("Khác bậc:", s.supports_other_tier.map((t) => `có ${t.have}, guide dùng ${t.guide}`).join("; "));
  if (s.supports_not_in_guide) line("Ngoài guide:", s.supports_not_in_guide.join(", "));
  if (s.status === "missing") line("Guide link với:", s.guide_supports.length ? s.guide_supports.join(", ") : "không có support");
  return h("div", { class: "card skill" },
    h("div", {}, h("span", { class: "skill-name", text: s.skill }), s.gem_level ? h("span", { class: "faint small", text: `  gem lv ${s.gem_level}` }) : null),
    statusPill(s.status),
    lines.length ? h("div", { class: "skill-lines" }, lines) : null);
}

function notableCard(n, tag) {
  return h("div", { class: "card notable" },
    h("div", { class: "name" }, n.name, n.weapon_set ? h("span", { class: "tag", text: `bộ vũ khí ${n.weapon_set}` }) : null, tag ? h("span", { class: "tag", text: tag }) : null),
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
      h("span", { text: `${p.your_points} / ${p.guide_stage_points} điểm` }),
      h("span", { class: "faint small", text: "(tính tới cuối giai đoạn, chưa gồm ascendancy)" })),
  ];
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

// mode: "char" (what you wear), "compare" (what you wear + the guide), "guide" (the guide only).
// guideGear: [{slot_key, slot, text, from_level}].
function equipmentPanel(items, guideGear, mode) {
  const bySlot = Object.fromEntries((items || []).map((it) => [it.slot, it]));
  const guide = {};
  (guideGear || []).forEach((g) => (guide[g.slot_key] = guide[g.slot_key] || []).push(g));
  const hasSwap = ["Weapon 1 Swap", "Weapon 2 Swap"].some((k) => bySlot[k] || guide[k]);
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
    const parts = [h("div", { class: "equip-slot-name", text: label })];
    if (mode !== "guide") parts.push(it ? itemTooltip(it, mode === "compare" ? "Đang mặc" : null) : h("div", { class: "muted", text: "Ô trống." }));
    if (mode !== "char") parts.push(...(g.length ? guideTooltip(g) : [h("div", { class: "muted small", text: mode === "compare" ? "Guide không gợi ý ô này ở level này." : "Guide không gợi ý ô này." })]));
    detail.replaceChildren(...parts);
  };

  const draw = () => {
    const doll = h("div", { class: "doll" },
      DOLL.map(([k, c, r]) => cell(k, c, r)),
      h("div", { class: "charms" }, CHARMS.map((k) => cell(k))));
    const top = h("div", { class: "doll-top" },
      hasSwap ? h("div", { class: "seg" }, [1, 2].map((n) => h("button", {
        class: state.weaponSet === n ? "active" : "", onclick: () => { state.weaponSet = n; draw(); }, text: n === 1 ? "Bộ vũ khí I" : "Bộ vũ khí II",
      }))) : null,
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

function renderCompare() {
  const ov = state.overview;
  if (!ov) return empty("Đang tải…");
  if (!ov.builds || !ov.builds.length) return empty("Chưa có build guide nào.", "Vào Cài đặt → Import build (file zip tải từ Mobalytics).");
  const ch = ov.character;
  if (!ch || ch.error) return empty("Chưa có dữ liệu nhân vật.", ch && ch.error ? ch.error : "", "Mở Path of Building, Import nhân vật rồi Save.");
  const c = ov.compare;
  if (!c || c.error) return empty(c && c.error ? c.error : "Không so sánh được.");

  const levelInput = h("input", {
    type: "number", min: 1, max: 100, value: c.compared_at_level,
    onchange: (e) => { const v = parseInt(e.target.value, 10); state.levelOverride = v >= 1 && v <= 100 ? v : null; loadOverview(false); },
  });
  const buildSelect = ov.builds.length > 1 ? h("select", {
    onchange: (e) => { state.buildId = e.target.value; loadOverview(false); },
  }, ov.builds.map((b) => { const o = h("option", { value: b.id, text: b.title }); if (b.title === c.build) o.selected = true; return o; })) : null;

  const sk = c.skills;
  const counts = { ok: 0, supports_differ: 0, missing: 0, disabled: 0 };
  sk.guide_skills.forEach((s) => (counts[s.status] = (counts[s.status] || 0) + 1));

  return h("div", { class: "view-inner" },
    h("div", { class: "stage-bar" },
      h("div", { class: "stage-title" }, "Giai đoạn ", h("span", { class: "levels", text: `lv ${c.stage.levels}` })),
      h("span", { class: "muted", text: c.build }),
      h("span", { class: "spacer", style: "flex:1" }),
      buildSelect,
      h("label", { class: "row muted" }, "So ở level", levelInput),
      state.levelOverride ? h("button", { class: "link", onclick: () => { state.levelOverride = null; loadOverview(false); }, text: "dùng level nhân vật" }) : null),
    c.warning ? h("div", { class: "card error", style: "margin-bottom:16px", text: c.warning }) : null,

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
    section("Chỉ số", "do Path of Building tính khi lưu",
      h("div", { class: "stats" },
        stat("Life", ks.Life), stat("Energy Shield", ks.EnergyShield), stat("Mana", ks.Mana), stat("Spirit", ks.Spirit),
        stat("Evasion", ks.Evasion), stat("Armour", ks.Armour), stat("DPS (skill chính)", ks.CombinedDPS ?? ks.TotalDPS, 1),
        stat("EHP", ks.TotalEHP))),
    section("Skill", null,
      h("div", { class: "grid cols-2" }, ch.skills.map((g) => h("div", { class: "card" },
        g.granted_by ? h("div", { class: "faint small", style: "margin-bottom:6px", text: g.granted_by }) : null,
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
const treeState = { layout: null, stage: null, view: null, observer: null };

function prepareLayout(raw) {
  const nodes = raw.nodes.map(([id, x, y, k, g, o, a, name, stats]) => ({ id, x, y, k, g, o, a, name, stats }));
  return { nodes, byId: new Map(nodes.map((n) => [n.id, n])), edges: raw.edges, groups: raw.groups, radii: raw.radii };
}

function renderTree() {
  const ov = state.overview;
  if (!ov || !ov.builds || !ov.builds.length) return empty("Chưa có build guide nào.", "Vào Cài đặt → Import build.");
  const root = h("div", { class: "tree-page" }, h("div", { class: "muted", text: "Đang tải cây passive…" }));
  (async () => {
    try {
      if (!treeState.layout) treeState.layout = prepareLayout(await api("tree_layout"));
      const plan = await api("passive_plan", treeState.stage, state.buildId);
      root.replaceChildren(...treeBody(plan));
    } catch (e) {
      root.replaceChildren(empty(e.message));
    }
  })();
  return root;
}

function treeBody(plan) {
  const L = treeState.layout;
  const charStage = plan.character ? plan.stages.filter((s) => parseInt(s.levels, 10) <= plan.character.level).pop() : null;
  const left = plan.order.length;
  const pick = (idx) => { treeState.stage = idx; treeState.view = null; render(); };
  const map = treeCanvas(plan);
  const steps = plan.steps.map((s, i) => {
    const node = L.byId.get(s.skill);
    return h("button", {
      class: "tree-step" + (i === 0 ? " first" : ""),
      onclick: () => map.focus(node),
      onmouseenter: () => map.highlight(s.from_step, s.to_step),
      onmouseleave: () => map.highlight(null),
    },
      h("span", { class: "n", text: s.from_step === s.to_step ? `${s.to_step}` : `${s.from_step}–${s.to_step}` }),
      h("span", { class: "t" }, s.to ? h("b", { text: s.to }) : h("span", { class: "muted", text: "Node nhỏ còn lại" }),
        h("span", { class: "faint small", text: `  ${s.points} điểm` }),
        i === 0 ? h("span", { class: "pill info", text: "tiếp theo" }) : null));
  });

  return [
    h("div", { class: "tabs" }, plan.stages.map((s) => h("button", {
      class: s.idx === plan.stage.idx ? "active" : "", onclick: () => pick(s.idx),
    }, `lv ${s.levels}`, charStage && s.idx === charStage.idx ? h("span", { class: "cur", text: "●" }) : null))),
    h("div", { class: "tree-legend" },
      h("span", {}, h("i", { class: "dot alloc" }), `Đã cộng ${plan.allocated.length}`),
      h("span", {}, h("i", { class: "dot target" }), `Guide cần thêm ${left}`),
      plan.extra.length ? h("span", {}, h("i", { class: "dot extra" }), `Ngoài guide ${plan.extra.length}`) : null,
      h("span", {}, h("i", { class: "dot next" }), "Cộng được ngay"),
      h("span", { class: "faint", text: "Kéo để di chuyển · lăn chuột để zoom · số trên node = thứ tự cộng" })),
    h("div", { class: "tree-main" },
      map.el,
      h("div", { class: "tree-side" },
        h("div", { class: "section-head" }, h("h2", { text: "Thứ tự cộng" }),
          h("span", { class: "meta", text: plan.character ? `từ ${plan.allocated.length} node của ${plan.character.character}` : "chưa có nhân vật" })),
        steps.length ? steps : h("div", { class: "muted", text: "Đã cộng đủ passive của giai đoạn này." }),
        plan.unresolved_ids.length ? h("div", { class: "faint small", style: "margin-top:10px", text: `Không tra được: ${plan.unresolved_ids.join(", ")}` }) : null)),
  ];
}

function treeCanvas(plan) {
  const L = treeState.layout;
  const alloc = new Set(plan.allocated), guide = new Set(plan.guide), extra = new Set(plan.extra), next = new Set(plan.next);
  const step = new Map(plan.order.map((n, i) => [n, i + 1]));
  const isTarget = (id) => step.has(id);
  const edgeGroups = { dim: [], alloc: [], path: [] };
  for (const e of L.edges) {
    const [a, b] = e;
    if (alloc.has(a) && alloc.has(b)) edgeGroups.alloc.push(e);
    else if ((alloc.has(a) || guide.has(a)) && (alloc.has(b) || guide.has(b)) && (isTarget(a) || isTarget(b))) edgeGroups.path.push(e);
    else edgeGroups.dim.push(e);
  }
  let band = null; // [from, to] steps highlighted from the list

  const canvas = h("canvas", {});
  const tip = h("div", { class: "tree-tip", hidden: true });
  const wrap = h("div", { class: "tree-wrap" }, canvas, tip,
    h("div", { class: "tree-tools" },
      h("button", { class: "btn small", title: "Phóng to", text: "+", onclick: () => zoomBy(1.5) }),
      h("button", { class: "btn small", title: "Thu nhỏ", text: "−", onclick: () => zoomBy(1 / 1.5) }),
      h("button", { class: "btn small", text: "Vừa khung", onclick: () => { fit(); draw(); } })));
  const ctx = canvas.getContext("2d");
  let W = 0, H = 0, dpr = 1, v = treeState.view;

  const sx = (x) => (x - v.cx) * v.scale + W / 2;
  const sy = (y) => (y - v.cy) * v.scale + H / 2;
  const radius = (n) => Math.max(NODE_MIN_PX[n.k] || 1.2, (NODE_R[n.k] || 20) * v.scale);

  function fit() {
    let pts = [...plan.allocated, ...plan.guide].map((id) => L.byId.get(id)).filter(Boolean);
    if (!pts.length) pts = L.nodes;
    const xs = pts.map((n) => n.x), ys = pts.map((n) => n.y), pad = 500;
    const minx = Math.min(...xs) - pad, maxx = Math.max(...xs) + pad, miny = Math.min(...ys) - pad, maxy = Math.max(...ys) + pad;
    v = treeState.view = { cx: (minx + maxx) / 2, cy: (miny + maxy) / 2, scale: Math.min(W / (maxx - minx), H / (maxy - miny)) };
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

  function nodeFill(n) {
    if (alloc.has(n.id)) return extra.has(n.id) ? "#d9634f" : "#d4af5f";
    if (isTarget(n.id)) {
      const s = step.get(n.id);
      if (band && (s < band[0] || s > band[1])) return "#1d5560";
      return "#33c2d6";
    }
    return n.k === KIND.notable || n.k === KIND.keystone ? "#4b4d53" : "#34363b";
  }

  function draw() {
    if (!W || !H) return;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, W, H);
    const lw = Math.max(1, Math.min(4, 9 * v.scale));
    ctx.lineCap = "round";
    ctx.strokeStyle = "#25272b"; ctx.lineWidth = lw; edgePath(edgeGroups.dim);
    ctx.strokeStyle = "#2a8fa0"; ctx.lineWidth = lw * 1.6; edgePath(edgeGroups.path);
    ctx.strokeStyle = "#b8923f"; ctx.lineWidth = lw * 1.8; edgePath(edgeGroups.alloc);

    const byColour = new Map();
    for (const n of L.nodes) {
      const x = sx(n.x), y = sy(n.y);
      if (x < -20 || x > W + 20 || y < -20 || y > H + 20) continue;
      const col = nodeFill(n);
      if (!byColour.has(col)) byColour.set(col, []);
      byColour.get(col).push([x, y, radius(n), n]);
    }
    for (const [col, list] of byColour) {
      ctx.fillStyle = col;
      ctx.beginPath();
      for (const [x, y, r] of list) { ctx.moveTo(x + r, y); ctx.arc(x, y, r, 0, 2 * Math.PI); }
      ctx.fill();
    }
    // Frames: notables / keystones get a ring, nodes that can be taken now a white one.
    ctx.lineWidth = 1.2;
    for (const list of byColour.values()) for (const [x, y, r, n] of list) {
      if (next.has(n.id)) { ctx.strokeStyle = "#ffffff"; ctx.beginPath(); ctx.arc(x, y, r + 3, 0, 2 * Math.PI); ctx.stroke(); }
      else if (n.k === KIND.notable || n.k === KIND.keystone) { ctx.strokeStyle = "rgba(0,0,0,.55)"; ctx.beginPath(); ctx.arc(x, y, r, 0, 2 * Math.PI); ctx.stroke(); }
    }
    // Step numbers and names once there is room for them.
    ctx.textAlign = "center"; ctx.textBaseline = "middle";
    for (const list of byColour.values()) for (const [x, y, r, n] of list) {
      const s = step.get(n.id);
      const big = n.k === KIND.notable || n.k === KIND.keystone || n.k === KIND.jewel;
      if (s && r >= 6) { ctx.font = `600 ${Math.min(13, r * 1.1)}px Segoe UI`; ctx.fillStyle = "#06222a"; ctx.fillText(String(s), x, y + 0.5); }
      else if (s && big) { ctx.font = "600 10px Segoe UI"; ctx.fillStyle = "#7fe3f0"; ctx.fillText(String(s), x, y - r - 7); }
      if (big && (alloc.has(n.id) || s) && v.scale > 0.09) {
        ctx.font = "11px Segoe UI";
        ctx.fillStyle = alloc.has(n.id) ? "#e9d39a" : "#9fe6f0";
        ctx.fillText(n.name, x, y + r + 9);
      }
    }
  }

  function zoomAt(f, px, py) {
    if (!v) return; // not laid out yet
    const wx = (px - W / 2) / v.scale + v.cx, wy = (py - H / 2) / v.scale + v.cy;
    v.scale = Math.max(0.01, Math.min(1.2, v.scale * f));
    v.cx = wx - (px - W / 2) / v.scale; v.cy = wy - (py - H / 2) / v.scale;
    draw();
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
    tip.replaceChildren(h("div", { class: "nm", text: n.name || "?" }), h("div", { class: "kd", text: `${KIND_NAME[n.k] || ""} · ${status}` }),
      n.stats ? h("div", { class: "st" }, n.stats.split("\n").map((l) => h("div", { text: l }))) : null);
    tip.hidden = false;
    const tw = tip.offsetWidth, th = tip.offsetHeight;
    tip.style.left = `${Math.min(px + 14, W - tw - 6)}px`;
    tip.style.top = `${Math.min(py + 14, H - th - 6)}px`;
  }

  let drag = null;
  canvas.addEventListener("pointerdown", (e) => { drag = { x: e.clientX, y: e.clientY, moved: false }; canvas.setPointerCapture(e.pointerId); wrap.classList.add("dragging"); });
  canvas.addEventListener("pointerup", (e) => { drag = null; canvas.releasePointerCapture(e.pointerId); wrap.classList.remove("dragging"); });
  canvas.addEventListener("pointermove", (e) => {
    const r = canvas.getBoundingClientRect();
    if (drag) {
      v.cx -= (e.clientX - drag.x) / v.scale; v.cy -= (e.clientY - drag.y) / v.scale;
      drag.x = e.clientX; drag.y = e.clientY;
      tip.hidden = true;
      draw();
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
  treeState.observer = new ResizeObserver(() => {
    const w = wrap.clientWidth, hgt = wrap.clientHeight;
    if (!w || !hgt) return;
    dpr = window.devicePixelRatio || 1;
    W = w; H = hgt;
    canvas.width = Math.round(W * dpr); canvas.height = Math.round(H * dpr);
    canvas.style.width = `${W}px`; canvas.style.height = `${H}px`;
    if (!v) fit();
    draw();
  });
  treeState.observer.observe(wrap);

  return {
    el: wrap,
    focus(n) { if (!n || !v) return; v.cx = n.x; v.cy = n.y; v.scale = Math.max(v.scale, 0.22); draw(); },
    highlight(from, to) { band = from == null ? null : [from, to]; draw(); },
  };
}

/* ================================================================ guide view */

function renderGuide() {
  const ov = state.overview;
  if (!ov || !ov.builds || !ov.builds.length) return empty("Chưa có build guide nào.", "Vào Cài đặt → Import build.");
  const build = ov.builds.find((b) => String(b.id) === String(state.buildId)) || ov.builds[0];
  const ch = ov.character && !ov.character.error ? ov.character : null;
  const levelOf = (s) => parseInt(s.levels.split("-")[0], 10);
  const current = ch ? build.stages.findIndex((s, i) => {
    const next = build.stages[i + 1];
    return levelOf(s) <= ch.level && (!next || levelOf(next) > ch.level);
  }) : -1;
  if (state.guideStage === null || state.guideStage >= build.stages.length) state.guideStage = Math.max(0, current);
  const idx = state.guideStage;
  const stage = build.stages[idx];

  const body = h("div", {}, h("div", { class: "muted", text: "Đang tải…" }));
  const root = h("div", { class: "view-inner" },
    h("div", { class: "stage-bar" },
      h("div", { class: "stage-title", text: build.title }),
      h("span", { class: "muted", text: [build.author, build.ascendancy].filter(Boolean).join(" · ") }),
      build.link ? h("button", { class: "link", onclick: () => api("open_url", build.link).catch((e) => toast(e.message, true)), text: "Mở guide ↗" }) : null),
    h("div", { class: "tabs" }, build.stages.map((s, i) => h("button", {
      class: i === idx ? "active" : "", onclick: () => { state.guideStage = i; render(); },
    }, `lv ${s.levels}`, i === current ? h("span", { class: "cur", text: "●" }) : null))),
    body);

  const lv = levelOf(stage);
  const calls = [api("stage", lv, build.id)];
  if (idx > 0) calls.push(api("stage_changes", levelOf(build.stages[idx - 1]), lv, build.id));
  Promise.all(calls).then(([st, ch2]) => body.replaceChildren(...guideStageBody(st, ch2))).catch((e) => body.replaceChildren(h("div", { class: "error", text: e.message })));
  return root;
}

function guideStageBody(st, changes) {
  const p = st.passives;
  const out = [];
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
  api("settings").then((s) => root.replaceChildren(...settingsBody(s))).catch((e) => root.replaceChildren(h("div", { class: "error", text: e.message })));
  return root;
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
        s.builds.map((b) => h("tr", {}, h("td", { text: b.title }), h("td", { text: b.stages.map((x) => x.levels).join(", ") }), h("td", { class: "small muted", text: ago(b.imported_at) })))) : h("div", { class: "muted", text: "Chưa có guide nào." }),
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
          toast(`Đã cập nhật: ${r.gems} gem, ${r.passives} passive${r.note ? " (dùng nhánh dev)" : ""}`);
          render();
        }),
        h("span", { class: "faint small", text: "Làm sau mỗi patch lớn. Cần mạng (GitHub)." })))),

    section("Dọn dẹp", null, h("div", { class: "card" },
      h("div", { class: "row" },
        btn("Xem trước", async () => {
          const r = await api("clean", true, null);
          cleanOut.textContent = r.would_remove.length ? `Sẽ xoá ${r.would_remove.length} mục (${fmt(r.bytes_to_free / 1024)} KB):\n${r.would_remove.join("\n")}` : "Không có gì để xoá.";
          cleanOut.className = "small muted pre";
        }),
        btn("Dọn", async () => {
          const r = await api("clean", false, null);
          cleanOut.textContent = `Đã xoá ${r.removed.length} mục (${fmt(r.bytes_freed / 1024)} KB). Database: ${fmt(r.database.bytes_before / 1024)} → ${fmt(r.database.bytes_after / 1024)} KB.`;
          cleanOut.className = "small muted";
        }),
        h("span", { class: "faint small", text: "Cache Python, file tạm của test, nén database. Không xoá snapshot." })),
      cleanOut,
      h("div", { class: "field", style: "margin-top:8px" }, h("label", { text: "Database" }), h("div", { class: "path", text: s.database })))),
  ];
}

/* ================================================================ routing */

const VIEWS = { compare: renderCompare, character: renderCharacter, tree: renderTree, guide: renderGuide, settings: renderSettings };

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
  loadOverview(true);
});

async function boot() {
  try { state.prefs = Object.assign(state.prefs, await api("get_prefs")); } catch (e) { /* defaults */ }
  lastFocusSync = Date.now();
  await loadOverview(true);
}

if (window.pywebview && window.pywebview.api) boot();
else window.addEventListener("pywebviewready", boot, { once: true });
