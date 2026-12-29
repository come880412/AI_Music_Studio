// 交給外部模型：預覽 → 複製／下載 → 貼回 → 比對差異 → 逐項套用。全程不送出任何網路請求。
import { h, btn, icon, check, dialog, api, toast, fmt, ago } from "./ui.js";
import { S, act, render, STEP, noteText } from "./app.js";

const MEDIA = { clip: "區間 WAV", video: "區間 MP4", frames: "帶時間標籤的影格", json: "量測值 JSON" };
const STATUS = { waiting: ["等待貼回", "amber"], draft: ["有草稿", "amber"], applied: ["已套用", "green"], dismissed: ["已關閉", ""] };
const drafts = {}; // 請求 id → { text, ev, picked, stale, mode, editing }

export async function newRequest(step) {
  const p = S.p, kinds = p.kind === "mix" ? ["clip", "json"] : p.source.has_video && !p.settings.ignore_video ? ["clip", "video", "frames"] : ["clip"];
  let pv = await api(`/projects/${p.id}/requests/preview`, "POST", { step });
  const box = h("textarea", { class: "prompt", rows: 16, "aria-label": "Prompt", value: pv.prompt });
  const warn = h("div");
  const picked = new Set(pv.media);
  const refresh = async () => {
    const edited = box.value !== pv.prompt;
    const next = await api(`/projects/${p.id}/requests/preview`, "POST", { step, media: [...picked] });
    // 使用者已改過 Prompt 時不覆蓋文字，只更新要附的檔案
    if (edited) pv = { ...pv, media: next.media };
    else { pv = next; box.value = pv.prompt; }
    showWarn();
  };
  const showWarn = () => warn.replaceChildren(...(pv.unknown_variables.length ? [h("p", { class: "note-box warn" }, `這些變數不在可用清單，會原樣保留：${pv.unknown_variables.join("、")}`)] : []));
  showWarn();
  const done = await dialog({
    title: `交給「${pv.profile}」：${STEP[step]}`, label: "建立接力",
    body: [
      h("p", { class: "muted" }, `範圍 ${fmt(pv.start_ms)} 到 ${fmt(pv.end_ms)}（${((pv.end_ms - pv.start_ms) / 1000).toFixed(1)} 秒）。只會準備這一段，不含原始檔名與路徑，也不會自動上傳。`),
      h("div", { class: "row wrap" }, h("span", { class: "label" }, "要準備的檔案"),
        kinds.map((k) => check(MEDIA[k], picked.has(k), (v) => { v ? picked.add(k) : picked.delete(k); refresh(); }))),
      warn, h("div", { class: "field" }, h("span", {}, "實際會交出去的 Prompt，可直接修改"), box),
      h("p", { class: "fine muted" }, `請保留 request_id（${pv.request_id}），貼回時用來核對。`)],
    submit: () => act(api(`/projects/${p.id}/requests`, "POST", { ...pv, prompt: box.value })),
  });
  if (done) { S.view = "handoff"; S.reqId = pv.request_id; render(); }
}

export function handoffView() {
  const p = S.p, reqs = [...p.requests].reverse();
  const steps = S.meta.steps[p.kind].filter((s) => S.meta.external_steps.includes(s));
  const start = h("div", { class: "stack", style: "gap:4px" }, steps.map((s) => btn(STEP[s], () => newRequest(s).catch((e) => toast(e.message, true)), { ic: "plus", kind: "outline small nav" })));
  if (!reqs.length)
    return h("div", { class: "empty" }, h("b", {}, "還沒有交給外部模型的片段"),
      h("p", {}, "選好範圍後按下面的項目。你會拿到 Prompt 和該區間的檔案，自己貼到想用的工具，再把結果貼回來。"), h("div", { style: "width:200px" }, start));
  const cur = reqs.find((r) => r.id === S.reqId) || reqs[0];
  return h("div", { class: "handoff" },
    h("div", { class: "stack" }, h("div", {}, reqs.map((r) =>
      h("button", { type: "button", class: "req", "aria-current": String(r === cur), onclick: () => { S.reqId = r.id; render(); } },
        h("span", { class: "row" }, h("b", { class: "grow" }, STEP[r.step]), h("span", { class: `badge ${STATUS[r.status][1]}` }, STATUS[r.status][0])),
        h("small", {}, `${r.profile}，${fmt(r.start_ms)} 起`), h("small", {}, ago(r.created_at))))),
      h("div", { class: "label" }, "新增接力"), start), detail(cur));
}

