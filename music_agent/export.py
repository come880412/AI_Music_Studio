"""輸出：專案 JSON、離線 HTML 六線譜 ZIP、MIDI、處理後 WAV。每次都產生新版本，不覆寫。"""

from __future__ import annotations

import html
import io
import json
import shutil
import zipfile
from pathlib import Path
from typing import Any

import mido
import numpy as np
import soundfile as sf

from . import dsp, media
from .models import ExportRecord, Note, Project, StepState
from .storage import Rejected, digest, safe_name, write_atomic
from .workflow import Workflow

STATIC = Path(__file__).parent / "static"
FORMATS = {"tab": {"json", "html", "midi"}, "mix": {"json", "wav"}}
SUBTYPES = {"same", "PCM_16", "PCM_24", "FLOAT"}


def export(wf: Workflow, pid: str, body: dict[str, Any]) -> tuple[Project, ExportRecord]:
    fmt = body.get("format")
    p = wf.store.load(pid)
    if fmt not in FORMATS[p.kind]:
        raise Rejected("這種專案不支援此輸出格式")
    with wf.store.lock(pid):
        p = wf.store.load(pid)
        version = max((e.version for e in p.exports), default=0) + 1
        stem = f"{safe_name(body.get('filename') or p.name)}_v{version:03d}"
        folder = wf.store.exports(pid)
        summary: dict[str, Any]
        if fmt == "json":
            name = f"{stem}.json"
            write_atomic(folder / name, project_json(p))
            summary = {"notes": len(p.notes)}
        elif fmt == "midi":
            name = f"{stem}.mid"
            notes = select_notes(p, body)
            origin = p.selection.start_ms if body.get("from_selection_start") else 0
            write_atomic(folder / name, midi_bytes(notes, p, origin))
            summary = {"notes": len(notes), "origin_ms": origin}
        elif fmt == "html":
            name = f"{stem}.zip"
            notes = select_notes(p, body)
            write_atomic(folder / name, html_zip(wf, p, notes, stem))
            summary = {"notes": len(notes)}
        else:
            name = f"{stem}.wav"
            summary = export_wav(wf, p, folder / name, body.get("subtype", "same"))
            chain = {
                "schema_version": 1, "task": "mix", "source_sha256": p.source.sha256,
                "effects": [e.model_dump(mode="json", exclude={"id"}) for e in p.effects], **summary,
            }
            write_atomic(folder / f"{stem}_effects.json", json.dumps(chain, ensure_ascii=False, indent=1))
        record = ExportRecord(version=version, format=fmt, filename=name, revision=p.revision, summary=summary)

        def fn(q: Project) -> None:
            q.exports.append(record)
            q.steps["export"] = StepState(status="done", source="本機", message=f"已輸出 {name}")

        return wf.store.mutate(pid, "", fn, undoable=False)[0], record


def select_notes(p: Project, body: dict[str, Any]) -> list[Note]:
    """依選段與「是否含未確認事項」篩選。沒有音高的項目不會輸出成音符。"""
    sel = p.selection
    notes = [n for n in p.notes if n.midi is not None]
    if body.get("scope", "selection") == "selection":
        notes = [n for n in notes if sel.start_ms <= n.start_ms < sel.end_ms]
    if not body.get("include_unconfirmed", True):
        notes = [n for n in notes if not n.review]
    if not notes:
        raise Rejected("這個範圍沒有可以輸出的音符")
    return notes


def project_json(p: Project) -> str:
    data = p.model_dump(mode="json")
    data["source"]["path"] = ""  # 不外流本機路徑，重新開啟時再指定素材
    data["exports"] = []
    return json.dumps(data, ensure_ascii=False, indent=1)


