import { h, mount, btn, iconBtn, icon, field, check, seg, toast, dialog, confirmBox, api, fmt, ago } from "./ui.js";
import { Player } from "./player.js";
import { handoffView, newRequest } from "./handoff.js";
import { mixView, measureFacts, resetCompare, toggleCompare, refresh as refreshMix, stopCompare, compareTime, prepare } from "./mix.js";

const $ = (id) => document.getElementById(id);
const { noteName } = window.TabView;
export const S = { meta: null, projects: [], p: null, view: "score", panel: "step", selectedId: null, step: null, reqId: null, zoom: 5, all: false, busy: false, player: null };
export const STEP = { import: "匯入與選段", setup: "抓譜前設定", analyze: "辨識音符", fingering: "排指法", measure: "量測", propose: "調整音色", export: "匯出" };
const STATUS = { not_started: "未開始", running: "執行中", waiting_input: "等待輸入", needs_review: "待確認", done: "已完成", stale: "已過期", failed: "失敗" };
const TECH = { hammer_on: "槌弦", pull_off: "勾弦", slide: "滑音", bend: "推弦", vibrato: "揉弦", harmonic: "泛音", palm_mute: "手刀悶音", dead: "悶音" };
export const noteText = (n) => [n.midi == null ? "音高未知" : `${noteName(n.midi)}（MIDI ${n.midi}）`, n.string != null ? `第 ${n.string} 弦 ${n.fret} 格` : "未排指法", n.technique && TECH[n.technique]].filter(Boolean).join("，");

let score = null, box = null;

// ---------------------------------------------------------------- 狀態

/** 執行會回傳專案的請求，更新畫面。失敗時顯示原因並回傳 null。 */
export async function act(promise, done) {
  S.busy = true;
  const slow = setTimeout(render, 200); // 夠快就不閃爍
  try {
    const p = await promise;
    if (S.p && p.id === S.p.id) S.p = p;
    if (done) toast(done);
    return p;
  } catch (e) {
    toast(e.message, true);
    if (S.p) S.p = await api(`/projects/${S.p.id}`).catch(() => S.p);
    return null;
  } finally {
    clearTimeout(slow);
    S.busy = false;
    render();
    loadProjects();
  }
}
const url = (path = "") => `/projects/${S.p.id}${path}`;
const patch = (body) => act(api(url(), "PATCH", body));
const ops = (...list) => act(api(url("/notes"), "POST", { ops: list }));
async function loadProjects() {
  S.projects = await api("/projects").catch(() => S.projects);
  sidebar();
}

async function openProject(id) {
  try {
    const p = await api(`/projects/${id}`);
    closeProject();
    S.p = p;
    S.view = p.kind === "mix" ? "mix" : "score";
    S.panel = "step";
    localStorage.last = id;
    await build();
  } catch (e) { toast(e.message, true); }
}
function closeProject() {
  resetCompare();
  if (S.player) S.player.destroy();
  if (score) score.destroy();
  score = box = S.player = S.p = S.selectedId = S.step = S.reqId = null;
}
function goHome() { closeProject(); delete localStorage.last; render(); }

async function build() {
  box = { top: h("div", { class: "topbar" }), player: h("div"), steps: h("nav", { class: "steps", "aria-label": "步驟" }), work: h("div", { class: "work" }), actions: h("div", { class: "actions" }) };
  $("main").replaceChildren(...Object.values(box));
  S.player = new Player(box.player, {
    onTime: (t, playing) => {
      if (playing) stopCompare();
      if (score) score.setTime(t, playing);
    },
    onSelection: async (selection) => { if (await patch({ selection })) { S.player.a = S.player.b = null; if (S.p.kind === "mix") refreshMix(); } },
    onError: () => {},
  });
  await loadMedia();
  render();
}
async function loadMedia() {
  const peaks = S.p.source.missing ? [] : await api(url("/peaks")).catch(() => []);
  if (S.player) { S.player.load(S.p, peaks); S.player.seek(S.p.selection.start_ms); }
}

// ---------------------------------------------------------------- 匯入

async function chooseFile(kind) {
  if (S.meta.native_picker) {
    const { path } = await api("/pick-file", "POST", { kind });
    return path ? { path } : null; // 直接引用原檔，不複製
  }
  return new Promise((resolve) => {
    const i = h("input", { type: "file", accept: { mix: ".wav" }[kind] || ".wav,.mp3,.mp4" });
    i.onchange = () => resolve(i.files[0] ? { file: i.files[0] } : null);
    i.oncancel = () => resolve(null);
    i.click();
  });
}
async function importProject(kind, picked) {
  const got = picked || (await chooseFile(kind).catch((e) => toast(e.message, true)));
  if (!got) return;
  S.importing = true;
  render();
  try {
    let p;
    if (got.path) p = await api("/projects/from-path", "POST", { path: got.path, kind });
    else {
      const f = new FormData();
      f.append("kind", kind);
      f.append("file", got.file);
      p = await api("/projects/upload", "POST", f);
    }
    S.importing = false;
    await loadProjects();
    await openProject(p.id);
  } catch (e) { S.importing = false; toast(e.message, true); render(); }
}
async function openJson() {
  // 專案檔內容要由網頁讀取，統一走檔案選取器
  const i = h("input", { type: "file", accept: ".json" });
  i.onchange = async () => {
    const f = new FormData();
    f.append("file", i.files[0]);
    try { const p = await api("/projects/import-json", "POST", f); await loadProjects(); await openProject(p.id); }
    catch (e) { toast(e.message, true); }
  };
  i.click();
}
async function relink() {
  const got = await chooseFile(S.p.kind).catch((e) => toast(e.message, true));
  if (!got) return;
  const send = (force) => {
    if (got.path) return api(url("/relink"), "POST", { path: got.path, force });
    const f = new FormData();
    f.append("file", got.file);
    f.append("force", force);
    return api(url("/relink-upload"), "POST", f);
  };
  try {
    try { S.p = await send(false); }
    catch (e) {
      if (e.code !== "hash_mismatch") throw e;
      if (!(await confirmBox("檔案內容不同", "這個檔案和原本的素材不一樣。換過去之後，既有音符的時間可能對不上，舊的外部回覆也不能再套用。", "換成這個檔案"))) return;
      S.p = await send(true);
    }
    toast("已重新指定素材");
    await loadMedia();
    render();
  } catch (e) { toast(e.message, true); }
}

