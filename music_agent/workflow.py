"""步驟執行與專案編輯。所有會改變專案的操作都經過這裡。"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

from . import dsp, external, media
from .fretting import arrange, candidates, in_locked_range, pitch_matches
from .models import (
    EXTERNAL_TASKS, STEPS, ExternalRequest, Note, Project, SourceMedia, StepState, TimeRange, new_id, now_iso,
)
from .storage import NotFound, Rejected, Store, digest, safe_name, sha256_file, write_atomic, write_json
from .transcribe import TRANSCRIBER, Params, RawNote, Transcriber

PAD_MS = 1000
LOW_CONFIDENCE = 0.35
OVERTONES = (12, 19, 24, 28, 31)  # 第 2 到第 6 泛音和基音的半音差


class Workflow:
    def __init__(self, store: Store, transcriber: Transcriber = TRANSCRIBER):
        self.store = store
        self.transcriber = transcriber
        self.adapter: external.ExternalAdapter = external.DisabledAdapter()

    # ------------------------------------------------------------ 匯入

    def import_media(self, path: Path, kind: str, *, filename: str | None = None, name: str = "", move: bool = False) -> Project:
        if not path.is_file():
            raise Rejected("找不到這個檔案")
        filename = filename or path.name
        if kind == "mix" and Path(filename).suffix.lower() != ".wav":
            raise Rejected("修錄音目前只接受 WAV。請從 Ableton 匯出單一 WAV 後再匯入")
        info = media.probe(path)
        pid = new_id("p")
        sha, size = sha256_file(path), path.stat().st_size
        src = SourceMedia(
            path=self.store.copy_into(pid, path, filename) if move else str(path.resolve()),
            copied=move, filename=filename, sha256=sha, size=size, duration_ms=info.duration_ms,
            sample_rate=info.sample_rate, channels=info.channels, has_video=info.has_video, fps=info.fps,
            audio_streams=info.audio_streams,
        )
        end = min(info.duration_ms, 30000) if kind == "tab" else info.duration_ms
        project = Project(
            id=pid, name=(name.strip() or Path(filename).stem)[:120], kind=kind, source=src,  # type: ignore[arg-type]
            selection=TimeRange(start_ms=0, end_ms=max(1, end)),
            steps={s: StepState() for s in STEPS[kind]},
        )
        project.steps["import"] = StepState(status="done", source="本機", message=describe(src))
        return self.store.create(project)

    def import_json(self, raw: bytes) -> Project:
        """開啟匯出的專案 JSON。素材不在檔案裡，需要重新指定。"""
        try:
            data = json.loads(raw.decode("utf-8-sig"))
            data["id"] = new_id("p")
            data["source"] |= {"path": "source/missing", "copied": True}
            project = Project.model_validate(data)
        except (ValueError, KeyError, TypeError) as e:
            raise Rejected("這不是有效的 Music Agent 專案 JSON") from e
        project.exports = []
        return self.store.create(project)

    def relink(self, pid: str, path: Path, *, filename: str | None = None, move: bool = False, force: bool = False) -> Project:
        if not path.is_file():
            raise Rejected("找不到這個檔案")
        project = self.store.load(pid)
        filename = filename or path.name
        if project.kind == "mix" and Path(filename).suffix.lower() != ".wav":
            raise Rejected("修錄音目前只接受 WAV")
        info, sha = media.probe(path), sha256_file(path)
        if sha != project.source.sha256 and not force:
            raise Rejected("這個檔案的內容和原本的素材不同。確定要換成這個檔案嗎？", {"code": "hash_mismatch"})
        size = path.stat().st_size
        changed = sha != project.source.sha256

        def fn(p: Project) -> None:
            p.source = SourceMedia(
                path=self.store.copy_into(pid, path, filename) if move else str(path.resolve()),
                copied=move, filename=filename, sha256=sha, size=size, duration_ms=info.duration_ms,
                sample_rate=info.sample_rate, channels=info.channels, has_video=info.has_video, fps=info.fps,
                audio_streams=info.audio_streams,
            )
            p.steps["import"] = StepState(status="done", source="本機", message=describe(p.source))
            if changed:
                p.selection = clamp(p.selection, info.duration_ms)
                p.measurement = None
                p.analyzed_ranges = []
                self._stale(p, "analyze", "measure", message="素材已更換")

        return self.store.mutate(pid, "重新指定素材", fn)[0]

    def source(self, project: Project) -> Path:
        path = self.store.source_path(project)
        if not path.is_file():
            raise Rejected(f"找不到素材「{project.source.filename}」，請重新指定檔案", {"code": "media_missing"})
        return path

    def wav(self, project: Project) -> Path:
        return media.analysis_wav(
            self.source(project), self.store.cache(project.id), project.source.sha256, project.source.audio_stream
        )

    # ------------------------------------------------------------ 設定與編輯

    def update(self, pid: str, patch: dict[str, Any]) -> Project:
        allowed = {"name", "selection", "request_text", "stop_on_doubt", "settings", "hints", "mix", "audio_stream"}
        if unknown := set(patch) - allowed:
            raise Rejected(f"不支援的欄位：{'、'.join(sorted(unknown))}")

        def fn(p: Project) -> None:
            before = p.model_copy(deep=True)
            raw = p.model_dump(mode="json")
            for key, value in patch.items():
                if key in ("settings", "mix"):
                    raw[key] = {**raw[key], **value}
                elif key == "audio_stream":
                    if not 0 <= int(value) < len(p.source.audio_streams):
                        raise Rejected("沒有這條音軌")
                    raw["source"]["audio_stream"] = int(value)
                else:
                    raw[key] = value
            q = Project.model_validate(raw)
            if q.selection.end_ms > q.source.duration_ms:
                raise Rejected(f"選段終點超出素材長度 {q.source.duration_ms} ms")
            for key in Project.model_fields:
                setattr(p, key, getattr(q, key))
            self._after_settings(before, p)

        # 只改檔名或需求文字不佔用復原步驟以外的東西，一樣可以復原。
        return self.store.mutate(pid, "修改設定", fn)[0]

    def _after_settings(self, old: Project, new: Project) -> None:
        """只讓真正受影響的步驟過期。改 Capo 只重排指法，不重跑轉譜。"""
        a, b = old.settings, new.settings
        if new.kind == "tab":
            if (a.tuning, a.capo, a.max_fret) != (b.tuning, b.capo, b.max_fret):
                if a.tuning != b.tuning:
                    b.tuning_assumed = False
                if a.capo != b.capo:
                    b.capo_assumed = False
                self._refinger(new, {n.id for n in new.notes})
            elif (a.open_strings, a.max_span) != (b.open_strings, b.max_span) or old.hints != new.hints:
                self._stale(new, "fingering", message="指法偏好已改，可重排選取區間")
            analysis = lambda s: (s.onset_threshold, s.frame_threshold, s.min_note_ms)  # noqa: E731
            if analysis(a) != analysis(b) or old.source.audio_stream != new.source.audio_stream:
                new.analyzed_ranges = []
                self._stale(new, "analyze", message="分析設定已改，可重跑選取區間")
            elif old.selection != new.selection:
                if not covered(new.selection, new.analyzed_ranges):
                    self._reset(new, "analyze", "fingering", message="這段還沒辨識過")
                elif new.steps["analyze"].status == "stale":
                    new.steps["analyze"] = StepState(status="done", source="本機", message="這段已辨識過")
        elif (old.mix.noise_start_ms, old.mix.noise_end_ms) != (new.mix.noise_start_ms, new.mix.noise_end_ms):
            self._stale(new, "measure", message="底噪區間已改")
        if new.steps.get("export") and new.steps["export"].status == "done":
            self._stale(new, "export", message="內容已改變，可重新匯出")

    def _stale(self, p: Project, *steps: str, message: str) -> None:
        for s in steps:
            if s in p.steps and p.steps[s].status not in ("not_started", "waiting_input"):
                p.steps[s] = StepState(status="stale", message=message, source=p.steps[s].source)

    def _reset(self, p: Project, *steps: str, message: str) -> None:
        for s in steps:
            if s in p.steps and p.steps[s].status != "not_started":
                p.steps[s] = StepState(status="stale", message=message)

    def note_ops(self, pid: str, ops: list[dict[str, Any]]) -> Project:
        """新增、修改、刪除、鎖定音符。任一操作不合法就整批不生效。"""

        def fn(p: Project) -> None:
            by_id = {n.id: n for n in p.notes}
            for op in ops:
                kind = op.get("op")
                if kind == "add":
                    note = Note.model_validate({**op["note"], "id": new_id("L"), "origin": "manual", "edited": True,
                                                "evidence": op["note"].get("evidence") or "manual"})
                    self._check(p, note)
                    by_id[note.id] = note
                    continue
                note = by_id.get(op.get("id", ""))
                if note is None:
                    raise Rejected("找不到這個音，畫面可能已過期，請重新整理")
                if kind == "lock":
                    by_id[note.id] = note.model_copy(update={"locked": bool(op["locked"])})
                    continue
                if note.locked or in_locked_range(note, p.locked_ranges):
                    raise Rejected("這個音已鎖定，請先解除鎖定")
                if kind == "delete":
                    del by_id[note.id]
                elif kind == "update":
                    changes = {k: v for k, v in op["changes"].items() if k not in ("id", "origin", "locked")}
                    if "midi" in changes and changes["midi"] != note.midi and "string" not in changes:
                        changes |= {"string": None, "fret": None}
                    new = Note.model_validate({**note.model_dump(), "review": False, **changes, "edited": True})
                    self._check(p, new)
                    by_id[note.id] = new
                else:
                    raise Rejected("不支援的操作")
            p.notes = sorted(by_id.values(), key=lambda n: (n.start_ms, n.midi or 0))
            self._count_edit(p)
            self._stale(p, "export", message="內容已改變，可重新匯出")

        label = {"add": "新增音符", "delete": "刪除音符", "lock": "變更鎖定"}.get(ops[0].get("op", "") if ops else "", "修改音符")
        return self.store.mutate(pid, label, fn)[0]

    def _check(self, p: Project, n: Note) -> None:
        if n.end_ms > p.source.duration_ms:
            raise Rejected("音符超出素材長度")
        if (n.string is None) != (n.fret is None):
            raise Rejected("弦和格必須一起填寫")
        if n.fret is not None and n.fret + p.settings.capo > p.settings.max_fret:
            raise Rejected(f"第 {n.fret} 格加 Capo {p.settings.capo} 超出最高格 {p.settings.max_fret}")
        if not pitch_matches(n, p.settings):
            raise Rejected(f"第 {n.string} 弦 {n.fret} 格與音高 MIDI {n.midi} 不符")
        if in_locked_range(n, p.locked_ranges):
            raise Rejected("這段範圍已鎖定，請先解除鎖定")

    def _count_edit(self, p: Project) -> None:
        """累計人工改譜時間：相鄰兩次編輯間隔 60 秒內才算連續工作。"""
        now = datetime.now(timezone.utc)
        if p.metrics.last_edit_at:
            gap = (now - datetime.fromisoformat(p.metrics.last_edit_at)).total_seconds()
            if 0 < gap <= 60:
                p.metrics.edit_seconds = round(p.metrics.edit_seconds + gap, 1)
        p.metrics.last_edit_at = now.isoformat()

    def set_lock_range(self, pid: str, rng: TimeRange, locked: bool) -> Project:
        def fn(p: Project) -> None:
            if locked:
                p.locked_ranges.append(rng)
                p.locked_ranges.sort(key=lambda r: r.start_ms)
            else:
                p.locked_ranges = [r for r in p.locked_ranges if r != rng]

        return self.store.mutate(pid, "鎖定範圍" if locked else "解除鎖定範圍", fn)[0]

    def set_effects(self, pid: str, effects: list[dict]) -> Project:
        parsed = [external.parse_effect(e) for e in effects]

        def fn(p: Project) -> None:
            for fx in parsed:
                if err := dsp.check_effect(fx, p.source.sample_rate):
                    raise Rejected(err)
            p.effects = parsed
            p.steps["propose"] = StepState(
                status="done", source="手動", message=f"{sum(e.enabled for e in p.effects)} 個效果啟用中"
            )
            self._stale(p, "export", message="效果已改變，可重新匯出")

        return self.store.mutate(pid, "調整效果", fn)[0]

    # ------------------------------------------------------------ 執行步驟

    def run_step(self, pid: str, step: str, global_cfg: dict, *, replace_edited: bool = False) -> Project:
        with self.store.lock(pid):
            project = self.store.load(pid)
            if step not in STEPS[project.kind] or step in ("import", "export"):
                raise Rejected("這個步驟不能重跑")
            mode = external.resolve_config(project, step, global_cfg).mode
            self._set_state(pid, step, StepState(status="running", message="執行中"))
            try:
                return self._dispatch(pid, step, mode, global_cfg, replace_edited)
            except Exception as e:
                message = str(e) if isinstance(e, Rejected) else f"執行失敗：{e}"
                self._set_state(pid, step, StepState(status="failed", message=message[:400]))
                raise

    def _set_state(self, pid: str, step: str, state: StepState) -> None:
        def fn(p: Project) -> None:
            p.steps[step] = state

        self.store.mutate(pid, "", fn, undoable=False)

    def _dispatch(self, pid: str, step: str, mode: str, global_cfg: dict, replace_edited: bool) -> Project:
        project = self.store.load(pid)
        if mode == "skip":
            self._set_state(pid, step, StepState(status="done", source="略過", message="已略過"))
        elif mode == "manual_external":
            profile = external.resolve_config(project, step, global_cfg).profile
            self._set_state(pid, step, StepState(
                status="waiting_input", source=profile, message=f"等待貼回「{profile}」的結果",
                options=["external", "manual", "skip"]))
        elif mode == "manual":
            self._set_state(pid, step, StepState(
                status="waiting_input", source="手動", message="請手動填寫，完成後按「套用並繼續」",
                options=["manual", "external", "skip"]))
        else:
            {"setup": self._run_setup, "analyze": self._run_analyze, "fingering": self._run_fingering,
             "measure": self._run_measure, "propose": self._run_propose}[step](pid, replace_edited)
        return self.store.load(pid)

    def _run_setup(self, pid: str, _: bool) -> None:
        s = self.store.load(pid).settings
        assumed = [n for n, flag in (("調弦", s.tuning_assumed), ("Capo", s.capo_assumed)) if flag]
        self._set_state(pid, "setup", StepState(
            status="done", source="本機", message=f"{'、'.join(assumed)} 為假設值，可隨時修改" if assumed else "已由你設定"))

    def transcribe_range(self, project: Project, start: int, end: int) -> tuple[list[RawNote], bool]:
        """回傳原檔時間的候選音與是否實際執行了推論。"""
        s = project.settings
        params = Params(
            onset_threshold=s.onset_threshold, frame_threshold=s.frame_threshold, min_note_ms=s.min_note_ms,
            # 音域刻意不含 Capo：改 Capo 只重排指法，不該讓轉譜快取失效。
            midi_min=min(s.tuning), midi_max=max(s.tuning) + s.max_fret,
        )
        a, b = max(0, start - PAD_MS), min(project.source.duration_ms, end + PAD_MS)
        key = digest(["notes", project.source.sha256, project.source.audio_stream, a, b,
                      self.transcriber.name, self.transcriber.version, vars(params)])
        path = self.store.cache(project.id) / f"notes_{key}.json"
        if path.exists():
            return [RawNote(**n) for n in json.loads(path.read_text("utf-8"))], False
        audio, sr = media.read_range(self.wav(project), a, b)
        notes = [
            RawNote(n.start_ms + a, min(n.end_ms + a, project.source.duration_ms), n.midi, n.confidence)
            for n in self.transcriber.transcribe(audio, sr, params)
        ]
        write_json(path, [vars(n) for n in notes])
        return notes, True

    def _run_analyze(self, pid: str, replace_edited: bool) -> None:
        project = self.store.load(pid)
        sel = project.selection
        ok, why = self.transcriber.available()
        if not ok:
            self._set_state(pid, "analyze", StepState(
                status="waiting_input", message=f"{why}。可改用手動接力或自己新增音符",
                options=["external", "manual", "skip"]))
            return
        found, ran = self.transcribe_range(project, sel.start_ms, sel.end_ms)

        def fn(p: Project) -> None:
            p.metrics.transcribe_runs += ran
            inside = lambda n: sel.start_ms <= n.start_ms and n.end_ms <= sel.end_ms  # noqa: E731
            keep = [
                n for n in p.notes
                if not inside(n) or n.locked or in_locked_range(n, p.locked_ranges) or (n.edited and not replace_edited)
            ]
            added: list[Note] = []
            for r in found:
                if not sel.start_ms <= r.start_ms < sel.end_ms or r.end_ms <= r.start_ms:
                    continue
                over = r.end_ms > sel.end_ms
                overtone = any(
                    abs(o.start_ms - r.start_ms) <= 50 and r.midi - o.midi in OVERTONES and r.confidence < o.confidence
                    for o in found
                )
                doubt = (
                    "延音跨越選段終點，請確認長度" if over
                    else "低可信度" if r.confidence < LOW_CONFIDENCE
                    else "可能是低音的泛音，不是真的有彈" if overtone else ""
                )
                n = Note(
                    start_ms=r.start_ms, end_ms=r.end_ms, midi=r.midi, confidence=r.confidence,
                    evidence="audio_estimate", origin="local", review=bool(doubt), remark=doubt,
                )
                if in_locked_range(n, p.locked_ranges):
                    continue
                if any(k.midi == n.midi and k.start_ms < n.end_ms and n.start_ms < k.end_ms for k in keep):
                    continue  # 已有保留的同音，不重複加入
                added.append(n)
            p.notes = sorted([*keep, *added], key=lambda n: (n.start_ms, n.midi or 0))
            p.analyzed_ranges.append(sel)
            low = sum(n.review for n in added)
            kept = sum(inside(n) for n in keep)
            message = f"找到 {len(added)} 個候選音" + (f"，{low} 個待確認" if low else "") + (
                f"，保留 {kept} 個已鎖定或改過的音" if kept else "")
            if not added and not kept:
                p.steps["analyze"] = StepState(
                    status="waiting_input", source=self.transcriber.name,
                    message="這段沒有辨識到音符。可調低起音門檻、改選段落，或手動處理",
                    options=["external", "manual", "skip"])
            else:
                p.steps["analyze"] = StepState(
                    status="needs_review" if low else "done", source=self.transcriber.name, message=message)
            # 新音符先排好指法，畫面上直接就是可看的譜。
            self._refinger(p, {n.id for n in added})
            p.steps["fingering"] = StepState(status="not_started")

        self.store.mutate(pid, "本機轉譜", fn)

    def _refinger(self, p: Project, ids: set[str], *, replace_edited: bool = False) -> dict[str, str]:
        """重排 ids 內未鎖定的音。改過且仍成立的弦格視為使用者決定，保留不動。"""
        mutable = set()
        for n in p.notes:
            if n.id not in ids or n.locked or in_locked_range(n, p.locked_ranges):
                continue
            decided = n.edited and n.string is not None and pitch_matches(n, p.settings)
            if decided and n.fret + p.settings.capo <= p.settings.max_fret and not replace_edited:  # type: ignore[operator]
                continue
            mutable.add(n.id)
        if not mutable:
            return {}
        # 先排可信的音，再把可疑的音放進剩下的位置，免得疑似泛音把整個手型拉走。
        doubtful = {n.id for n in p.notes if n.id in mutable and n.review and n.origin == "local"}
        result = arrange([n for n in p.notes if n.id not in doubtful], p.settings, p.hints, mutable - doubtful)
        if doubtful:
            placed = [n.model_copy(update=dict(zip(("string", "fret"), result.assigned.get(n.id, (n.string, n.fret)))))
                      for n in p.notes if n.id not in result.unsolved]
            second = arrange(placed, p.settings, p.hints, doubtful)
            result.assigned.update(second.assigned)
            result.unsolved.update(second.unsolved)
        for n in p.notes:
            if n.id in result.assigned:
                n.string, n.fret = result.assigned[n.id]
                if n.remark.startswith("指法："):
                    n.remark = ""
            elif n.id in result.unsolved:
                n.string = n.fret = None
                n.review, n.remark = True, f"指法：{result.unsolved[n.id]}"
        return result.unsolved

    def _run_fingering(self, pid: str, replace_edited: bool) -> None:
        def fn(p: Project) -> None:
            sel = p.selection
            ids = {n.id for n in p.notes if sel.start_ms <= n.start_ms and n.end_ms <= sel.end_ms}
            # 起點在選段內、只有延音超出的音也屬於這段。
            ids |= {n.id for n in p.notes if sel.start_ms <= n.start_ms < sel.end_ms}
            if not any(n.midi is not None for n in p.notes if n.id in ids):
                p.steps["fingering"] = StepState(
                    status="waiting_input", message="選段裡還沒有音符，可以貼回外部結果或手動新增",
                    options=["external", "manual", "skip"])
                return
            unsolved = self._refinger(p, ids, replace_edited=replace_edited)
            review = sum(n.review for n in p.notes if n.id in ids)
            p.steps["fingering"] = StepState(
                status="needs_review" if unsolved or review else "done", source="本機",
                message=f"{len(ids)} 個音" + (f"，{len(unsolved)} 個排不出指法" if unsolved else "")
                + (f"，{review} 個待確認" if review else ""))

        self.store.mutate(pid, "重排指法", fn)

    def measurement(self, project: Project, whole: bool = True) -> dict:
        m = project.mix
        noise = (m.noise_start_ms, m.noise_end_ms) if None not in (m.noise_start_ms, m.noise_end_ms) else None
        sel = project.selection
        key = digest(["measure2", project.source.sha256, noise, None if whole else [sel.start_ms, sel.end_ms]])
        path = self.store.cache(project.id) / f"measure_{key}.json"
        if path.exists():
            return json.loads(path.read_text("utf-8"))
        x, sr, _ = dsp.read_all(self.wav(project))
        if not whole:
            x = x[round(sel.start_ms * sr / 1000) : round(sel.end_ms * sr / 1000)]
            noise = None
        out = dsp.measure(x, sr, noise)  # type: ignore[arg-type]
        write_json(path, out)
        return out

    def _run_measure(self, pid: str, _: bool) -> None:
        result = self.measurement(self.store.load(pid))

        def fn(p: Project) -> None:
            p.measurement = result
            p.steps["measure"] = StepState(
                status="needs_review" if result["hints"] else "done", source="本機",
                message=result["hints"][0] if result["hints"] else "量測完成，未套用任何效果")

        self.store.mutate(pid, "量測錄音", fn)

    def _run_propose(self, pid: str, _: bool) -> None:
        def fn(p: Project) -> None:
            on = sum(e.enabled for e in p.effects)
            p.steps["propose"] = StepState(
                status="needs_review", source="本機",
                message=f"{on} 個效果啟用中，請比較試聽" if on else "目前是原音。可選一個預設或自己加效果")

        self.store.mutate(pid, "後製建議", fn)

    def advance(self, pid: str, global_cfg: dict) -> Project:
        """套用並繼續：確認目前步驟，往下執行到需要你決定的地方。"""
        project = self.store.load(pid)
        order = [s for s in STEPS[project.kind] if s not in ("import", "export")]
        first = next((s for s in order if project.steps[s].status != "done"), None)
        if first and project.steps[first].status in ("needs_review", "waiting_input"):
            state = project.steps[first]
            if state.status == "waiting_input" and not self._satisfied(project, first):
                raise Rejected(state.message or "這一步還缺少資料")
            self._set_state(pid, first, StepState(status="done", source=state.source, message="已確認"))
        for step in order:
            if self.store.load(pid).steps[step].status == "done":
                continue
            project = self.run_step(pid, step, global_cfg)
            state = project.steps[step]
            if state.status in ("waiting_input", "failed", "needs_review"):
                return project
            if not project.stop_on_doubt and step != "setup":
                self._set_state(pid, step, state.model_copy(update={"status": "needs_review"}))
                return self.store.load(pid)
        return self.store.load(pid)

    def _satisfied(self, p: Project, step: str) -> bool:
        if step in ("analyze", "fingering"):
            here = external.notes_in(p, p.selection.start_ms, p.selection.end_ms)
            return any(n.midi is not None and (step == "analyze" or n.string is not None) for n in here)
        return True

    def mark(self, pid: str, step: str, action: str) -> Project:
        if action not in ("done", "skip"):
            raise Rejected("不支援的操作")
        project = self.store.load(pid)
        if step not in STEPS[project.kind]:
            raise Rejected("沒有這個步驟")
        self._set_state(pid, step, StepState(
            status="done", source="略過" if action == "skip" else project.steps[step].source,
            message="已略過" if action == "skip" else "已確認"))
        return self.store.load(pid)

    # ------------------------------------------------------------ 外部接力

    def preview_request(self, pid: str, step: str, global_cfg: dict, media_kinds: list[str] | None = None) -> dict:
        p = self.store.load(pid)
        cfg = external.resolve_config(p, step, global_cfg)
        measurement = None
        if EXTERNAL_TASKS.get(step) == "mix":
            measurement = {"entire_track": self.measurement(p), "selected_clip": self.measurement(p, whole=False)}
        return external.preview(p, step, cfg, measurement, media_kinds)

    def create_request(self, pid: str, body: dict[str, Any]) -> tuple[Project, ExternalRequest]:
        rid, step = body["request_id"], body["step"]
        if step not in EXTERNAL_TASKS or not rid.startswith("req_"):
            raise Rejected("請求內容不正確")

        def fn(p: Project) -> ExternalRequest:
            if any(r.id == rid for r in p.requests):
                raise Rejected("這個請求已經建立")
            sel = p.selection
            if (sel.start_ms, sel.end_ms) != (body["start_ms"], body["end_ms"]):
                raise Rejected("選段在預覽後改變了，請重新產生預覽")
            if rid not in body["prompt"]:
                raise Rejected("Prompt 裡必須保留 request_id，否則貼回時無法核對")
            req = ExternalRequest(
                id=rid, step=step, task=EXTERNAL_TASKS[step], profile=body["profile"], revision=p.revision,
                source_sha256=p.source.sha256, start_ms=sel.start_ms, end_ms=sel.end_ms,
                input_hash=external.input_hash(p, step, sel.start_ms, sel.end_ms), prompt=body["prompt"],
                media=[m for m in body["media"] if external.allowed_media(p, m)],
                context_note_ids=[n.id for n in external.notes_in(p, sel.start_ms, sel.end_ms)],
            )
            p.requests.append(req)
            p.metrics.manual_handoffs += 1
            if p.steps[step].status != "done":
                p.steps[step] = StepState(
                    status="waiting_input", source=req.profile, message=f"等待貼回「{req.profile}」的結果",
                    options=["external", "manual", "skip"])
            return req

        return self.store.mutate(pid, "建立外部請求", fn, undoable=False)

    def request(self, p: Project, rid: str) -> ExternalRequest:
        for r in p.requests:
            if r.id == rid:
                return r
        raise NotFound("這個專案裡沒有這個請求")

    def evaluate_reply(self, pid: str, rid: str, text: str) -> dict:
        def fn(p: Project) -> None:
            r = self.request(p, rid)
            r.draft_text = text
            if r.status in ("waiting", "draft"):
                r.status = "draft" if text.strip() else "waiting"

        p, _ = self.store.mutate(pid, "", fn, undoable=False)
        return external.evaluate(p, self.request(p, rid), text, p.source.sample_rate)

    def apply_reply(self, pid: str, rid: str, text: str, accept: list[int], confirm_stale: bool, mode: str) -> tuple[Project, int]:
        def fn(p: Project) -> int:
            req = self.request(p, rid)
            count = external.apply(p, req, text, accept, confirm_stale, mode, p.source.sample_rate)
            if req.task != "mix":
                self._refinger(p, {n.id for n in p.notes if n.midi is not None and n.string is None})
            p.steps[req.step] = StepState(status="needs_review", source=req.profile, message=f"已套用 {count} 項外部結果")
            if req.step == "analyze":
                p.steps["fingering"] = StepState(status="not_started")
            self._stale(p, "export", message="內容已改變，可重新匯出")
            return count

        return self.store.mutate(pid, "套用外部結果", fn)

    def save_remark(self, pid: str, rid: str, text: str) -> Project:
        def fn(p: Project) -> None:
            r = self.request(p, rid)
            p.remarks.append({
                "id": new_id("rm"), "start_ms": r.start_ms, "end_ms": r.end_ms, "source": r.profile,
                "text": text[:20000], "created_at": now_iso()})
            r.draft_text = text

        return self.store.mutate(pid, "儲存備註", fn)[0]

    def request_file(self, pid: str, rid: str, kind: str) -> tuple[bytes | Path, str, str]:
        """只輸出該請求的區間。檔名不含原檔名稱或路徑。"""
        p = self.store.load(pid)
        r = self.request(p, rid)
        if r.source_sha256 != p.source.sha256:
            raise Rejected("素材已更換，請重新建立請求")
        cache, sha = self.store.cache(pid), p.source.sha256
        if kind == "clip":
            return media.clip_wav(self.wav(p), r.start_ms, r.end_ms), f"{rid}.wav", "audio/wav"
        if kind == "video" and p.source.has_video:
            return media.clip_mp4(self.source(p), cache, digest([sha, r.start_ms, r.end_ms, p.source.audio_stream]),
                                  r.start_ms, r.end_ms, p.source.audio_stream), f"{rid}.mp4", "video/mp4"
        if kind == "frames" and p.source.has_video:
            return media.frames_zip(self.source(p), cache, sha, r.start_ms, r.end_ms, p.settings.video_offset_ms), \
                f"{rid}_frames.zip", "application/zip"
        if kind == "json" and r.task == "mix":
            x, sr = media.read_range(self.wav(p), r.start_ms, r.end_ms)
            body = json.dumps({"request_id": rid, "selected_clip": dsp.measure(x, sr)}, ensure_ascii=False, indent=1)
            return body.encode("utf-8"), f"{rid}_measurement.json", "application/json"
        raise Rejected("這個請求沒有這種檔案")

    # ------------------------------------------------------------ 後製

    def render(self, p: Project) -> tuple[np.ndarray, np.ndarray, int, str, list[str]]:
        x, sr, subtype = dsp.read_all(self.wav(p))
        y, notes = dsp.process(x, sr, list(p.effects))
        return x, y, sr, subtype, notes

    def mix_preview(self, pid: str) -> dict:
        import soundfile as sf

        p = self.store.load(pid)
        sel = p.selection
        # 試聽最長三分鐘，避免整首歌載入瀏覽器記憶體。
        end = min(sel.end_ms, sel.start_ms + 180_000)
        key = digest(["preview1", p.source.sha256, sel.start_ms, end,
                      [e.model_dump(mode="json", exclude={"id", "reason"}) for e in p.effects]])
        cache = self.store.cache(pid)
        meta = cache / f"preview_{key}.json"
        if meta.exists():
            return json.loads(meta.read_text("utf-8"))
        x, y, sr, _, notes = self.render(p)
        a, b = round(sel.start_ms * sr / 1000), round(end * sr / 1000)
        for old in sorted(cache.glob("preview_*"), key=lambda f: f.stat().st_mtime)[:-9]:
            old.unlink(missing_ok=True)
        for which, data in (("original", x), ("processed", y)):
            sf.write(str(cache / f"preview_{key}_{which}.wav"), data[a:b], sr, subtype="FLOAT", format="WAV")
        out = {"key": key, "start_ms": sel.start_ms, "end_ms": end, "truncated": end < sel.end_ms,
               "gains": dsp.match_gains(x[a:b], y[a:b], sr), "after": dsp.measure(y[a:b], sr), "notes": notes}
        write_atomic(meta, json.dumps(out, ensure_ascii=False))
        return out

    def vote(self, pid: str, choice: str) -> Project:
        if choice not in ("original", "processed", "same"):
            raise Rejected("不支援的選項")

        def fn(p: Project) -> None:
            p.metrics.blind_votes.append({"choice": choice, "revision": p.revision, "at": now_iso()})

        return self.store.mutate(pid, "", fn, undoable=False)[0]


def describe(src: SourceMedia) -> str:
    kind = "影片" if src.has_video else ("單聲道" if src.channels == 1 else "立體聲" if src.channels == 2 else f"{src.channels} 聲道")
    return f"{kind}，{src.duration_ms / 1000:.1f} 秒，{src.sample_rate} Hz"


def covered(sel: TimeRange, ranges: list[TimeRange]) -> bool:
    at = sel.start_ms
    for r in sorted(ranges, key=lambda r: r.start_ms):
        if r.start_ms <= at < r.end_ms:
            at = r.end_ms
    return at >= sel.end_ms


def clamp(sel: TimeRange, duration: int) -> TimeRange:
    end = min(sel.end_ms, duration)
    start = sel.start_ms if sel.start_ms < end else 0
    return TimeRange(start_ms=start, end_ms=max(end, start + 1))


__all__ = ["Workflow", "candidates", "safe_name"]
