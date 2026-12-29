// 修錄音：效果鏈（控制項由後端型別定義產生）、等響度 A/B、盲聽。
import { h, btn, iconBtn, seg, check, api, toast, fmt } from "./ui.js";
import { S, act, render } from "./app.js";

const C = { ctx: null, playing: false, which: "processed", blind: null, pos: 0, key: null, meta: null, busy: false };
let timer;

export function stopCompare() {
  if (C.nodes) for (const n of C.nodes) try { n.src.stop(); } catch { /* 已停止 */ }
  if (C.playing) C.pos = now();
  C.nodes = null;
  C.playing = false;
}
export function resetCompare() {
  stopCompare();
  Object.assign(C, { key: null, meta: null, pos: 0, blind: null, buffers: null });
}

const now = () => (C.playing ? (C.offset + C.ctx.currentTime - C.started) % C.buffers.original.duration : C.pos);
const gainOf = (w) => 10 ** (C.meta.gains[w + "_db"] / 20);
// 盲聽時 X／Y 隨機對應，畫面上看不出哪個是處理版
const audible = () => (C.blind ? C.blind.map[C.blind.on] : C.which);

export async function prepare(keep) {
  C.busy = true;
  render();
  try {
    const meta = await api(`/projects/${S.p.id}/mix/preview`, "POST");
    if (C.key !== meta.key) {
      const resume = C.playing, at = keep ? now() : 0;
      C.ctx ||= new AudioContext();
      const get = async (w) => C.ctx.decodeAudioData(await (await fetch(`/api/projects/${S.p.id}/mix/preview/${meta.key}/${w}`)).arrayBuffer());
      const [original, processed] = await Promise.all([get("original"), get("processed")]);
      stopCompare();
      Object.assign(C, { key: meta.key, buffers: { original, processed }, pos: Math.min(at, original.duration - 0.01) });
      C.meta = meta;
      if (resume) play();
    }
    C.meta = meta;
  } catch (e) { toast(e.message, true); }
  C.busy = false;
  render();
}

function play() {
  S.player.audio.pause();
  C.ctx.resume();
  C.nodes = ["original", "processed"].map((w) => {
    const src = C.ctx.createBufferSource(), g = C.ctx.createGain();
    src.buffer = C.buffers[w];
    src.loop = true;
    src.connect(g).connect(C.ctx.destination);
    g.gain.value = w === audible() ? gainOf(w) : 0;
    return { w, src, g };
  });
  C.offset = C.pos;
  C.started = C.ctx.currentTime + 0.02;
  for (const n of C.nodes) n.src.start(C.started, C.pos);
  C.playing = true;
}
/** 兩條音軌同時在跑，切換只是交換音量，播放位置不會變。 */
function swap() {
  if (C.nodes) for (const n of C.nodes) n.g.gain.setTargetAtTime(n.w === audible() ? gainOf(n.w) : 0, C.ctx.currentTime, 0.006);
  render();
}
export async function toggleCompare() {
  if (C.playing) { stopCompare(); return render(); }
  if (!C.key) await prepare();
  if (C.key) { play(); render(); }
}
export const compareTime = () => (C.meta && C.playing ? C.meta.start_ms + now() * 1000 : null);

async function commit(effects) {
  await act(api(`/projects/${S.p.id}/effects`, "PUT", { effects }));
  refresh();
}
/** 改參數只重新渲染本機試聽，不會呼叫任何模型。 */
export function refresh() {
  clearTimeout(timer);
  if (C.key) timer = setTimeout(() => prepare(true), 350);
}