// ---------------------------------------------------------------- 畫面

export function render() {
  sidebar();
  statusBar();
  $("app").classList.toggle("no-panel", !S.p);
  if (!S.p) return home();
  if (!box) return;
  if (S.player.p && S.player.p !== S.p) S.player.build(S.p);
  topbar();
  steps();
  work();
  actions();
  panel();
}

function sidebar() {
  const item = (p) => p.broken ? h("div", { class: "project" }, h("b", {}, p.name), h("small", {}, ""), h("small", {}, "專案檔損壞，無法開啟"))
    : h("button", { type: "button", class: "project", "aria-current": String(!!S.p && S.p.id === p.id), onclick: () => openProject(p.id) },
      h("b", {}, p.name), h("small", {}, ago(p.updated_at)),
      h("small", {}, p.waiting ? `${p.waiting} 份接力等你貼回` : p.kind === "tab" ? `六線譜，${p.note_count} 個音` : "錄音"));
  mount($("sidebar"),
    h("div", { class: "brand" }, h("img", { src: "icon.svg", alt: "" }), "Music Agent", iconBtn("theme", "切換深淺色", toggleTheme, { kind: "small" })),
    btn("抓六線譜", () => importProject("tab"), { ic: "tab", kind: "nav" }), btn("修錄音", () => importProject("mix"), { ic: "wave", kind: "nav" }),
    btn("開啟專案檔", openJson, { ic: "folder", kind: "nav" }),
    S.projects.length > 0 && h("div", { class: "side-title" }, "專案"),
    h("div", { class: "projects", "data-scroll": "projects" }, S.projects.map(item)));
}

function home() {
  const row = (ic, title, text, fn) => h("button", { type: "button", onclick: fn, disabled: S.importing }, icon(ic), h("b", {}, title), h("small", {}, text));
  mount($("main"), h("div", { class: "home" },
    h("div", {}, h("h1", {}, S.importing ? "正在讀取素材" : "今天要處理什麼？"), h("p", { class: "muted" }, S.importing ? "計算檔案雜湊並讀取長度，大檔案需要一點時間。" : "素材只在這台電腦處理。也可以直接把檔案拖進來。")),
    h("div", { class: "home-actions" },
      row("tab", "抓六線譜", "WAV、MP3 或 MP4。先處理前 30 秒，之後可以換段落", () => importProject("tab")),
      row("wave", "修錄音", "從 Ableton 匯出的 WAV。輸出和原檔等長，可直接拖回原位", () => importProject("mix")),
      row("folder", "開啟專案", S.projects.length ? "從左側選最近的專案，或開啟匯出的專案 JSON" : "開啟之前匯出的專案 JSON", openJson)),
    !S.meta.transcriber.available && h("p", { class: "note-box warn" }, `本機轉譜：${S.meta.transcriber.message}。仍可手動輸入或使用外部模型接力。`)));
}

function topbar() {
  const p = S.p, waiting = p.requests.filter((r) => ["waiting", "draft"].includes(r.status)).length;
  const views = p.kind === "tab" ? [["score", "六線譜"], ["table", "音符表"], ["handoff", "外部接力"]] : [["mix", "效果與試聽"], ["handoff", "外部接力"]];
  mount(box.top,
    h("input", { type: "text", class: "title", value: p.name, "aria-label": "專案名稱", "data-key": "name", onchange: (e) => e.target.value.trim() && patch({ name: e.target.value.trim() }) }),
    h("div", { class: "tabs", role: "tablist" }, views.map(([v, label]) =>
      h("button", { type: "button", role: "tab", class: "btn small", "aria-selected": String(S.view === v), onclick: () => { S.view = v; render(); } }, label, v === "handoff" && waiting > 0 && h("span", { class: "badge amber" }, waiting)))),
    h("span", { class: "grow" }), S.busy && h("span", { class: "spin", "aria-label": "處理中" }),
    btn("回首頁", goHome, { ic: "home", kind: "small" }));
}

function steps() {
  const p = S.p;
  mount(box.steps, S.meta.steps[p.kind].map((s) => {
    const st = p.steps[s];
    return h("button", { type: "button", class: "step", "aria-current": String(S.panel === "step" && currentStep() === s), title: st.message, onclick: () => { S.step = s; S.panel = "step"; render(); } },
      h("span", { class: `dot ${st.status}` }), h("b", {}, STEP[s]), h("small", {}, st.status === "done" || st.status === "failed" ? st.message || STATUS[st.status] : STATUS[st.status]));
  }));
}
const currentStep = () => S.step || S.meta.steps[S.p.kind].find((s) => s !== "import" && S.p.steps[s].status !== "done") || "export";

function work() {
  const p = S.p;
  const need = h("div", { class: "need", style: "margin-bottom:12px" }, h("input", {
    type: "text", value: p.request_text, "data-key": "need", "aria-label": "需求", placeholder: p.kind === "tab" ? "想請模型注意什麼？例如：前奏的低音走向，會寫進外部 Prompt" : "想改善什麼？例如：聲音太悶，會寫進外部 Prompt",
    onchange: (e) => patch({ request_text: e.target.value }) }));
  if (S.view !== "score" && score) { score.destroy(); score = null; }
  if (p.source.missing)
    return mount(box.work, h("div", { class: "empty" }, h("b", {}, "找不到素材檔"), h("p", {}, `「${p.source.filename}」已移動或刪除。譜和設定都還在，重新指定檔案就能繼續。`), btn("重新指定檔案", relink, { ic: "folder", kind: "primary" })));
  if (S.view === "handoff") return mount(box.work, handoffView());
  if (S.view === "mix") return mount(box.work, need, mixView());
  if (S.view === "table") return mount(box.work, noteTable());
  scoreView(need);
}

// ---------------------------------------------------------------- 六線譜

const range = () => (S.all ? { start_ms: 0, end_ms: S.p.source.duration_ms } : S.p.selection);
const visible = () => S.p.notes.filter((n) => n.start_ms < range().end_ms && n.end_ms > range().start_ms);