async function evaluate(r) {
  const d = drafts[r.id];
  d.ev = await api(`/projects/${S.p.id}/requests/${r.id}/evaluate`, "POST", { text: d.text });
  d.picked = new Set(d.ev.items.filter((i) => i.status === "ok" && i.action !== "unchanged").map((i) => i.index));
  d.stale = false;
  render();
}

function detail(r) {
  const p = S.p, d = (drafts[r.id] ||= { text: r.draft_text, picked: new Set(), mode: "replace" });
  if (d.text && !d.ev && !d.asked) { d.asked = true; evaluate(r).catch(() => {}); }
  const file = (k) => h("a", { class: "btn outline small", href: `/api/projects/${p.id}/requests/${r.id}/files/${k}`, download: "" }, icon("out"), MEDIA[k]);
  const area = h("textarea", {
    class: "prompt", rows: 8, value: d.text, "data-key": "reply-" + r.id, placeholder: "把模型的回覆整段貼在這裡。JSON 外面包著 ``` 也可以。",
    oninput: (e) => { d.text = e.target.value; }, onpaste: () => setTimeout(() => evaluate(r).catch((e) => toast(e.message, true))),
  });
  const pick = h("input", { type: "file", accept: ".json,.txt,.md", hidden: true, onchange: async (e) => {
    if (e.target.files[0]) { d.text = await e.target.files[0].text(); evaluate(r).catch((x) => toast(x.message, true)); }
  } });
  return h("div", { class: "flow" },
    h("section", {}, h("div", { class: "row" }, h("h3", { class: "grow" }, `1. 帶到 ${r.profile}`),
      r.status !== "applied" && r.status !== "dismissed" && btn("不用了", () => act(api(`/projects/${p.id}/requests/${r.id}/dismiss`, "POST")), { kind: "small" })),
      h("p", { class: "fine muted" }, `原檔 ${fmt(r.start_ms)} 到 ${fmt(r.end_ms)}，編號 ${r.id}。可以關掉程式，之後再回來貼。`),
      h("div", { class: "row wrap" },
        btn("複製 Prompt", async () => {
          try { await navigator.clipboard.writeText(r.prompt); toast("已複製 Prompt"); }
          catch { showPrompt(r); }
        }, { ic: "copy", kind: "outline small" }),
        r.media.map(file),
        btn("存到資料夾並開啟", async () => toast("已存到 " + (await api(`/projects/${p.id}/requests/${r.id}/folder`, "POST")).folder), { ic: "folder", kind: "outline small" }),
        btn("查看 Prompt", () => showPrompt(r), { kind: "small" }))),
    h("section", {}, h("h3", {}, "2. 貼回結果"), area, pick,
      h("div", { class: "row" }, btn("檢查並比對", () => evaluate(r).catch((e) => toast(e.message, true)), { kind: "outline small" }), btn("匯入檔案", () => pick.click(), { kind: "small" }))),
    d.ev && review(r, d));
}

const showPrompt = (r) => dialog({ title: "這次交出去的 Prompt", body: h("textarea", { class: "prompt", rows: 20, readonly: true, value: r.prompt, onfocus: (e) => e.target.select() }) });

