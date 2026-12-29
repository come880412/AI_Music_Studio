// 播放器：聲音永遠以解碼後的 WAV 為準，影片靜音跟隨，因此影像偏移只影響畫面。
import { h, iconBtn, icon, seg, fmt, parseTime, check } from "./ui.js";

export class Player {
  constructor(root, cb) {
    Object.assign(this, { root, cb, time: 0, loop: false, a: null, b: null, rate: 1, peaks: [], alive: true });
    this.audio = new Audio();
    this.audio.preload = "auto";
    this.audio.preservesPitch = true;
    this.audio.onerror = () => this.cb.onError && this.cb.onError();
    this.frame = () => {
      if (!this.alive) return;
      this.tick();
      requestAnimationFrame(this.frame);
    };
    requestAnimationFrame(this.frame);
    new ResizeObserver(() => this.draw()).observe(root);
  }

  get playing() { return !this.audio.paused; }

  load(p, peaks) {
    const src = `/api/projects/${p.id}/audio?v=${p.source.sha256.slice(0, 8)}_${p.source.audio_stream}`;
    if (this.src !== src) {
      this.src = src;
      this.audio.src = src;
      this.audio.playbackRate = this.rate;
    }
    this.peaks = peaks;
    this.build(p);
  }

  build(p) {
    this.p = p;
    this.audio.playbackRate = this.rate;
    const showVideo = p.source.has_video && !p.settings.ignore_video;
    if (showVideo && !this.video) this.video = h("video", { muted: true, playsinline: true, preload: "auto", src: `/api/projects/${p.id}/video` });
    if (this.video) this.video.muted = true;
    this.canvas = h("canvas");
    this.sel = h("div", { class: "sel" });
    this.now = h("div", { class: "now" });
    this.ab = h("div", { class: "ab" });
    this.edges = ["start", "end"].map((k) => h("div", { class: "edge", title: k === "start" ? "拖曳調整起點" : "拖曳調整終點", onpointerdown: (e) => this.drag(e, k) }));
    this.wave = h("div", { class: "wave", onpointerdown: (e) => this.drag(e, "new"), title: "點一下跳到該處，拖曳可重新選段" },
      this.canvas, this.sel, this.ab, this.now, this.edges);
    this.playBtn = h("button", { type: "button", class: "btn primary icon", "aria-label": "播放或暫停", title: "播放／暫停（空白鍵）", onclick: () => this.toggle() }, icon(this.playing ? "pause" : "play"));
    this.clock = h("span", { class: "time" }, fmt(this.time));
    const t = (key, label) => h("input", {
      type: "text", class: "mono t", "aria-label": label, title: `${label}，格式 分:秒.毫秒`, value: fmt(p.selection[key]), "data-key": "sel-" + key,
      onchange: (e) => {
        const ms = parseTime(e.target.value), next = { ...p.selection, [key]: ms };
        const bad = ms == null || next.start_ms >= next.end_ms || next.end_ms > p.source.duration_ms;
        e.target.setAttribute("aria-invalid", bad);
        if (!bad) this.cb.onSelection(next);
      },
    });
    const point = (k, label) => h("button", { type: "button", class: "btn small", title: `把目前位置設為 ${label} 點`, onclick: () => this.setPoint(k) }, label);
    this.root.className = "player" + (showVideo ? " with-video" : "");
    this.root.replaceChildren(...[showVideo && this.video, h("div", { class: "stack", style: "gap:8px" }, this.wave,
      h("div", { class: "row wrap transport", style: "row-gap:4px" }, this.playBtn, this.clock,
        seg([[0.5, "0.5×"], [0.75, "0.75×"], [1, "1×"]], this.rate, (r) => { this.rate = r; this.build(this.p); }, "播放速度"),
        check("循環", this.loop, (v) => { this.loop = v; this.draw(); }), point("a", "A"), point("b", "B"),
        (this.a != null || this.b != null) && h("button", { type: "button", class: "btn small", onclick: () => { this.a = this.b = null; this.build(this.p); } }, "清除 A/B"),
        h("span", { class: "row range" }, h("span", { class: "fine muted" }, "選段"), t("start_ms", "起點"), h("span", { class: "muted" }, "到"), t("end_ms", "終點"))))].filter(Boolean));
    this.draw();
  }

  range() {
    const s = this.p.selection;
    const a = this.a ?? s.start_ms, b = this.b ?? s.end_ms;
    return a < b ? [a, b] : [s.start_ms, s.end_ms];
  }
  setPoint(k) { this[k] = Math.round(this.time); this.loop = true; this.build(this.p); }