function scoreView(need) {
  const p = S.p, r = range(), issues = {};
  const rank = { conflict: 3, missing_pitch: 2, missing_fingering: 2, check: 1, review: 1 };
  for (const i of p.issues) if (!issues[i.note_id] || rank[i.kind] > rank[issues[i.note_id]]) issues[i.note_id] = i.kind;
  let host = box.work.querySelector(".tabscore");
  if (!host || !score) {
    host = h("div", { class: "tabscore" });
    if (score) score.destroy();
    score = window.TabView.create(host, {
      onSelect: select, onSeek: (ms) => S.player.seek(ms), onAdd: addNote,
      onChange: (id, changes) => ops({ op: "update", id, changes }),
    });
  }
  const locked = p.locked_ranges.find((k) => k.start_ms === p.selection.start_ms && k.end_ms === p.selection.end_ms);
  mount(box.work, need,
    h("div", { class: "toolbar" }, seg([[false, "選段"], [true, "全曲"]], S.all, (v) => { S.all = v; render(); }, "顯示範圍"),
      seg([[3, "寬鬆"], [5, "適中"], [8, "緊密"]], S.zoom, (v) => { S.zoom = v; render(); }, "排版密度"),
      btn("新增音符", () => addNote(Math.round(S.player.time), null), { ic: "plus", kind: "small" }),
      btn(locked ? "解除鎖定選段" : "鎖定選段", () => act(api(url("/locks"), "POST", { ...p.selection, locked: !locked })), { ic: locked ? "unlock" : "lock", kind: "small" }),
      h("span", { class: "grow" }), !p.settings.bpm && h("span", { class: "fine muted" }, "未填 BPM，依實際時間排版")),
    host,
    !visible().length && h("div", { class: "empty" }, h("b", {}, "這段還沒有音符"),
      h("p", {}, S.meta.transcriber.available ? "按下方「套用並繼續」用本機轉譜，或在弦上點兩下自己新增。" : "本機轉譜尚未安裝。可以在弦上點兩下新增，或交給外部模型。")));
  score.update({ notes: visible(), startMs: r.start_ms, endMs: r.end_ms, secPerRow: S.zoom, settings: p.settings, selectedId: S.selectedId, issues, locks: p.locked_ranges, hints: p.hints, selection: S.all ? p.selection : null });
  score.setTime(S.player.time);
}

function select(id) {
  S.selectedId = id;
  S.panel = "note";
  const n = S.p.notes.find((x) => x.id === id);
  if (n) S.player.seek(n.start_ms);
  render();
}
async function addNote(ms, string) {
  const s = S.p.settings, start = Math.max(0, Math.min(ms, S.p.source.duration_ms - 50));
  const pos = string ? { string, fret: 0, midi: s.tuning[6 - string] + s.capo } : { midi: null, string: null, fret: null };
  const before = new Set(S.p.notes.map((n) => n.id));
  const p = await ops({ op: "add", note: { start_ms: start, end_ms: Math.min(start + 300, S.p.source.duration_ms), ...pos } });
  const added = p && p.notes.find((n) => !before.has(n.id));
  if (added) { S.selectedId = added.id; S.panel = "note"; render(); }
}
/** 直接改弦或格時，音高跟著算。 */
function setPosition(n, string, fret) {
  const s = S.p.settings;
  if (string == null || fret == null || isNaN(fret)) return ops({ op: "update", id: n.id, changes: { string: null, fret: null } });
  const changes = { string, fret };
  if (!["bend", "harmonic", "dead"].includes(n.technique)) changes.midi = s.tuning[6 - string] + s.capo + fret;
  return ops({ op: "update", id: n.id, changes });
}
const candidates = (n) => {
  const s = S.p.settings;
  return n.midi == null ? [] : [1, 2, 3, 4, 5, 6].map((k) => [k, n.midi - s.tuning[6 - k] - s.capo]).filter(([, f]) => f >= 0 && f + s.capo <= s.max_fret);
};

function noteTable() {
  const rows = visible(), kind = Object.fromEntries([...S.p.issues].reverse().map((i) => [i.note_id, i]));
  const num = (n, key, label) => h("input", { type: "number", value: n[key] ?? "", disabled: n.locked, "aria-label": label, "data-key": `${n.id}-${key}`,
    onchange: (e) => ops({ op: "update", id: n.id, changes: { [key]: e.target.value === "" ? null : +e.target.value } }) });
  if (!rows.length) return h("div", { class: "empty" }, h("b", {}, "這段還沒有音符"), btn("新增音符", () => addNote(Math.round(S.player.time), null), { ic: "plus", kind: "outline" }));
  return h("table", {}, h("thead", {}, h("tr", {}, ["", "起點 ms", "終點 ms", "音高 MIDI", "弦格", "技巧", "可信度", "狀態", ""].map((t) => h("th", {}, t)))),
    h("tbody", {}, rows.map((n) => h("tr", { "aria-selected": String(n.id === S.selectedId) },
      h("td", {}, iconBtn("play", "跳到這個音", () => select(n.id), { kind: "small" })), h("td", {}, num(n, "start_ms", "起點")), h("td", {}, num(n, "end_ms", "終點")),
      h("td", {}, h("span", { class: "row", style: "gap:2px" }, num(n, "midi", "音高"), h("span", { class: "muted" }, noteName(n.midi)))),
      h("td", {}, h("select", { "aria-label": "弦格", disabled: n.locked, value: n.string == null ? "" : `${n.string},${n.fret}`, onchange: (e) => { const [a, b] = e.target.value.split(",").map(Number); setPosition(n, a || null, b); } },
        h("option", { value: "" }, "未排"), positionsWithCurrent(n).map(([a, b]) => h("option", { value: `${a},${b}` }, `${a} 弦 ${b} 格`)))),
      h("td", {}, techSelect(n)), h("td", { class: "mono" }, n.confidence == null ? "" : n.confidence.toFixed(2)),
      h("td", {}, n.locked ? h("span", { class: "badge" }, "已鎖定") : kind[n.id] ? h("span", { class: `badge ${kind[n.id].kind === "conflict" ? "red" : "amber"}`, title: kind[n.id].message }, kind[n.id].kind === "conflict" ? "衝突" : "待確認") : ""),
      h("td", { class: "row", style: "gap:0" }, iconBtn(n.locked ? "unlock" : "lock", n.locked ? "解除鎖定" : "鎖定", () => ops({ op: "lock", id: n.id, locked: !n.locked }), { kind: "small" }),
        iconBtn("trash", "刪除音符", () => ops({ op: "delete", id: n.id }), { kind: "small", disabled: n.locked }))))));
}
const positionsWithCurrent = (n) => {
  const list = candidates(n);
  if (n.string != null && !list.some(([a, b]) => a === n.string && b === n.fret)) list.push([n.string, n.fret]);
  return list;
};
const techSelect = (n) => h("select", { "aria-label": "技巧", disabled: n.locked, value: n.technique || "", onchange: (e) => ops({ op: "update", id: n.id, changes: { technique: e.target.value || null } }) },
  h("option", { value: "" }, "無"), S.meta.techniques.map((t) => h("option", { value: t }, TECH[t])));