function review(r, d) {
  const ev = d.ev, head = (t) => h("h3", {}, t);
  if (ev.kind === "text")
    return h("section", {}, head("3. 這是純文字"), h("p", { class: "note-box" }, "不會自動套用成音符或效果。可以存成備註，對照著手動填寫。"),
      h("div", {}, btn("存成備註", () => act(api(`/projects/${S.p.id}/requests/${r.id}/remark`, "POST", { text: d.text }), "已存成備註"), { kind: "outline small" })));
  if (ev.errors.length)
    return h("section", {}, head("3. 還不能套用"), h("div", { class: "note-box error", role: "alert" }, ev.errors.map((e) => h("p", {}, e.path && h("span", { class: "mono" }, e.path + "："), e.message))),
      h("p", { class: "fine muted" }, "內容已存成草稿，專案沒有任何改變。可以直接在上面修改後再檢查一次。"));
  const usable = ev.items.filter((i) => i.status === "ok" && i.action !== "unchanged");
  const ACTION = { add: ["新增", "green"], modify: ["修改", ""], pending: ["待確認", "amber"], unchanged: ["相同", ""] };
  const row = (it) => {
    const bad = it.status !== "ok";
    return h("tr", {},
      h("td", {}, h("input", { type: "checkbox", "aria-label": `採用第 ${it.index + 1} 項`, disabled: bad || it.action === "unchanged", checked: d.picked.has(it.index),
        onchange: (e) => { e.target.checked ? d.picked.add(it.index) : d.picked.delete(it.index); render(); } })),
      h("td", {}, bad ? h("span", { class: "badge red" }, it.status === "conflict" ? "衝突" : "錯誤") : h("span", { class: `badge ${ACTION[it.action][1]}` }, ACTION[it.action][0])),
      h("td", {}, d.editing === it.index ? editor(r, d, it) : [
        it.before && it.action !== "unchanged" && h("div", { class: "before" }, describe(it.before)),
        h("div", {}, it.after ? describe(it.after) : h("span", { class: "mono fine" }, JSON.stringify(it.raw).slice(0, 160))),
        it.after && it.after.reason && h("div", { class: "fine muted" }, it.after.reason),
        it.problems.map((q) => h("div", { class: bad ? "problem" : "fine muted" }, q.message, bad && q.path && h("span", { class: "mono" }, `（${q.path}）`)))]),
      h("td", {}, d.editing !== it.index && it.raw && typeof it.raw === "object" && btn("修改", () => { d.editing = it.index; render(); }, { kind: "small" })));
  };
  return h("section", {}, head("3. 比對差異"),
    ev.stale && h("div", { class: "note-box warn stack", style: "gap:4px" }, "建立接力之後，這段內容又改過了。下面是和目前版本的比較。",
      check("我已看過差異，仍要套用", d.stale, (v) => { d.stale = v; render(); })),
    ev.warnings.map((w) => h("p", { class: "note-box" }, "模型提醒：" + w)),
    ev.items.length ? h("table", { class: "diff" }, h("tbody", {}, ev.items.map(row))) : h("p", { class: "muted" }, "回覆裡沒有任何項目。"),
    h("div", { class: "row wrap" },
      btn(`套用 ${d.picked.size} 項`, async () => {
        const got = await act(api(`/projects/${S.p.id}/requests/${r.id}/apply`, "POST", { text: d.text, accept: [...d.picked], confirm_stale: d.stale, mode: d.mode }));
        if (!got) return;
        toast(`已套用 ${got.applied} 項，可以復原`);
        d.ev = null; d.asked = true;
        S.view = S.p.kind === "mix" ? "mix" : "score";
        render();
      }, { kind: "primary", disabled: !d.picked.size || (ev.stale && !d.stale) }),
      r.task === "mix" && usable.length > 0 && check("接在目前效果後面（不勾選則取代）", d.mode === "append", (v) => { d.mode = v ? "append" : "replace"; }),
      h("span", { class: "fine muted" }, "沒勾選的項目會忽略")));
}

function describe(o) {
  if (o.type) {
    const spec = S.meta.effects[o.type];
    const parts = Object.entries(spec.params).map(([k, q]) => `${q.label} ${o[k]} ${q.unit}`.trim());
    return `${spec.label}：${parts.join("，")}${o.start_ms != null ? `，只在 ${fmt(o.start_ms)} 到 ${fmt(o.end_ms)}` : ""}${o.enabled ? "" : "（關閉）"}`;
  }
  return `${fmt(o.start_ms)} 到 ${fmt(o.end_ms)}　${noteText(o)}`;
}

/** 直接修改回覆裡的一項。改的是草稿文字本身，之後仍走同一套驗證。 */
function editor(r, d, it) {
  const keys = Object.keys(it.raw).filter((k) => k !== "id" && (it.raw[k] === null || typeof it.raw[k] !== "object"));
  const next = { ...it.raw };
  return h("div", { class: "stack", style: "gap:8px" },
    h("div", { class: "row wrap" }, keys.map((k) => h("label", { class: "field" }, h("span", { class: "mono" }, k),
      h("input", { type: "text", value: it.raw[k] ?? "", onchange: (e) => {
        const v = e.target.value.trim();
        next[k] = v === "" ? null : v === "true" ? true : v === "false" ? false : typeof it.raw[k] !== "string" && !isNaN(v) ? +v : v;
      } })))),
    h("div", { class: "row" }, btn("更新草稿", () => {
      const fenced = d.text.match(/```[\w-]*\s*\n([\s\S]*?)```/);
      const doc = JSON.parse((fenced ? fenced[1] : d.text).trim());
      (doc.notes || doc.effects)[it.index] = next;
      d.text = JSON.stringify(doc, null, 1);
      d.editing = null;
      evaluate(r).catch((e) => toast(e.message, true));
    }, { kind: "outline small" }), btn("取消", () => { d.editing = null; render(); }, { kind: "small" })));
}