def midi_bytes(notes: list[Note], p: Project, origin_ms: int) -> bytes:
    """MIDI 只保證音高與時間。BPM 未知時用 120，每 tick 不到 0.6 ms。"""
    bpm = p.settings.bpm or 120
    tempo = mido.bpm2tempo(bpm)
    tpb = 960
    ticks = lambda ms: round((ms - origin_ms) * 1000 * tpb / tempo)  # noqa: E731
    mid = mido.MidiFile(ticks_per_beat=tpb, charset="utf-8")
    track = mido.MidiTrack()
    mid.tracks.append(track)
    track.append(mido.MetaMessage("track_name", name=p.name, time=0))
    track.append(mido.MetaMessage("set_tempo", tempo=tempo, time=0))
    if p.settings.time_signature:
        num, den = map(int, p.settings.time_signature.split("/"))
        track.append(mido.MetaMessage("time_signature", numerator=num, denominator=den, time=0))
    events: list[tuple[int, int, str, int, int]] = []
    ordered = sorted(notes, key=lambda n: n.start_ms)
    for i, n in enumerate(ordered):
        # 同音高重疊時提早收掉前一個音，否則 note_off 會切斷後一個音。
        end = min([n.end_ms, *(m.start_ms for m in ordered[i + 1 :] if m.midi == n.midi and m.start_ms > n.start_ms)])
        vel = 80 if n.confidence is None else round(50 + 60 * n.confidence)
        a = max(0, ticks(n.start_ms))
        events.append((a, 1, "note_on", n.midi, vel))  # type: ignore[arg-type]
        events.append((max(a + 1, ticks(end)), 0, "note_off", n.midi, 0))  # type: ignore[arg-type]
    now = 0
    for tick, _, kind, pitch, vel in sorted(events):
        track.append(mido.Message(kind, note=pitch, velocity=vel, time=tick - now))
        now = tick
    buf = io.BytesIO()
    mid.save(file=buf)
    return buf.getvalue()


def html_zip(wf: Workflow, p: Project, notes: list[Note], stem: str) -> bytes:
    start = min(p.selection.start_ms, min(n.start_ms for n in notes))
    end = min(p.source.duration_ms, max(p.selection.end_ms, max(n.end_ms for n in notes)))
    data = {
        "name": p.name, "start_ms": start, "end_ms": end,
        "settings": p.settings.model_dump(mode="json"),
        "notes": [n.model_dump(mode="json", include={
            "id", "start_ms", "end_ms", "midi", "string", "fret", "technique", "review"}) for n in notes],
    }
    # </script> 與 HTML 特殊字元都不能從資料逃逸
    payload = json.dumps(data, ensure_ascii=False).replace("<", "\\u003c").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    page = (STATIC / "export.html").read_text("utf-8")
    page = page.replace("/*TABVIEW*/", (STATIC / "tabview.js").read_text("utf-8"))
    page = page.replace("__TITLE__", html.escape(p.name)).replace("__DATA__", payload)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(f"{stem}/index.html", page)
        z.writestr(f"{stem}/media/clip.wav", media.clip_wav(wf.wav(p), start, end))
    return buf.getvalue()


def export_wav(wf: Workflow, p: Project, out: Path, subtype: str) -> dict[str, Any]:
    if subtype not in SUBTYPES:
        raise Rejected("不支援的 WAV 格式")
    src = wf.wav(p)
    info = sf.info(str(src))
    active = [e for e in p.effects if e.enabled]
    before = dsp.measure(dsp.read_all(src)[0], info.samplerate)
    if not active and subtype in ("same", info.subtype):
        tmp = out.with_suffix(".part")
        shutil.copyfile(src, tmp)
        tmp.replace(out)
        return {"bypass": True, "before": before, "after": before, "warnings": []}
    x, y, sr, original, notes = wf.render(p)
    if len(y) != len(x) or y.shape[1] != x.shape[1]:
        raise Rejected("處理後長度或聲道數不一致，已中止輸出")
    if np.any(x) and not np.any(y):
        raise Rejected("處理結果變成完全靜音，已中止輸出。請檢查效果參數")
    fmt = original if subtype == "same" else subtype
    tmp = out.with_suffix(".part")
    sf.write(str(tmp), y, sr, format="WAV", subtype=fmt)
    check, sr2, _ = dsp.read_all(tmp)
    if len(check) != len(x) or sr2 != sr or not np.all(np.isfinite(check)) or np.abs(check).max(initial=0) > 1.0:
        tmp.unlink(missing_ok=True)
        raise Rejected("輸出檔檢查未通過，已中止")
    tmp.replace(out)
    after = dsp.measure(check, sr)
    if len(after["clipping"]) > len(before["clipping"]):
        notes.append("輸出出現新的疑似削波位置，建議降低增益或加上限幅")
    return {"bypass": False, "before": before, "after": after, "warnings": notes, "render_key": digest(
        [p.source.sha256, [e.model_dump(mode="json", exclude={"id", "reason"}) for e in p.effects]])}
