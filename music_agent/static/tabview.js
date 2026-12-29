/* 六線譜繪製。App 與離線匯出的 HTML 共用同一份，不依賴任何外部資源。 */
(function () {
  "use strict";
  const NS = "http://www.w3.org/2000/svg";
  const NAMES = ["C", "C♯", "D", "D♯", "E", "F", "F♯", "G", "G♯", "A", "A♯", "B"];
  const M = { left: 34, right: 14, top: 30, gap: 17, lane: 26 };
  const ROW_H = M.top + M.gap * 5 + M.lane + 12;
  const MARK = { hammer_on: "h", pull_off: "p", slide: "/", bend: "b", vibrato: "~", palm_mute: "PM" };

  const noteName = (m) => (m == null ? "?" : NAMES[m % 12] + (Math.floor(m / 12) - 1));
  const clock = (ms) => {
    const s = Math.max(0, ms) / 1000;
    return Math.floor(s / 60) + ":" + (s % 60).toFixed(1).padStart(4, "0");
  };

  function el(tag, attrs, parent) {
    const n = document.createElementNS(NS, tag);
    for (const k in attrs) if (attrs[k] != null) n.setAttribute(k, attrs[k]);
    if (parent) parent.appendChild(n);
    return n;
  }

  function create(container, cb) {
    cb = cb || {};
    let d = null, width = 0, rows = [], drag = null, lastKey = "";
    const ro = new ResizeObserver(() => {
      if (d && Math.abs(container.clientWidth - width) > 4) draw();
    });
    ro.observe(container);

    const yOf = (string) => M.top + (string - 1) * M.gap;

    function draw() {
      width = container.clientWidth;
      if (!width || !d) return;
      const inner = width - M.left - M.right;
      const span = d.secPerRow * 1000;
      const count = Math.max(1, Math.ceil((d.endMs - d.startMs) / span));
      container.replaceChildren();
      rows = [];
      const byString = {};
      const sorted = [...d.notes].sort((a, b) => a.start_ms - b.start_ms);
      for (const n of sorted) if (n.string) (byString[n.string] = byString[n.string] || []).push(n);
      const cut = new Map(); // 同一弦的下一個音會自然切斷前一個音
      for (const s in byString)
        byString[s].forEach((n, i) => {
          const next = byString[s].slice(i + 1).find((m) => m.start_ms > n.start_ms);
          cut.set(n.id, next ? Math.min(n.end_ms, next.start_ms) : n.end_ms);
        });

      for (let r = 0; r < count; r++) {
        const from = d.startMs + r * span, to = Math.min(from + span, d.endMs);
        const px = inner / span;
        const svg = el("svg", { width, height: ROW_H, class: "tab-row", role: "group", "aria-label": "六線譜 " + clock(from) }, null);
        container.appendChild(svg);
        const x = (ms) => M.left + (ms - from) * px;
        const row = { svg, from, to, x, px };
        const right = x(to);

        for (const k of d.locks || []) band(svg, x, k, from, to, "tab-lock");
        if (d.selection) band(svg, x, d.selection, from, to, "tab-sel");
        grid(svg, x, from, to, right);
        for (let s = 1; s <= 6; s++) {
          // 線寬對應真實弦的粗細
          el("line", { x1: M.left, x2: right, y1: yOf(s), y2: yOf(s), class: "tab-string", "stroke-width": 0.7 + s * 0.22 }, svg);
          const open = d.settings.tuning[6 - s] + d.settings.capo;
          el("text", { x: M.left - 9, y: yOf(s) + 4, class: "tab-open" }, svg).textContent = noteName(open).replace(/-?\d/, "");
        }
        el("text", { x: M.left, y: 12, class: "tab-time" }, svg).textContent = clock(from);
        for (const h of d.hints || [])
          if (h.start_ms < to && h.end_ms > from) {
            const a = x(Math.max(h.start_ms, from)), b = x(Math.min(h.end_ms, to));
            el("path", { d: `M${a} 22v-5H${b}v5`, class: "tab-hint" }, svg);
            el("text", { x: (a + b) / 2, y: 13, class: "tab-hint-text" }, svg).textContent = "約第 " + h.fret + " 格";
          }
        for (const n of sorted) {
          const stop = cut.get(n.id) || n.end_ms;
          if (n.start_ms >= to || stop <= from) continue;
          note(row, n, stop);
        }
        row.head = el("line", { y1: 18, y2: yOf(6) + 14, class: "tab-head", visibility: "hidden" }, svg);
        svg.addEventListener("pointerdown", (e) => background(e, row));
        svg.addEventListener("dblclick", (e) => {
          if (!cb.onAdd || e.target.closest(".tab-note")) return;
          const p = local(e, svg);
          const s = Math.min(6, Math.max(1, Math.round((p.y - M.top) / M.gap) + 1));
          cb.onAdd(Math.round(from + (p.x - M.left) / px), s);
        });
        rows.push(row);
      }
      if (d.time != null) setTime(d.time);
    }

    function band(svg, x, range, from, to, cls) {
      const a = Math.max(range.start_ms, from), b = Math.min(range.end_ms, to);
      if (b > a) el("rect", { x: x(a), y: 18, width: x(b) - x(a), height: M.gap * 5 + 26, class: cls }, svg);
    }

    function grid(svg, x, from, to, right) {
      const { bpm, time_signature, beat_offset_ms } = d.settings;
      const top = yOf(1), bottom = yOf(6);
      if (bpm) {
        const beat = 60000 / bpm, per = time_signature ? +time_signature.split("/")[0] : 4;
        for (let k = Math.ceil((from - beat_offset_ms) / beat); ; k++) {
          const t = beat_offset_ms + k * beat;
          if (t >= to) break;
          const bar = ((k % per) + per) % per === 0;
          el("line", { x1: x(t), x2: x(t), y1: top, y2: bottom, class: bar ? "tab-bar" : "tab-beat" }, svg);
          if (bar && k >= 0) el("text", { x: x(t) + 3, y: top - 6, class: "tab-barno" }, svg).textContent = k / per + 1;
        }
      } else {
        // 沒有可靠拍點：只標秒，不暗示小節
        for (let t = Math.ceil(from / 1000) * 1000; t < to; t += 1000)
          el("line", { x1: x(t), x2: x(t), y1: bottom + 5, y2: bottom + 9, class: "tab-sec" }, svg);
      }
      el("line", { x1: M.left, x2: M.left, y1: top, y2: bottom, class: "tab-bar" }, svg);
      el("line", { x1: right, x2: right, y1: top, y2: bottom, class: "tab-bar" }, svg);
    }

    function note(row, n, stop) {
      const placed = n.string != null && n.fret != null;
      const y = placed ? yOf(n.string) : yOf(6) + M.lane;
      const begins = n.start_ms >= row.from;
      const x0 = begins ? row.x(n.start_ms) : M.left, x1 = row.x(Math.min(stop, row.to));
      const issue = (d.issues || {})[n.id];
      const cls = ["tab-note"];
      if (n.id === d.selectedId) cls.push("is-selected");
      if (n.locked) cls.push("is-locked");
      if (issue) cls.push("is-" + issue);
      if (!placed) cls.push("is-loose");
      const g = el("g", { class: cls.join(" "), "data-id": n.id, tabindex: begins && cb.onSelect ? 0 : null, role: cb.onSelect ? "button" : null }, row.svg);
      let label = placed ? String(n.fret) : noteName(n.midi);
      if (placed && n.technique === "harmonic") label = "<" + n.fret + ">";
      if (placed && n.technique === "dead") label = "×";
      g.setAttribute("aria-label", placed ? `第 ${n.string} 弦第 ${n.fret} 格，${noteName(n.midi)}，${clock(n.start_ms)}` : `未排指法 ${noteName(n.midi)}，${clock(n.start_ms)}`);
      const w = label.length * 7.4 + 6;
      if (x1 - x0 > w) el("line", { x1: begins ? x0 + w - 2 : x0, x2: x1, y1: y, y2: y, class: "tab-sustain" }, g);
      if (!begins) return;
      el("rect", { x: x0 - 3, y: y - 8.5, width: w, height: 17, rx: 4, class: "tab-chip" }, g);
      el("text", { x: x0 + w / 2 - 3, y: y + 4.5, class: "tab-fret" }, g).textContent = label;
      if (n.technique && MARK[n.technique]) el("text", { x: x0 + w / 2 - 3, y: y - 10, class: "tab-tech" }, g).textContent = MARK[n.technique];
      if (cb.onSelect) {
        g.addEventListener("keydown", (e) => {
          if (e.key === "Enter") cb.onSelect(n.id);
        });
        g.addEventListener("pointerdown", (e) => grab(e, row, n, g, "move"));
      }
      if (cb.onChange && !n.locked && n.id === d.selectedId && stop <= row.to) {
        const handle = el("rect", { x: Math.max(x1 - 4, x0 + w), y: y - 8, width: 8, height: 16, class: "tab-handle" }, g);
        handle.addEventListener("pointerdown", (e) => grab(e, row, n, g, "end"));
      }
    }

    const local = (e, svg) => {
      const b = svg.getBoundingClientRect();
      return { x: e.clientX - b.left, y: e.clientY - b.top };
    };

    function grab(e, row, n, g, mode) {
      if (e.button) return;
      e.stopPropagation();
      e.preventDefault();
      drag = { x: e.clientX, moved: false };
      const move = (ev) => {
        const dx = ev.clientX - drag.x;
        if (!drag.moved && Math.abs(dx) < 4) return;
        if (n.locked || !cb.onChange) return;
        drag.moved = true;
        const ms = Math.round(dx / row.px);
        if (mode === "move") g.setAttribute("transform", `translate(${dx} 0)`);
        cb.onDrag && cb.onDrag(mode === "move" ? n.start_ms + ms : n.end_ms + ms);
        drag.ms = ms;
      };
      const up = () => {
        removeEventListener("pointermove", move);
        removeEventListener("pointerup", up);
        const { moved, ms } = drag;
        drag = null;
        if (!moved) return cb.onSelect && cb.onSelect(n.id);
        if (mode === "move") {
          const start = Math.max(0, n.start_ms + ms);
          cb.onChange(n.id, { start_ms: start, end_ms: start + n.end_ms - n.start_ms });
        } else cb.onChange(n.id, { end_ms: Math.max(n.start_ms + 20, n.end_ms + ms) });
      };
      addEventListener("pointermove", move);
      addEventListener("pointerup", up);
    }

    function background(e, row) {
      if (e.button || !cb.onSeek) return;
      const p = local(e, row.svg);
      if (p.x < M.left) return;
      cb.onSeek(Math.min(row.to - 1, Math.max(row.from, row.from + (p.x - M.left) / row.px)));
    }

    function setTime(ms, follow) {
      if (!d) return;
      d.time = ms;
      let key = "";
      rows.forEach((r, i) => {
        const on = ms >= r.from && ms < r.to;
        r.head.setAttribute("visibility", on ? "visible" : "hidden");
        if (on) {
          r.head.setAttribute("x1", r.x(ms));
          r.head.setAttribute("x2", r.x(ms));
          key = "r" + i;
          if (follow && key !== lastKey) r.svg.scrollIntoView({ block: "nearest" });
        }
      });
      lastKey = key;
      for (const g of container.querySelectorAll(".tab-note")) {
        const n = d.index.get(g.dataset.id);
        g.classList.toggle("is-sounding", !!n && ms >= n.start_ms && ms < n.end_ms);
      }
    }

    return {
      update(data) {
        d = { time: d && d.time, ...data, index: new Map(data.notes.map((n) => [n.id, n])) };
        draw();
      },
      setTime,
      destroy: () => ro.disconnect(),
    };
  }

  window.TabView = { create, noteName, clock };
})();