// ---------------------------------------------------------------- 底部操作

function actions() {
  const p = S.p, cur = S.meta.steps[p.kind].find((s) => !["import", "export"].includes(s) && p.steps[s].status !== "done"), off = S.busy || p.source.missing;
  mount(box.actions,
    btn(cur ? "套用並繼續" : "前往匯出", () => (cur ? advance() : exportBox()), { kind: "primary", disabled: off }),
    p.kind === "tab" ? btn("只重跑選取區間", rerun, { ic: "loop", kind: "outline", disabled: off }) : btn("重新渲染試聽", () => prepare(true), { ic: "loop", kind: "outline", disabled: off }),
    btn("復原", undo, { ic: "undo", disabled: S.busy || !p.undo_label, title: p.undo_label ? `復原「${p.undo_label}」` : "沒有可以復原的步驟" }),
    h("span", { class: "grow" }),
    p.kind === "tab" && check("有疑問再停", p.stop_on_doubt, (v) => patch({ stop_on_doubt: v }), { title: "關閉後每一步都會停下來讓你確認" }),
    btn("匯出", exportBox, { ic: "out", kind: "outline", disabled: off }));
}
async function advance() {
  S.step = null;
  const p = await act(api(url("/advance"), "POST"));
  if (!p) return;
  const at = p.steps[currentStep()];
  if (currentStep() === "export") toast("都處理好了，可以匯出");
  else if (at.message) toast(`${STEP[currentStep()]}：${at.message}`);
}
async function undo() {
  const p = await act(api(url("/undo"), "POST"));
  if (p) { toast(`已復原「${p.undone}」`); if (p.kind === "mix") refreshMix(); }
}
function rerun() {
  const p = S.p, sel = p.selection, state = { what: "analyze", over: false };
  const mine = p.notes.filter((n) => n.edited && !n.locked && n.start_ms >= sel.start_ms && n.start_ms < sel.end_ms).length;
  const radio = (v, label) => h("label", { class: "check" }, h("input", { type: "radio", name: "what", checked: state.what === v, onchange: () => { state.what = v; } }), label);
  dialog({
    title: "只重跑選取區間", label: "重跑", narrow: true,
    body: [h("p", {}, `${fmt(sel.start_ms)} 到 ${fmt(sel.end_ms)}。選段外和已鎖定的音不會改變。`), radio("analyze", "重新辨識音符並排指法"), radio("fingering", "只重排指法"),
      mine > 0 && check(`也覆蓋我改過的 ${mine} 個音`, false, (v) => { state.over = v; })],
    submit: async () => { if (!(await act(api(url(`/steps/${state.what}/run`), "POST", { replace_edited: state.over })))) return false; },
  });
}

function exportBox() {
  const p = S.p, st = { format: p.kind === "tab" ? "html" : "wav", filename: p.name, scope: "selection", include_unconfirmed: true, from_selection_start: false, subtype: "same" };
  const review = p.issues.length, opts = h("div", { class: "stack" });
  const list = p.kind === "tab" ? [["html", "六線譜網頁 ZIP，離線可播放"], ["midi", "MIDI，只含音高與時間"], ["json", "專案 JSON，可重新開啟"]] : [["wav", "處理後 WAV，附效果設定與前後量測"], ["json", "專案 JSON，可重新開啟"]];
  const redraw = () => opts.replaceChildren(...[
    st.format !== "json" && p.kind === "tab" && check("只輸出目前選段", st.scope === "selection", (v) => { st.scope = v ? "selection" : "all"; }),
    st.format !== "json" && p.kind === "tab" && review > 0 && check(`包含未確認的音（目前有 ${review} 個提醒）`, st.include_unconfirmed, (v) => { st.include_unconfirmed = v; }),
    st.format === "midi" && check("以選段起點當作 0 秒", st.from_selection_start, (v) => { st.from_selection_start = v; }),
    st.format === "wav" && field("位元深度", h("select", { value: st.subtype, onchange: (e) => { st.subtype = e.target.value; } }, [["same", "與原檔相同"], ["PCM_24", "24-bit"], ["PCM_16", "16-bit"], ["FLOAT", "32-bit float"]].map(([v, t]) => h("option", { value: v }, t)))),
    st.format === "wav" && h("p", { class: "fine muted" }, "輸出整軌，取樣率、聲道、起點和長度都和原檔一致。"),
  ].filter(Boolean));
  redraw();
  dialog({
    title: "匯出", label: "匯出",
    body: [h("div", { class: "stack", style: "gap:6px" }, list.map(([v, t]) => h("label", { class: "check" }, h("input", { type: "radio", name: "fmt", checked: v === st.format, onchange: () => { st.format = v; redraw(); } }), t))),
      field("檔名", h("input", { type: "text", value: st.filename, onchange: (e) => { st.filename = e.target.value; } }), "會自動加上版本號，不覆蓋舊檔"), opts,
      p.exports.length > 0 && h("div", { class: "stack", style: "gap:2px" }, h("div", { class: "row" }, h("span", { class: "label grow" }, "之前的輸出"), btn("開啟資料夾", () => api(url("/reveal"), "POST"), { ic: "folder", kind: "small" })),
        [...p.exports].reverse().slice(0, 6).map((e) => h("a", { class: "btn small nav", href: `/api/projects/${p.id}/exports/${encodeURIComponent(e.filename)}`, download: "" }, icon("out"), e.filename)))],
    submit: async () => {
      const got = await act(api(url("/export"), "POST", st));
      if (!got) return false;
      const w = got.export.summary.warnings || [];
      dialog({ title: "已匯出", narrow: true, body: [h("p", { class: "mono" }, got.export.filename), got.export.summary.bypass && h("p", { class: "muted" }, "沒有啟用效果，內容和原檔完全相同。"), w.map((t) => h("p", { class: "note-box warn" }, t)),
        h("div", { class: "row" }, btn("開啟資料夾", () => api(url("/reveal"), "POST"), { ic: "folder", kind: "outline" }), h("a", { class: "btn", href: `/api/projects/${p.id}/exports/${encodeURIComponent(got.export.filename)}`, download: "" }, icon("out"), "下載"))] });
    },
  });
}

