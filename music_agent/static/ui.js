// 小型 DOM 工具。沒有框架、沒有建置步驟。
const ICONS = {
  tab: "M3 6h18M3 12h18M3 18h18M8 9v6M15 4v5",
  wave: "M3 12h2l2-6 3 13 3-16 3 13 2-4h3",
  folder: "M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z",
  play: "M7 4.5v15l12-7.5z", pause: "M8 5v14M16 5v14", undo: "M9 14 4 9l5-5M4 9h10a6 6 0 0 1 0 12h-3",
  lock: "M6 11h12v9H6zM8.5 11V7.5a3.5 3.5 0 0 1 7 0V11", unlock: "M6 11h12v9H6zM8.5 11V7.5a3.5 3.5 0 0 1 6.8-1",
  trash: "M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13", gear: "M4 7h9M17 7h3M4 17h3M11 17h9M15 4.500v5M9 14.500v5",
  up: "m6 15 6-6 6 6", down: "m6 9 6 6 6-6", plus: "M12 5v14M5 12h14", loop: "M17 2l4 4-4 4M3 11V9a3 3 0 0 1 3-3h15M7 22l-4-4 4-4M21 13v2a3 3 0 0 1-3 3H3",
  panel: "M4 5h16v14H4zM15 5v14", theme: "M12 3a9 9 0 1 0 9 9 7 7 0 0 1-9-9z", copy: "M9 9h11v11H9zM5 15H4V4h11v1", out: "M12 3v12M7 10l5 5 5-5M4 20h16",
  send: "M4 12h15M13 6l6 6-6 6", home: "M4 11l8-7 8 7v9h-5v-6H9v6H4z",
};

export function icon(name) {
  const s = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  s.setAttribute("viewBox", "0 0 24 24");
  s.setAttribute("class", "ico");
  s.setAttribute("aria-hidden", "true");
  const p = document.createElementNS(s.namespaceURI, "path");
  p.setAttribute("d", ICONS[name]);
  s.append(p);
  return s;
}

export function h(tag, attrs, ...kids) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k.startsWith("on")) n.addEventListener(k.slice(2), v);
    else if (k === "class") n.className = v;
    else if (["value", "checked", "disabled", "selected", "indeterminate"].includes(k)) n[k] = v;
    else if (k === "style") n.style.cssText = v;
    else n.setAttribute(k, v === true ? "" : v);
  }
  n.append(...kids.flat(9).filter((c) => c != null && c !== false));
  // select 的值要等 option 加進去才有效
  if (tag === "select" && attrs && attrs.value != null) n.value = attrs.value;
  return n;
}

/** 換掉區域內容，並保留捲動位置與正在輸入的欄位。欄位以 data-key 辨識。 */
export function mount(root, ...nodes) {
  const active = document.activeElement;
  const key = root.contains(active) && active.dataset.key;
  const typed = key && active.dataset.dirty ? active.value : null;
  const scrolls = [...root.querySelectorAll("[data-scroll]")].map((e) => [e.dataset.scroll, e.scrollTop]);
  root.replaceChildren(...nodes.flat(9).filter(Boolean));
  for (const [k, top] of scrolls) {
    const e = root.querySelector(`[data-scroll="${k}"]`);
    if (e) e.scrollTop = top;
  }
  if (key) {
    const e = root.querySelector(`[data-key="${CSS.escape(key)}"]`);
    if (e) {
      if (typed != null) { e.value = typed; e.dataset.dirty = "1"; }
      e.focus({ preventScroll: true });
    }
  }
}
addEventListener("input", (e) => { if (e.target.dataset) e.target.dataset.dirty = "1"; }, true);
addEventListener("change", (e) => { if (e.target.dataset) delete e.target.dataset.dirty; }, true);