  toggle() {
    if (this.playing) return this.audio.pause();
    const [a, b] = this.range();
    if (this.loop && (this.time < a || this.time >= b)) this.seek(a);
    else if (this.time >= this.p.source.duration_ms - 30) this.seek(a);
    this.audio.play().catch(() => {});
  }
  seek(ms) {
    this.time = Math.min(Math.max(0, ms), this.p.source.duration_ms);
    this.audio.currentTime = this.time / 1000;
  }

  tick() {
    if (!this.p) return;
    if (this.playing) this.time = this.audio.currentTime * 1000;
    if (this.playing && this.loop) {
      const [a, b] = this.range();
      if (this.time >= b) this.seek(a);
    }
    if (this.shown !== this.playing) {
      this.shown = this.playing;
      this.playBtn.replaceChildren(icon(this.playing ? "pause" : "play"));
    }
    if (this.video && this.video.isConnected && this.video.readyState >= 1) {
      const want = Math.max(0, (this.time + this.p.settings.video_offset_ms) / 1000), v = this.video;
      if (this.playing && v.paused) v.play().catch(() => {});
      if (!this.playing && !v.paused) v.pause();
      v.playbackRate = this.rate;
      if (!v.seeking && Math.abs(v.currentTime - want) > (this.playing ? 0.12 : 0.02)) v.currentTime = want;
    }
    if (this.time !== this.drawn) {
      this.drawn = this.time;
      this.clock.textContent = fmt(this.time);
      this.now.style.left = this.pct(this.time);
      this.cb.onTime(this.time, this.playing);
    }
  }

  pct(ms) { return (ms / this.p.source.duration_ms) * 100 + "%"; }

  draw() {
    if (!this.p || !this.canvas) return;
    const s = this.live || this.p.selection;
    this.sel.style.left = this.pct(s.start_ms);
    this.sel.style.width = this.pct(s.end_ms - s.start_ms);
    this.edges[0].style.left = this.pct(s.start_ms);
    this.edges[1].style.left = this.pct(s.end_ms);
    this.now.style.left = this.pct(this.time);
    const [a, b] = this.range();
    this.ab.hidden = !this.loop;
    this.ab.style.left = this.pct(a);
    this.ab.style.width = this.pct(b - a);
    const w = this.canvas.clientWidth, H = this.canvas.clientHeight, r = devicePixelRatio || 1;
    if (!w) return;
    this.canvas.width = w * r;
    this.canvas.height = H * r;
    const g = this.canvas.getContext("2d");
    g.scale(r, r);
    g.fillStyle = getComputedStyle(this.root).getPropertyValue("--wave");
    const top = Math.max(0.05, ...this.peaks);
    for (let x = 0; x < w; x += 2) {
      const i = Math.floor((x / w) * this.peaks.length), j = Math.max(i + 1, Math.floor(((x + 2) / w) * this.peaks.length));
      const v = Math.max(0, ...this.peaks.slice(i, j)) / top, y = Math.max(1, v * (H - 10));
      g.fillRect(x, (H - y) / 2, 1.3, y);
    }
  }

  drag(e, mode) {
    if (e.button) return;
    e.stopPropagation();
    e.preventDefault();
    const box = this.wave.getBoundingClientRect(), total = this.p.source.duration_ms;
    const at = (ev) => Math.round(Math.min(1, Math.max(0, (ev.clientX - box.left) / box.width)) * total);
    const from = at(e), x0 = e.clientX, s = this.p.selection;
    let moved = false;
    const move = (ev) => {
      if (!moved && Math.abs(ev.clientX - x0) < 4) return;
      moved = true;
      const t = at(ev);
      if (mode === "new") this.live = { start_ms: Math.min(from, t), end_ms: Math.max(from, t) };
      else if (mode === "start") this.live = { start_ms: Math.min(t, s.end_ms - 100), end_ms: s.end_ms };
      else this.live = { start_ms: s.start_ms, end_ms: Math.max(t, s.start_ms + 100) };
      this.draw();
    };
    const up = () => {
      removeEventListener("pointermove", move);
      removeEventListener("pointerup", up);
      const next = this.live;
      this.live = null;
      if (!moved) this.seek(from);
      else if (next && next.end_ms - next.start_ms >= 100) this.cb.onSelection(next);
      this.draw();
    };
    addEventListener("pointermove", move);
    addEventListener("pointerup", up);
  }

  destroy() {
    this.alive = false;
    this.audio.pause();
    this.audio.removeAttribute("src");
    if (this.video) this.video.removeAttribute("src");
  }
}