// ---------------------------------------------------------------- 右側面板

function panel() {
  const p = S.p, tabs = p.kind === "tab" ? [["step", "步驟"], ["note", "音符"], ["issues", "待確認"], ["settings", "設定"], ["versions", "版本"]] : [["step", "步驟"], ["settings", "錄音資訊"], ["versions", "版本"]];
  const view = { step: stepPanel, note: notePanel, issues: issuePanel, settings: p.kind === "tab" ? tabSettings : mixSettings, versions: versionPanel }[S.panel];
  mount($("panel"),
    h("div", { class: "panel-tabs", role: "tablist" }, tabs.map(([k, t]) => h("button", { type: "button", role: "tab", class: "btn small", "aria-selected": String(S.panel === k), onclick: () => { S.panel = k; render(); } }, t, k === "issues" && p.issues.length > 0 && h("span", { class: "badge amber" }, p.issues.length)))),
    h("div", { class: "panel-body stack", "data-scroll": "panel-" + S.panel }, view()));
}

function stepPanel() {
  const p = S.p, s = currentStep(), st = p.steps[s], fixed = s === "import" || s === "export";
  const head = [h("div", { class: "row" }, h("h2", { class: "grow" }, STEP[s]), h("span", { class: `badge ${{ done: "green", failed: "red", needs_review: "amber", waiting_input: "amber", stale: "amber" }[st.status] || ""}` }, STATUS[st.status])),
    st.message && h("p", { class: st.status === "failed" ? "note-box error" : "" }, st.message), st.source && h("p", { class: "fine muted" }, "來源：" + st.source)];
  if (s === "import")
    return [head, h("p", { class: "fine muted" }, p.source.filename), p.source.audio_streams.length > 1 && field("音軌", h("select", { value: p.source.audio_stream, onchange: async (e) => { if (await patch({ audio_stream: +e.target.value })) loadMedia(); } }, p.source.audio_streams.map((t, i) => h("option", { value: i }, `${i + 1}. ${t}`)))),
      btn("重新指定檔案", relink, { ic: "folder", kind: "outline" }), h("p", { class: "fine muted" }, "這一步固定在本機執行。")];
  if (s === "export") return [head, btn("匯出", exportBox, { ic: "out", kind: "outline" })];
  const cfg = p.resolved_config[s], ext = S.meta.external_steps.includes(s);
  const modes = [["local", "本機自動"], ["manual", "自己填"], ext && ["manual_external", "外部模型"], ["skip", "略過"]].filter(Boolean);
  const run = () => act(api(url(`/steps/${s}/run`), "POST", {}));
  return [head,
    field("這一步怎麼做", h("select", { value: cfg.mode, onchange: (e) => act(api(url("/config"), "PUT", { scope: "project", step: s, values: { ...(p.config[s] || {}), mode: e.target.value } })) }, modes.map(([v, t]) => h("option", { value: v }, t)))),
    h("div", { class: "row wrap" }, cfg.mode === "local" && btn(st.status === "not_started" ? "執行" : "重跑", s === "analyze" && st.status !== "not_started" ? rerun : run, { kind: "outline", disabled: S.busy }),
      ext && btn("交給外部模型", () => newRequest(s).catch((e) => toast(e.message, true)), { ic: "send", kind: "outline" }),
      ["needs_review", "waiting_input", "stale"].includes(st.status) && btn("標為完成", () => act(api(url(`/steps/${s}/mark`), "POST", { action: "done" })))),
    s === "measure" && [h("hr"), measureFacts()],
    s === "analyze" && [h("hr"), sensitivity()],
    ext && [h("hr"), btn("進階設定", () => configBox(s), { ic: "gear", kind: "nav" }), h("p", { class: "fine muted" }, `目前的外部模型名稱：${cfg.profile}`)],
    remarks()];
}
function remarks() {
  return S.p.remarks.length > 0 && [h("hr"), h("span", { class: "label" }, "外部備註"), S.p.remarks.map((r) => h("div", { class: "note-box" }, h("div", { class: "fine muted" }, `${r.source}，${fmt(r.start_ms)} 起`), h("div", { style: "white-space:pre-wrap" }, r.text)))];
}
function sensitivity() {
  const s = S.p.settings;
  const slide = (key, label, hint) => field(`${label}（${s[key]}）`, h("input", { type: "range", min: 0.1, max: 0.9, step: 0.05, value: s[key], "data-key": key, onchange: (e) => patch({ settings: { [key]: +e.target.value } }) }), hint);
  return [slide("onset_threshold", "起音門檻", "漏音就調低，多出雜音就調高"), slide("frame_threshold", "延音門檻", "調低會讓延音變長")];
}