export const btn = (label, onclick, opts = {}) => {
  const { ic, kind = "", ...rest } = opts;
  return h("button", { type: "button", class: `btn ${kind}`, onclick, ...rest }, ic && icon(ic), label);
};
export const iconBtn = (name, label, onclick, opts = {}) => {
  const { kind = "", ...rest } = opts;
  return h("button", { type: "button", class: `btn icon ${kind}`, title: label, "aria-label": label, onclick, ...rest }, icon(name));
};
export const field = (label, control, hint) => h("label", { class: "field" }, h("span", {}, label), control, hint && h("span", { class: "fine" }, hint));
export const check = (label, checked, onchange, opts = {}) =>
  h("label", { class: "check" }, h("input", { type: "checkbox", checked, onchange: (e) => onchange(e.target.checked), ...opts }), label);
export const seg = (items, value, onpick, label) =>
  h("div", { class: "seg", role: "group", "aria-label": label },
    items.map(([v, text]) => h("button", { type: "button", "aria-pressed": String(v === value), onclick: () => onpick(v) }, text)));

export function toast(message, error) {
  const n = h("div", { class: "toast" + (error ? " error" : "") }, message);
  document.getElementById("toasts").append(n);
  setTimeout(() => n.remove(), error ? 9000 : 3200);
}

/** 對話框。submit 回傳 false 或拋出例外時保持開啟，輸入內容不會遺失。 */
export function dialog({ title, body, submit, label = "確定", cancel = "取消", narrow }) {
  return new Promise((resolve) => {
    const ok = submit && h("button", { class: "btn primary" }, label);
    const d = h("dialog", { class: narrow ? "narrow" : "", "aria-label": title },
      h("form", { method: "dialog", onsubmit: async (e) => {
        e.preventDefault();
        if (!submit) return d.close();
        ok.disabled = true;
        try {
          const r = await submit();
          if (r !== false) { d.result = r === undefined ? true : r; d.close(); }
        } catch (err) { toast(err.message, true); }
        ok.disabled = false;
      } },
      h("header", {}, h("h2", {}, title)), h("div", { class: "body stack" }, body),
      h("footer", {}, btn(submit ? cancel : "關閉", () => d.close()), ok)));
    d.addEventListener("close", () => { d.remove(); resolve(d.result); });
    document.body.append(d);
    d.showModal();
  });
}
export const confirmBox = (title, text, label) => dialog({ title, body: h("p", {}, text), label, submit: () => true, narrow: true });

export async function api(path, method = "GET", body) {
  const init = { method };
  if (body instanceof FormData) init.body = body;
  else if (body !== undefined) { init.body = JSON.stringify(body); init.headers = { "Content-Type": "application/json" }; }
  let r;
  try { r = await fetch("/api" + path, init); }
  catch { throw new Error("連不到本機服務。請重新啟動 Music Agent，已儲存的內容不會遺失。"); }
  const data = await r.json().catch(() => ({}));
  if (!r.ok) {
    const lines = Array.isArray(data.details) ? data.details.map((d) => (d.path ? `${d.path}：` : "") + (d.message || d)) : [];
    const err = new Error((lines.length === 1 && lines[0].endsWith(data.error) ? lines : [data.error || `操作失敗（${r.status}）`, ...lines.slice(0, 4)]).join("\n"));
    err.code = data.details && data.details.code;
    throw err;
  }
  return data;
}

export const fmt = (ms) => {
  const t = Math.round(Math.max(0, ms));
  return `${Math.floor(t / 60000)}:${String(Math.floor(t / 1000) % 60).padStart(2, "0")}.${String(t % 1000).padStart(3, "0")}`;
};
/** 接受「1:02.5」或「62.5」，回傳毫秒。 */
export const parseTime = (s) => {
  const m = String(s).trim().match(/^(?:(\d+):)?(\d+(?:\.\d+)?)$/);
  return m ? Math.round(((+m[1] || 0) * 60 + +m[2]) * 1000) : null;
};
export const ago = (iso) => {
  const m = (Date.now() - new Date(iso)) / 60000;
  return m < 1 ? "剛剛" : m < 60 ? `${m | 0} 分` : m < 1440 ? `${(m / 60) | 0} 小時` : `${(m / 1440) | 0} 天`;
};