function comparePanel() {
  const g = C.meta && C.meta.gains, bar = h("i");
  const step = () => {
    if (!bar.isConnected) return;
    if (C.buffers) bar.style.width = (now() / C.buffers.original.duration) * 100 + "%";
    requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
  const vote = async (pick) => {
    const real = pick === "same" ? "same" : C.blind.map[pick];
    await act(api(`/projects/${S.p.id}/mix/vote`, "POST", { choice: real }));
    toast({ same: "已記錄：聽不出差別", original: "你選的是原音", processed: "你選的是處理版" }[real]);
    C.blind = null;
    swap();
  };
  const votes = S.p.metrics.blind_votes, count = (c) => votes.filter((v) => v.choice === c).length;
  return h("section", { class: "compare", "aria-label": "比較試聽" },
    h("div", { class: "row wrap" },
      iconBtn(C.playing ? "pause" : "play", C.playing ? "暫停比較" : "播放比較", toggleCompare, { kind: "primary", disabled: C.busy }),
      C.blind ? seg([["x", "X"], ["y", "Y"]], C.blind.on, (v) => { C.blind.on = v; swap(); }, "盲聽切換")
        : seg([["original", "原音"], ["processed", "處理版"]], C.which, (v) => { C.which = v; swap(); }, "比較切換"),
      C.busy ? h("span", { class: "spin" }) : !C.key && h("span", { class: "muted" }, "循環播放選段，隨時切換兩個版本"),
      h("span", { class: "grow" }),
      C.blind ? [btn("X 比較好", () => vote("x"), { kind: "outline small" }), btn("Y 比較好", () => vote("y"), { kind: "outline small" }), btn("聽不出來", () => vote("same"), { kind: "small" }), btn("結束盲聽", () => { C.blind = null; swap(); }, { kind: "small" })]
        : C.key && btn("盲聽", () => { C.blind = { on: "x", map: Math.random() < 0.5 ? { x: "original", y: "processed" } : { x: "processed", y: "original" } }; swap(); }, { kind: "outline small", title: "隱藏名稱，憑耳朵選" })),
    h("div", { class: "progress", onclick: (e) => {
      if (!C.buffers) return;
      const b = e.currentTarget.getBoundingClientRect(), on = C.playing;
      stopCompare();
      C.pos = ((e.clientX - b.left) / b.width) * C.buffers.original.duration;
      if (on) play();
      render();
    } }, bar),
    g && !C.blind && h("p", { class: "fine muted" },
      g.approximate ? "已用 RMS 近似對齊音量。" : "已對齊到相同響度。",
      `原音 ${g.original_loudness ?? "無"} ${g.unit}，處理版 ${g.processed_loudness ?? "無"} ${g.unit}。這個補償只用在試聽，不影響匯出。`,
      C.meta.truncated && " 試聽只取選段前 3 分鐘。"),
    C.meta && C.meta.notes.map((n) => h("p", { class: "note-box warn" }, n)),
    votes.length > 0 && h("p", { class: "fine muted" }, `盲聽紀錄：處理版 ${count("processed")}，原音 ${count("original")}，聽不出來 ${count("same")}`));
}

function effectCard(fx, i, all) {
  const spec = S.meta.effects[fx.type], nyquist = S.p.source.sample_rate / 2;
  const put = (patch) => commit(all.map((e, j) => (j === i ? { ...e, ...patch } : e)));
  const swapWith = (j) => { const n = [...all]; [n[i], n[j]] = [n[j], n[i]]; commit(n); };
  const param = ([key, q]) => {
    const lo = q.ui_min ?? q.minimum ?? 0, hi = Math.min(q.ui_max ?? q.maximum ?? nyquist, q.unit === "Hz" ? nyquist - 1 : Infinity);
    const log = q.scale === "log", to = (v) => (log ? Math.log(v / lo) / Math.log(hi / lo) : (v - lo) / (hi - lo));
    const from = (t) => { const v = log ? lo * (hi / lo) ** t : lo + (hi - lo) * t; return +(Math.round(v / q.step) * q.step).toFixed(2); };
    const num = h("input", { type: "number", step: "any", value: fx[key], "data-key": `${fx.id}-${key}`, "aria-label": `${spec.label} ${q.label}`,
      onchange: (e) => (e.target.value === "" ? (e.target.value = fx[key]) : put({ [key]: +e.target.value })) });
    return h("div", { class: "param" }, h("span", {}, q.label),
      h("input", { type: "range", min: 0, max: 1, step: 0.001, value: to(fx[key]), "data-key": `${fx.id}-${key}-r`, "aria-label": `${spec.label} ${q.label} 滑桿`,
        oninput: (e) => { num.value = from(+e.target.value); }, onchange: (e) => put({ [key]: from(+e.target.value) }) }), num, h("span", { class: "muted" }, q.unit));
  };
  return h("article", { class: "fx" + (fx.enabled ? "" : " off") },
    h("header", {}, h("b", {}, spec.label), fx.start_ms != null && h("span", { class: "badge" }, `${fmt(fx.start_ms)} 到 ${fmt(fx.end_ms)}`), h("span", { class: "grow" }),
      check("啟用", fx.enabled, (v) => put({ enabled: v })),
      iconBtn("up", "往前移", () => swapWith(i - 1), { kind: "small", disabled: !i }), iconBtn("down", "往後移", () => swapWith(i + 1), { kind: "small", disabled: i === all.length - 1 }),
      iconBtn("trash", "移除效果", () => commit(all.filter((_, j) => j !== i)), { kind: "small" })),
    h("div", { class: "fx-body" }, fx.reason && h("p", { class: "fine muted" }, fx.reason), Object.entries(spec.params).map(param),
      check("只作用在目前選段", fx.start_ms != null, (v) => put(v ? S.p.selection : { start_ms: null, end_ms: null }))));
}

export function mixView() {
  const p = S.p, limiter = p.effects.findIndex((e) => e.type === "limiter" && e.enabled);
  const after = limiter >= 0 && p.effects.slice(limiter + 1).some((e) => e.enabled);
  return h("div", {}, comparePanel(),
    h("div", { class: "toolbar" }, h("span", { class: "label" }, "預設"),
      Object.entries(S.meta.presets).map(([k, label]) => btn(label, async () => { await act(api(`/projects/${p.id}/effects`, "PUT", { preset: k })); refresh(); }, { kind: "outline small" })),
      h("span", { class: "grow" }),
      h("select", { "aria-label": "加入效果", style: "width:auto", value: "", onchange: (e) => e.target.value && commit([...p.effects, S.meta.effects[e.target.value].defaults]) },
        h("option", { value: "" }, "加入效果"), Object.entries(S.meta.effects).map(([k, e]) => h("option", { value: k }, e.label)))),
    after && h("p", { class: "note-box warn", style: "margin-bottom:8px" }, "輸出限幅後面還有效果，後面的增益可能再次超過上限。建議把限幅移到最後。"),
    p.effects.length ? h("div", { class: "fx-list" }, p.effects.map(effectCard))
      : h("div", { class: "empty" }, h("b", {}, "目前是原音，沒有套用任何效果"), h("p", {}, "選一個預設當起點，或自己加入效果。原始錄音不會被改動。")));
}

export function measureFacts() {
  const m = S.p.measurement, db = (v) => (v == null ? "無訊號" : v + " dBFS");
  if (!m) return h("p", { class: "muted" }, "尚未量測。");
  const pair = (a, b) => [h("dt", {}, a), h("dd", {}, b)];
  return h("div", { class: "stack" }, m.hints.map((t) => h("p", { class: "note-box warn" }, t)),
    h("dl", { class: "facts", style: "margin:0" }, pair("取樣率", m.sample_rate + " Hz"), pair("聲道", m.channels), pair("長度", fmt(m.duration_ms)), pair("峰值", db(m.peak_dbfs)), pair("RMS", db(m.rms_dbfs)),
      pair("響度", m.loudness == null ? "無訊號" : `${m.loudness} ${m.loudness_unit}`), pair("底噪", m.noise_floor_dbfs == null ? "未知" : db(m.noise_floor_dbfs)), pair("疑似削波", m.clipping.length + " 處")),
    m.clipping.length > 0 && h("div", { class: "positions" }, m.clipping.slice(0, 30).map((c) => btn(fmt(c.start_ms), () => S.player.seek(c.start_ms), { kind: "outline small mono" }))));
}