function notePanel() {
  const p = S.p, n = p.notes.find((x) => x.id === S.selectedId);
  if (!n) return h("p", { class: "muted" }, "點一個音來查看和修改。在弦上點兩下可以新增。");
  const up = (changes) => ops({ op: "update", id: n.id, changes }), issues = p.issues.filter((i) => i.note_id === n.id && i.kind !== "review");
  const num = (key, label) => field(label, h("input", { type: "number", value: n[key] ?? "", disabled: n.locked, "data-key": "n-" + key, onchange: (e) => up({ [key]: e.target.value === "" ? null : +e.target.value }) }));
  const step = p.source.fps ? 1000 / p.source.fps : 40;
  const near = p.notes.filter((x) => x.id !== n.id && Math.abs(x.start_ms - n.start_ms) <= 35).length;
  return [
    h("div", { class: "row" }, h("h2", { class: "grow" }, n.midi == null ? "音高未知" : noteName(n.midi)), iconBtn(n.locked ? "lock" : "unlock", n.locked ? "解除鎖定" : "鎖定這個音", () => ops({ op: "lock", id: n.id, locked: !n.locked }), { "aria-pressed": String(n.locked) }),
      iconBtn("trash", "刪除音符", () => ops({ op: "delete", id: n.id }), { disabled: n.locked })),
    n.locked && h("p", { class: "fine muted" }, "已鎖定。重跑、改 Capo 或外部結果都不會動到它。"),
    issues.map((i) => h("p", { class: `note-box ${i.kind === "conflict" ? "error" : "warn"}` }, i.message)),
    p.source.has_video && !p.settings.ignore_video && h("div", { class: "frames" }, [[-step * 3, "前"], [0, "起音"], [step * 3, "後"]].map(([d, t]) => {
      const ms = Math.max(0, Math.round(n.start_ms + d));
      return h("figure", {}, h("img", { src: `/api/projects/${p.id}/frame?ms=${ms}&o=${p.settings.video_offset_ms}`, alt: `${t}影格`, loading: "lazy", onclick: () => bigFrame(ms) }), h("figcaption", {}, `${t} ${fmt(ms)}`));
    })),
    h("div", { class: "field" }, h("span", {}, "同音高的其他按法"), h("div", { class: "positions" }, candidates(n).map(([s, f]) => btn(`${s} 弦 ${f} 格`, () => up({ string: s, fret: f }), { kind: "outline small", "aria-pressed": String(s === n.string && f === n.fret), disabled: n.locked })), !candidates(n).length && h("span", { class: "fine muted" }, n.midi == null ? "先填音高" : "目前調弦彈不出這個音"))),
    h("div", { class: "cols" }, field("弦（1 最細）", h("select", { value: n.string ?? "", disabled: n.locked, "data-key": "n-string", onchange: (e) => setPosition(n, +e.target.value || null, n.fret ?? 0) }, h("option", { value: "" }, "未排"), [1, 2, 3, 4, 5, 6].map((i) => h("option", { value: i }, i)))),
      field("格（音高會跟著改）", h("input", { type: "number", min: 0, value: n.fret ?? "", disabled: n.locked || n.string == null, "data-key": "n-fret", onchange: (e) => setPosition(n, n.string, e.target.value === "" ? NaN : +e.target.value) })),
      num("start_ms", "起點（毫秒）"), num("end_ms", "終點（毫秒）"), num("midi", "音高 MIDI"), field("技巧", techSelect(n))),
    field("備註", h("input", { type: "text", value: n.remark, disabled: n.locked, "data-key": "n-remark", onchange: (e) => up({ remark: e.target.value }) })),
    n.review && !n.locked && btn("確認這個音", () => up({ review: false, remark: "" }), { kind: "outline" }),
    h("p", { class: "fine muted" }, [{ local: "本機轉譜", manual: "手動新增" }[n.origin] || "外部模型", n.edited && "改過", n.confidence != null && `可信度 ${n.confidence.toFixed(2)}（只供排序）`, near > 0 && `同時還有 ${near} 個音`].filter(Boolean).join("，"))];
}
const bigFrame = (ms) => dialog({ title: `畫面 ${fmt(ms)}`, body: h("img", { src: `/api/projects/${S.p.id}/frame?ms=${ms}&o=${S.p.settings.video_offset_ms}`, alt: "放大影格", style: "width:100%;border-radius:8px" }) });

function issuePanel() {
  const list = S.p.issues;
  if (!list.length) return h("p", { class: "muted" }, S.p.notes.length ? "沒有待確認的項目。" : "還沒有音符。");
  return [h("p", { class: "fine muted" }, `${list.filter((i) => i.kind === "conflict").length} 個衝突，${list.filter((i) => i.kind !== "conflict").length} 個待確認。`),
    h("div", {}, list.slice(0, 300).map((i) => h("button", { type: "button", class: `issue ${i.kind}`, onclick: () => { const r = range(); if (i.start_ms < r.start_ms || i.start_ms >= r.end_ms) S.all = true; select(i.note_id); } }, h("small", { class: "mono" }, fmt(i.start_ms)), h("span", {}, i.message))))];
}

const TUNINGS = { "40,45,50,55,59,64": "標準 EADGBE", "38,45,50,55,59,64": "Drop D", "38,45,50,55,57,62": "DADGAD", "38,43,50,55,59,62": "Open G", "38,45,50,54,57,62": "Open D", "39,44,49,54,58,63": "降半音" };
function tabSettings() {
  const p = S.p, s = p.settings, set = (v) => patch({ settings: v });
  const num = (key, label, attrs = {}, hint) => field(label, h("input", { type: "number", value: s[key] ?? "", "data-key": "s-" + key, onchange: (e) => set({ [key]: e.target.value === "" ? null : +e.target.value }), ...attrs }), hint);
  return [
    h("div", { class: "row" }, h("h2", { class: "grow" }, "調弦與 Capo"), (s.tuning_assumed || s.capo_assumed) && btn("確認", () => set({ tuning_assumed: false, capo_assumed: false }), { kind: "outline small" })),
    (s.tuning_assumed || s.capo_assumed) && h("p", { class: "note-box warn" }, `${[s.tuning_assumed && "調弦", s.capo_assumed && "Capo"].filter(Boolean).join("和 ")}目前是假設值，不對的話弦格會全部偏掉。`),
    field("常用調弦", h("select", { value: TUNINGS[s.tuning.join()] ? s.tuning.join() : "", onchange: (e) => e.target.value && set({ tuning: e.target.value.split(",").map(Number), tuning_assumed: false }) }, h("option", { value: "" }, "自訂"), Object.entries(TUNINGS).map(([v, t]) => h("option", { value: v }, t)))),
    h("div", { class: "strings" }, s.tuning.map((m, i) => h("label", {}, `${6 - i} 弦`, h("input", { type: "number", value: m, "data-key": "tun" + i, onchange: (e) => { const t = [...s.tuning]; t[i] = +e.target.value; set({ tuning: t }); } }), noteName(m)))),
    h("div", { class: "cols" }, num("capo", "Capo", { min: 0, max: 12 }), num("max_fret", "實琴最高格", { min: 5, max: 36 })),
    h("p", { class: "fine muted" }, "改這裡只會重排沒鎖定的指法，不會重新辨識。"), h("hr"),
    h("h2", {}, "節拍"), h("div", { class: "cols" }, num("bpm", "BPM", { step: "any" }), field("拍號", h("input", { type: "text", value: s.time_signature || "", placeholder: "4/4", "data-key": "s-sig", onchange: (e) => set({ time_signature: e.target.value.trim() || null }) }))),
    h("div", { class: "row" }, h("span", { class: "fine muted grow" }, `第一拍在 ${fmt(s.beat_offset_ms)}`), btn("設為目前位置", () => set({ beat_offset_ms: Math.round(S.player.time) }), { kind: "small outline" })), h("hr"),
    h("h2", {}, "指法偏好"), h("div", { class: "cols" }, field("空弦", h("select", { value: s.open_strings, onchange: (e) => set({ open_strings: e.target.value }) }, [["prefer", "多用"], ["neutral", "不特別"], ["avoid", "少用"]].map(([v, t]) => h("option", { value: v }, t)))), num("max_span", "左手跨度上限（格）", { min: 2, max: 7 })),
    hintEditor(), field("已知指法", h("textarea", { rows: 2, "data-key": "s-known", value: s.known_fingering, onchange: (e) => set({ known_fingering: e.target.value }) }), "會寫進外部 Prompt"), field("樂器", h("input", { type: "text", value: s.instrument, "data-key": "s-inst", onchange: (e) => set({ instrument: e.target.value }) })),
    p.source.has_video && [h("hr"), h("h2", {}, "影像"), num("video_offset_ms", "影像偏移（毫秒）", {}, "畫面比聲音慢就填正數"), check("忽略畫面", s.ignore_video, (v) => set({ ignore_video: v }))]];
}
function hintEditor() {
  const p = S.p, fret = h("input", { type: "number", min: 0, max: 24, value: 5, "aria-label": "格數", style: "width:64px" });
  return h("div", { class: "field" }, h("span", {}, "把位提示（軟性，只影響排序）"),
    p.hints.map((k) => h("div", { class: "row fine" }, h("span", { class: "grow" }, `${fmt(k.start_ms)} 到 ${fmt(k.end_ms)}，約第 ${k.fret} 格`), iconBtn("trash", "移除提示", () => patch({ hints: p.hints.filter((x) => x.id !== k.id) }), { kind: "small" }))),
    h("div", { class: "row" }, h("span", { class: "fine" }, "選段內左手約在第"), fret, h("span", { class: "fine" }, "格"), btn("加入", () => patch({ hints: [...p.hints, { ...p.selection, fret: +fret.value }] }), { kind: "small outline" })));
}

function mixSettings() {
  const m = S.p.mix, set = (v) => patch({ mix: v }), text = (key, label, ph) => field(label, h("input", { type: "text", value: m[key], placeholder: ph, "data-key": "m-" + key, onchange: (e) => set({ [key]: e.target.value }) }));
  const has = m.noise_start_ms != null;
  return [h("h2", {}, "錄音資訊"), field("內容", h("select", { value: m.source_type, onchange: (e) => set({ source_type: e.target.value }) }, [["guitar", "吉他"], ["vocal", "人聲"], ["other", "其他"]].map(([v, t]) => h("option", { value: v }, t)))),
    text("pickup", "拾音器", "例如：壓電、音孔磁性"), text("microphone", "麥克風", "例如：電容，距離 30 公分"), text("preference", "偏好", "例如：溫暖、保留撥弦聲"),
    h("p", { class: "fine muted" }, "這些只會寫進外部 Prompt，不會自動改變效果。"), h("hr"), h("h2", {}, "底噪"),
    h("p", { class: "fine muted" }, has ? `安靜段：${fmt(m.noise_start_ms)} 到 ${fmt(m.noise_end_ms)}` : "在波形上選一段沒有彈奏的地方，再按下面的按鈕。沒有指定時底噪會標示未知。"),
    h("div", { class: "row wrap" }, btn("用目前選段估計底噪", async () => { if (await set({ noise_start_ms: S.p.selection.start_ms, noise_end_ms: S.p.selection.end_ms })) act(api(url("/steps/measure/run"), "POST", {})); }, { kind: "outline small" }), has && btn("清除", () => set({ noise_start_ms: null, noise_end_ms: null }), { kind: "small" })),
    h("hr"), h("h2", {}, "量測結果"), measureFacts()];
}

function versionPanel() {
  const p = S.p, name = h("input", { type: "text", placeholder: "例如：副歌改好", "aria-label": "版本名稱", "data-key": "ver" }), list = h("div", { class: "stack", style: "gap:4px" });
  const load = async () => {
    const rows = await api(url("/versions")).catch(() => []);
    list.replaceChildren(...(rows.length ? rows.map((v) => h("div", { class: "row" }, h("span", { class: "grow" }, v.name, h("div", { class: "fine muted" }, ago(v.created_at) + "前")), btn("還原", () => act(api(url(`/versions/${v.id}/restore`), "POST"), `已還原「${v.name}」`), { kind: "small outline" }))) : [h("p", { class: "fine muted" }, "還沒有另存的版本。")]));
  };
  load();
  const m = p.metrics;
  return [h("h2", {}, "另存版本"), h("div", { class: "row" }, name, btn("儲存", async () => { await api(url("/versions"), "POST", { name: name.value }); name.value = ""; toast("已另存版本"); load(); }, { kind: "outline" })), list, h("hr"),
    h("h2", {}, "成效紀錄"), h("dl", { class: "facts", style: "margin:0" }, (p.kind === "tab" ? [["改譜時間", `${(m.edit_seconds / 60).toFixed(1)} 分`], ["每分鐘素材", `${m.edit_minutes_per_minute} 分`], ["衝突指法", m.unplayable], ["轉譜推論", `${m.transcribe_runs} 次`]] : [["盲聽次數", m.blind_votes.length]]).concat([["手動接力", `${m.manual_handoffs} 次`], ["外部請求", `${m.api_calls} 次`]]).map(([a, b]) => [h("dt", {}, a), h("dd", {}, b)])),
    p.kind === "tab" && h("p", { class: "fine muted" }, "沒有人工標註，所以不顯示準確率。")];
}

// ---------------------------------------------------------------- 進階設定

async function configBox(step) {
  const p = S.p, c = { ...p.resolved_config[step] }, list = h("datalist", { id: "profiles" }, [...new Set(["Gemini Neon", ...Object.keys(S.meta.profiles)])].map((n) => h("option", { value: n })));
  const scope = h("select", { "aria-label": "套用層級" }, [["project", "這個專案"], ["selection", "只有目前選段"], ["global", "所有專案的預設"]].map(([v, t]) => h("option", { value: v }, t)));
  const prompt = h("textarea", { class: "prompt", rows: 13, value: c.prompt_template }), media = new Set(c.media);
  const medias = h("div", { class: "row wrap" }), draw = () => medias.replaceChildren(...[["clip", "WAV"], ["video", "MP4"], ["frames", "影格"], ["json", "量測 JSON"]].filter(([k]) => (p.kind === "mix" ? ["clip", "json"] : ["clip", "video", "frames"]).includes(k)).map(([k, t]) => check(t, media.has(k), (v) => (v ? media.add(k) : media.delete(k)))));
  draw();
  const profile = h("input", { type: "text", value: c.profile, list: "profiles", onchange: () => {
    const saved = (S.meta.profiles[profile.value] || {})[step]; // 每個名稱、每個步驟各自記住自己的 Prompt
    if (saved) { prompt.value = saved.prompt_template; media.clear(); (saved.media || []).forEach((m) => media.add(m)); draw(); }
  } });
  const save = (values) => act(api(url("/config"), "PUT", { scope: scope.value, step, values }));
  const base = () => (scope.value === "project" && p.config[step] ? { mode: p.config[step].mode } : {});
  const ok = await dialog({
    title: `${STEP[step]}：進階設定`, label: "儲存",
    body: [h("div", { class: "cols" }, field("外部模型名稱", profile, "只是顯示名稱，可以自由命名"), field("套用到", scope)), list, h("div", { class: "field" }, h("span", {}, "預設準備的檔案"), medias),
      field("Prompt 範本", prompt, `可用變數：${S.meta.variables.map((v) => `{{${v}}}`).join("、")}`),
      h("div", { class: "row wrap" }, btn("還原預設", async () => { if (await save(null)) { const d = S.p.resolved_config[step]; prompt.value = d.prompt_template; profile.value = d.profile; media.clear(); d.media.forEach((m) => media.add(m)); draw(); toast("已還原這個層級的設定"); } }, { kind: "small outline" }),
        h("a", { class: "btn small", href: `/api/projects/${p.id}/config/export`, download: "" }, icon("out"), "匯出設定")),
      h("p", { class: "note-box" }, "API 直連尚未啟用。這一版只有手動接力，程式不會送出任何外部請求。")],
    submit: async () => {
      const mode = base().mode;
      if (!(await save({ profile: profile.value.trim(), prompt_template: prompt.value, media: [...media], ...(mode ? { mode } : {}) }))) return false;
    },
  });
  if (ok) { S.meta = await api("/meta"); toast("已儲存設定"); }
}

// ---------------------------------------------------------------- 狀態列、主題、快捷鍵

function statusBar() {
  const t = S.meta.transcriber, p = S.p;
  mount($("status"), h("span", {}, t.available ? `本機轉譜：${t.name}` : `本機轉譜：${t.message}`), !S.meta.ffmpeg && h("span", { class: "danger" }, "找不到 FFmpeg，無法讀取 MP3 和 MP4"),
    p && h("span", {}, `外部請求 ${p.metrics.api_calls} 次`), p && h("span", { class: "end" }, S.busy ? "處理中" : `已儲存，第 ${p.revision} 版`));
}
function toggleTheme() {
  const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
  localStorage.theme = document.documentElement.dataset.theme = next;
  if (S.player) S.player.draw();
}

addEventListener("keydown", (e) => {
  if (!S.p || document.querySelector("dialog[open]")) return;
  const typing = /INPUT|TEXTAREA|SELECT/.test(e.target.tagName) && !["checkbox", "radio", "range"].includes(e.target.type);
  if (typing) return;
  const n = S.p.notes.find((x) => x.id === S.selectedId), key = e.key.toLowerCase();
  if ((e.ctrlKey || e.metaKey) && key === "z") undo();
  else if (e.ctrlKey || e.metaKey || e.altKey) return;
  else if (e.key === " ") { if (e.target.tagName === "BUTTON" && e.target.matches(":focus-visible")) return; S.view === "mix" ? toggleCompare() : S.player.toggle(); }
  else if (key === "a") S.player.setPoint("a");
  else if (key === "b") S.player.setPoint("b");
  else if (key === "l" && n) ops({ op: "lock", id: n.id, locked: !n.locked });
  else if (e.key === "Delete" && n) ops({ op: "delete", id: n.id });
  else if ((e.key === "ArrowLeft" || e.key === "ArrowRight") && S.p.kind === "tab") {
    const list = visible(), i = list.findIndex((x) => x.id === S.selectedId), next = list[i + (e.key === "ArrowRight" ? 1 : -1)] || list[0];
    if (next) select(next.id);
  } else return;
  e.preventDefault();
});
addEventListener("dragover", (e) => { e.preventDefault(); $("main").classList.add("dropping"); });
addEventListener("dragleave", (e) => { if (!e.relatedTarget) $("main").classList.remove("dropping"); });
addEventListener("drop", async (e) => {
  e.preventDefault();
  $("main").classList.remove("dropping");
  const file = e.dataTransfer.files[0];
  if (!file) return;
  let kind = "tab";
  if (/\.wav$/i.test(file.name)) kind = await dialog({ title: file.name, narrow: true, label: "修錄音", cancel: "抓六線譜", body: h("p", {}, "要拿這個 WAV 做什麼？"), submit: () => "mix" }) || "tab";
  importProject(kind, { file });
});

(async function start() {
  document.documentElement.dataset.theme = localStorage.theme || (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
  try {
    S.meta = await api("/meta");
    S.projects = await api("/projects");
  } catch (e) { return toast(e.message, true); }
  const last = S.projects.find((p) => p.id === localStorage.last && !p.broken);
  render();
  if (last) openProject(last.id);
})();
window.__S = S;
