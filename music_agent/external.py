"""外部模型的手動接力：產生 Prompt、驗證貼回內容、比對差異、逐項套用。

這裡沒有任何網路程式碼。ExternalAdapter 只是第二階段的接口，第一版一律拒絕送出。
"""

from __future__ import annotations

import json
import re
from typing import Any, Protocol

from pydantic import TypeAdapter, ValidationError

from .dsp import check_effect
from .fretting import in_locked_range
from .models import (
    EFFECT_TYPES, EXTERNAL_TASKS, PITCH_EXEMPT, SCHEMA_VERSION, Effect, ExternalNote,
    ExternalRequest, MixReply, Note, NotesReply, Project, StepConfig, new_id,
)
from .storage import Rejected, digest

TAB_PROMPT = """只分析我附上的片段。依據下方 context 中的調弦、Capo 與已知音符，找出實際聽到的音及影像支持的弦格。
請分開標記聽到的音高與推測的指法。時間以所附片段開頭為 0 毫秒。
無法判斷請填 null 或標記待確認（review: true），不補齊未提供的內容。
修改既有音符時沿用原 id；新增音符請用新的 id。
僅依 schema 回傳 JSON，原樣帶回 request_id。

context：
{{context}}

schema：
{{schema}}"""

FINGERING_PROMPT = """僅檢查選段中可見的指法。使用下方資料格式，修改既有音符時沿用原 id。
時間以所附片段開頭為 0 毫秒。無法確認的欄位填 null。
僅依 schema 回傳 JSON，原樣帶回 request_id。

context：
{{context}}

schema：
{{schema}}"""

MIX_PROMPT = """依據下方 context 中的錄音量測與偏好，只從 {{allowed_effects}} 選取處理項目。
說明每個調整想改善的問題及可能副作用。若只提供量測值，請明示未聽到原音。
不確定時保留原音。依 schema 回傳 JSON，原樣帶回 request_id。

context：
{{context}}

schema：
{{schema}}"""

DEFAULTS: dict[str, dict[str, Any]] = {
    "analyze": {"prompt_template": TAB_PROMPT, "media": ["clip", "video", "frames"]},
    "fingering": {"prompt_template": FINGERING_PROMPT, "media": ["video", "frames"]},
    "propose": {"prompt_template": MIX_PROMPT, "media": ["clip", "json"]},
}
VARIABLES = ("context", "schema", "allowed_effects", "request_id")
CONFIG_KEYS = set(StepConfig.model_fields) - {"step"}

_effect = TypeAdapter(Effect)
parse_effect = _effect.validate_python


class ExternalAdapter(Protocol):
    def send(self, request: ExternalRequest, config: StepConfig) -> str: ...


class DisabledAdapter:
    """第一版沒有 API 直連。保留接口，但不會送出任何請求。"""

    def send(self, request: ExternalRequest, config: StepConfig) -> str:
        if config.max_api_calls_per_project <= 0:
            raise Rejected("API 呼叫上限為 0，已禁止送出。請使用手動接力。")
        raise Rejected("API 直連尚未啟用。請使用手動接力。")


# ---------------------------------------------------------------- 設定


def resolve_config(project: Project, step: str, global_cfg: dict[str, Any]) -> StepConfig:
    """優先順序：本次選段 → 專案 → 全域 → 內建預設。"""
    values: dict[str, Any] = {"step": step, **DEFAULTS.get(step, {})}
    values.update(global_cfg.get("steps", {}).get(step, {}))
    values.update(project.config.get(step, {}))
    sel = project.selection
    for row in project.selection_config:
        if row["step"] == step and (row["start_ms"], row["end_ms"]) == (sel.start_ms, sel.end_ms):
            values.update(row["values"])
    return StepConfig.model_validate(values)


def check_config_values(step: str, values: dict[str, Any]) -> dict[str, Any]:
    if unknown := set(values) - CONFIG_KEYS:
        raise Rejected(f"不支援的設定欄位：{'、'.join(sorted(unknown))}")
    StepConfig.model_validate({"step": step, **DEFAULTS.get(step, {}), **values})
    return values


# ---------------------------------------------------------------- 送出前


def input_hash(project: Project, step: str, start_ms: int, end_ms: int) -> str:
    """只涵蓋會影響這次回覆能否套用的內容，改檔名或別段的音不會讓回覆過期。"""
    base: dict[str, Any] = {"sha": project.source.sha256, "range": [start_ms, end_ms]}
    if EXTERNAL_TASKS[step] == "mix":
        base["effects"] = [e.model_dump(mode="json", exclude={"id"}) for e in project.effects]
    else:
        s = project.settings
        base["settings"] = [s.tuning, s.capo, s.max_fret]
        base["notes"] = [
            [n.id, n.start_ms, n.end_ms, n.midi, n.string, n.fret, n.technique, n.locked]
            for n in sorted(project.notes, key=lambda n: n.id)
            if n.start_ms < end_ms and n.end_ms > start_ms
        ]
        base["locks"] = [r.model_dump() for r in project.locked_ranges]
    return digest(base)


def notes_in(project: Project, start_ms: int, end_ms: int) -> list[Note]:
    return sorted(
        (n for n in project.notes if n.start_ms < end_ms and n.end_ms > start_ms),
        key=lambda n: (n.start_ms, n.midi or 0),
    )


def build_context(project: Project, step: str, request_id: str, media: list[str], measurement: dict | None) -> dict:
    sel = project.selection
    ctx: dict[str, Any] = {
        "request_id": request_id,
        "clip_duration_ms": sel.end_ms - sel.start_ms,
        "attached": media,
    }
    if project.request_text.strip():
        ctx["user_request"] = project.request_text.strip()
    if EXTERNAL_TASKS[step] == "mix":
        ctx |= {
            "audio_attached": "clip" in media,
            "source_type": project.mix.source_type,
            "pickup": project.mix.pickup or None,
            "microphone": project.mix.microphone or None,
            "preference": project.mix.preference or None,
            "measurement": measurement,
            "current_effects": [
                e.model_dump(mode="json", exclude={"id", "start_ms", "end_ms"}) for e in project.effects
            ],
        }
        return ctx
    s = project.settings
    ctx |= {
        "timebase": "clip_ms",
        "instrument": s.instrument,
        "tuning_midi_string_6_to_1": s.tuning,
        "tuning_is_assumed": s.tuning_assumed,
        "capo": s.capo,
        "capo_is_assumed": s.capo_assumed,
        "highest_fret": s.max_fret,
        "bpm": s.bpm,
        "time_signature": s.time_signature,
        "known_fingering": s.known_fingering or None,
        "position_hints": [
            {
                "start_ms": max(0, h.start_ms - sel.start_ms),
                "end_ms": min(sel.end_ms, h.end_ms) - sel.start_ms,
                "around_fret": h.fret,
                "text": h.text or None,
            }
            for h in project.hints
            if h.start_ms < sel.end_ms and h.end_ms > sel.start_ms
        ],
        "notes": [
            {
                "id": n.id,
                "start_ms": max(0, n.start_ms - sel.start_ms),
                "end_ms": min(sel.end_ms, n.end_ms) - sel.start_ms,
                "midi": n.midi,
                "string": n.string,
                "fret": n.fret,
                "technique": n.technique,
                "locked": n.locked or in_locked_range(n, project.locked_ranges),
                "crosses_clip_edge": n.start_ms < sel.start_ms or n.end_ms > sel.end_ms,
            }
            for n in notes_in(project, sel.start_ms, sel.end_ms)
        ],
    }
    return ctx


def reply_schema(step: str, request_id: str) -> dict:
    """由同一份型別定義產生回覆格式。"""
    task = EXTERNAL_TASKS[step]
    if task == "mix":
        effects = []
        for cls in EFFECT_TYPES:
            props = cls.model_json_schema()["properties"]
            spec: dict[str, Any] = {"type": props["type"]["const"], "enabled": "boolean", "reason": "調整理由與可能副作用"}
            for name, p in props.items():
                if name in ("id", "type", "enabled", "reason", "start_ms", "end_ms"):
                    continue
                lo = p.get("minimum", p.get("exclusiveMinimum"))
                hi = p.get("maximum")
                spec[name] = f"{p.get('unit', '')} {'>' if 'exclusiveMinimum' in p else ''}{lo:g} 到 {hi if hi is not None else 'Nyquist 以下'}".strip()
            effects.append(spec)
        return {
            "schema_version": SCHEMA_VERSION,
            "request_id": request_id,
            "task": "mix",
            "effects": effects,
            "warnings": ["字串，可省略"],
            "說明": "effects 只列需要的項目，依處理順序排列；可加 start_ms/end_ms（片段相對毫秒）限定作用區間",
        }
    note = {
        name: _describe(p, ExternalNote.model_json_schema().get("$defs", {}))
        for name, p in ExternalNote.model_json_schema()["properties"].items()
    }
    return {
        "schema_version": SCHEMA_VERSION,
        "request_id": request_id,
        "task": task,
        "timebase": "clip_ms",
        "notes": [note],
    }


def _describe(p: dict, defs: dict) -> str:
    kinds, enum, lo, hi = [], None, p.get("minimum"), p.get("maximum")
    for part in p.get("anyOf", [p]):
        part = defs.get(part["$ref"].split("/")[-1], part) if "$ref" in part else part
        kinds.append(part.get("type", ""))
        enum = part.get("enum", enum)
        lo, hi = part.get("minimum", lo), part.get("maximum", hi)
    text = " | ".join(enum + ["null"]) if enum else " | ".join(k for k in kinds if k)
    if lo is not None or hi is not None:
        text += f"（{lo if lo is not None else ''}–{hi if hi is not None else ''}）"
    return text + (f"，{p['description']}" if p.get("description") else "")


def expand(template: str, values: dict[str, str]) -> tuple[str, list[str]]:
    """只替換白名單變數，單次掃描，展開後的內容不會再被解讀。"""
    unknown: list[str] = []

    def sub(m: re.Match) -> str:
        name = m.group(1).strip()
        if name in VARIABLES:
            return values[name]
        unknown.append(name)
        return m.group(0)

    return re.sub(r"\{\{([^{}]*)\}\}", sub, template), unknown


def preview(project: Project, step: str, config: StepConfig, measurement: dict | None, media: list[str] | None = None) -> dict:
    if step not in EXTERNAL_TASKS:
        raise Rejected("這個步驟固定在本機執行")
    rid = new_id("req")
    use = [m for m in (media if media is not None else config.media) if allowed_media(project, m)]
    if media is None and not use:
        use = ["clip"]  # 預設只附影像、但素材沒有畫面時，至少給聲音
    ctx = build_context(project, step, rid, use, measurement)
    prompt, unknown = expand(
        config.prompt_template or DEFAULTS[step]["prompt_template"],
        {
            "context": json.dumps(ctx, ensure_ascii=False, indent=1),
            "schema": json.dumps(reply_schema(step, rid), ensure_ascii=False, indent=1),
            "allowed_effects": "、".join(c.model_fields["type"].default for c in EFFECT_TYPES),
            "request_id": rid,
        },
    )
    return {
        "request_id": rid,
        "step": step,
        "profile": config.profile,
        "prompt": prompt,
        "unknown_variables": unknown,
        "media": use,
        "context": ctx,
        "start_ms": project.selection.start_ms,
        "end_ms": project.selection.end_ms,
    }


def allowed_media(project: Project, kind: str) -> bool:
    if kind in ("video", "frames"):
        return project.source.has_video and not project.settings.ignore_video
    return kind in ("clip", "json")


# ---------------------------------------------------------------- 貼回後


def _strip_fence(text: str) -> str:
    blocks = re.findall(r"```[\w-]*[ \t]*\r?\n(.*?)\r?\n?[ \t]*```", text, re.S)
    return blocks[0].strip() if len(blocks) == 1 else text.strip()


def _errors(e: ValidationError, prefix: str = "") -> list[dict]:
    out = []
    for err in e.errors():
        loc = ".".join(str(p) for p in err["loc"])
        out.append({"path": ".".join(p for p in (prefix, loc) if p), "message": _zh(err)})
    return out


def _zh(err: dict) -> str:
    kind, ctx = err["type"], err.get("ctx", {})
    table = {
        "missing": "缺少必填欄位",
        "extra_forbidden": "不支援的欄位",
        "greater_than_equal": f"必須大於或等於 {ctx.get('ge')}",
        "greater_than": f"必須大於 {ctx.get('gt')}",
        "less_than_equal": f"必須小於或等於 {ctx.get('le')}",
        "less_than": f"必須小於 {ctx.get('lt')}",
        "literal_error": f"只能是 {ctx.get('expected')}",
        "int_parsing": "必須是整數",
        "int_from_float": "必須是整數，不可有小數",
        "int_type": "必須是整數",
        "float_parsing": "必須是數字",
        "float_type": "必須是數字",
        "finite_number": "必須是有限數值",
        "string_type": "必須是文字",
        "bool_parsing": "必須是 true 或 false",
        "list_type": "必須是陣列",
        "union_tag_invalid": f"不支援的效果「{ctx.get('tag')}」，可用：{ctx.get('expected_tags')}",
        "union_tag_not_found": "缺少效果類型 type",
    }
    message = table.get(kind) or err["msg"].removeprefix("Value error, ")
    if kind not in ("missing", "union_tag_not_found", "union_tag_invalid", "extra_forbidden") and isinstance(
        err.get("input"), (str, int, float)
    ):
        message += f"（收到 {str(err['input'])[:40]!r}）"
    return message


def evaluate(project: Project, req: ExternalRequest, text: str, sample_rate: int) -> dict:
    """驗證並產生差異。純函式：不修改專案，也不呼叫任何模型。"""
    result: dict[str, Any] = {"kind": "json", "errors": [], "warnings": [], "items": [], "stale": False}
    if not text.strip():
        result["errors"].append({"path": "", "message": "尚未貼上內容"})
        return result
    body = _strip_fence(text)
    try:
        raw = json.loads(body, parse_constant=lambda c: (_ for _ in ()).throw(ValueError(f"不接受 {c}")))
    except json.JSONDecodeError as e:
        if body[:1] in "{[":
            result["errors"].append({"path": f"第 {e.lineno} 行第 {e.colno} 字", "message": f"JSON 格式錯誤：{e.msg}"})
        else:
            result["kind"] = "text"
        return result
    except ValueError as e:
        result["errors"].append({"path": "", "message": str(e)})
        return result
    if not isinstance(raw, dict):
        result["errors"].append({"path": "", "message": "最外層必須是 JSON 物件"})
        return result

    if req.source_sha256 != project.source.sha256:
        result["errors"].append({"path": "", "message": "素材已更換，這份回覆屬於另一個檔案，不能套用"})
        return result
    try:
        reply = (MixReply if req.task == "mix" else NotesReply).model_validate(raw)
    except ValidationError as e:
        result["errors"] = _errors(e)
        return result
    if reply.request_id != req.id:
        result["errors"].append(
            {"path": "request_id", "message": f"這份回覆屬於 {reply.request_id[:60]}，目前的請求是 {req.id}"}
        )
    if reply.task != req.task:
        result["errors"].append({"path": "task", "message": f"這次請求的是 {req.task}，收到 {reply.task}"})
    if result["errors"]:
        return result

    result["warnings"] = [str(w)[:300] for w in reply.warnings][:20]
    result["stale"] = input_hash(project, req.step, req.start_ms, req.end_ms) != req.input_hash
    if isinstance(reply, MixReply):
        result["items"] = [_effect_item(i, r, req, sample_rate) for i, r in enumerate(reply.effects)]
    else:
        result["items"] = _note_items(project, req, reply.notes)
    return result


def _effect_item(i: int, raw: Any, req: ExternalRequest, sr: int) -> dict:
    item: dict[str, Any] = {"index": i, "raw": raw, "action": "add", "status": "ok", "problems": [], "before": None, "after": None}
    try:
        values = {k: v for k, v in raw.items() if k != "id"} if isinstance(raw, dict) else raw
        fx = _effect.validate_python(values)
    except ValidationError as e:
        problems = _errors(e, f"effects.{i}")
        item |= {"status": "error", "problems": problems}
        return item
    if fx.start_ms is not None and fx.end_ms is not None:
        if fx.end_ms > req.end_ms - req.start_ms:
            item |= {"status": "error", "problems": [{"path": f"effects.{i}.end_ms", "message": "超出這次匯出的片段"}]}
            return item
        fx.start_ms += req.start_ms
        fx.end_ms += req.start_ms
    if err := check_effect(fx, sr):
        item |= {"status": "error", "problems": [{"path": f"effects.{i}.hz", "message": err}]}
        return item
    item["after"] = fx.model_dump(mode="json")
    return item


def _note_items(project: Project, req: ExternalRequest, raws: list[Any]) -> list[dict]:
    ids = [r.get("id") for r in raws if isinstance(r, dict)]
    by_id = {n.id: n for n in project.notes}
    return [_note_item(project, req, i, raw, ids, by_id) for i, raw in enumerate(raws)]


def _note_item(
    project: Project, req: ExternalRequest, i: int, raw: Any, ids: list[Any], by_id: dict[str, Note]
) -> dict:
    item: dict[str, Any] = {"index": i, "raw": raw, "action": "add", "status": "ok", "problems": [], "before": None, "after": None}

    def stop(status: str, message: str, path: str = "") -> dict:
        item["status"] = status
        item["problems"].append({"path": f"notes.{i}{'.' + path if path else ''}", "message": message})
        return item

    try:
        ext = ExternalNote.model_validate(raw)
    except ValidationError as e:
        item |= {"status": "error", "problems": _errors(e, f"notes.{i}")}
        return item
    if ids.count(ext.id) > 1:
        return stop("conflict", f"回覆中 id「{ext.id}」重複", "id")

    # 對應既有音符：送出時就在 context 裡的，或同一請求先前新增的 → 修改。
    scoped = f"{ext.id}@{req.id}"
    existing = None
    if ext.id in by_id and (ext.id in req.context_note_ids or by_id[ext.id].origin == req.id):
        existing = by_id[ext.id]
    elif scoped in by_id:
        existing = by_id[scoped]

    given = ext.model_dump(exclude_unset=True)
    length = req.end_ms - req.start_ms
    for key in ("start_ms", "end_ms"):
        if given.get(key) is not None and given[key] > length:
            return stop("error", f"超出片段長度 {length} ms", key)
    # 片段相對時間 → 原檔時間。位移只在這裡加一次；草稿永遠保存原始的相對時間。
    for key in ("start_ms", "end_ms"):
        if given.get(key) is not None:
            given[key] += req.start_ms

    if existing:
        item["action"] = "modify"
        item["before"] = existing.model_dump(mode="json")
        crosses = existing.start_ms < req.start_ms or existing.end_ms > req.end_ms
        if crosses:
            # 送出的時間已被裁到片段內，不能拿來覆寫真正的延音。
            given.pop("start_ms", None)
            given.pop("end_ms", None)
        changes = {k: v for k, v in given.items() if k != "id" and v is not None}
        if "midi" in changes and changes["midi"] != existing.midi and "string" not in changes:
            changes |= {"string": None, "fret": None}
        base = existing.model_dump()
    else:
        if ext.start_ms is None or ext.end_ms is None:
            return stop("error", "新增的音符缺少起訖時間，請手動補上", "start_ms")
        changes = {k: v for k, v in given.items() if k != "id"}
        base = {"id": scoped if ext.id in by_id else ext.id, "origin": req.id}
        crosses = False

    if (changes.get("string", base.get("string")) is None) != (changes.get("fret", base.get("fret")) is None):
        return stop("error", "string 與 fret 必須同時提供", "string")
    if "review" not in given:
        changes["review"] = True
    try:
        after = Note.model_validate({**base, **changes})
    except ValidationError as e:
        item |= {"status": "error", "problems": _errors(e, f"notes.{i}")}
        return item

    s = project.settings
    if after.fret is not None and after.fret + s.capo > s.max_fret:
        return stop("error", f"第 {after.fret} 格加 Capo {s.capo} 超出最高格 {s.max_fret}", "fret")
    if None not in (after.midi, after.string, after.fret) and after.technique not in PITCH_EXEMPT:
        got = s.open_midi(after.string) + after.fret  # type: ignore[arg-type,operator]
        if got != after.midi:
            return stop("conflict", f"第 {after.string} 弦 {after.fret} 格是 MIDI {got}，與音高 {after.midi} 不符", "fret")
    if after.technique in PITCH_EXEMPT:
        after.review = True

    ignored = {"review", "confidence", "evidence", "edited", "remark"}
    core = lambda n: n.model_dump(exclude=ignored)  # noqa: E731
    if existing and core(existing) == core(after) and (existing.review == after.review or existing.locked):
        item |= {"action": "unchanged", "after": item["before"]}
        return item
    item["after"] = after.model_dump(mode="json")
    if existing and (existing.locked or in_locked_range(existing, project.locked_ranges)):
        return stop("conflict", "這個音已鎖定，請先解除鎖定")
    if in_locked_range(after, project.locked_ranges):
        return stop("conflict", "落在鎖定範圍內")
    if crosses:
        item["problems"].append({"path": f"notes.{i}", "message": "延音跨越選段邊界，已保留原起訖時間，請人工確認"})
        item["after"]["review"] = True
    if after.midi is None:
        item["action"] = "pending"
        item["after"]["review"] = True
    return item


def apply(project: Project, req: ExternalRequest, text: str, accept: list[int], confirm_stale: bool,
          mode: str, sample_rate: int) -> int:
    """在 mutate 內呼叫：以當下的專案重新驗證後才套用。任何一項不合格就整批拒絕。"""
    ev = evaluate(project, req, text, sample_rate)
    if ev["kind"] == "text":
        raise Rejected("純文字不能當成音符或效果套用，可以存成備註")
    if ev["errors"]:
        raise Rejected("回覆未通過驗證，專案內容沒有變更", ev["errors"])
    if ev["stale"] and not confirm_stale:
        raise Rejected("專案在送出後已經改過，請重新比對差異並勾選確認")
    items = {it["index"]: it for it in ev["items"]}
    chosen = [items[i] for i in dict.fromkeys(accept) if i in items]
    if not chosen:
        raise Rejected("沒有選取任何項目")
    if bad := [it for it in chosen if it["status"] != "ok"]:
        raise Rejected("選取的項目裡有錯誤或衝突，專案內容沒有變更", [p for it in bad for p in it["problems"]])

    if req.task == "mix":
        new = [_effect.validate_python(it["after"]) for it in chosen]
        project.effects = [*project.effects, *new] if mode == "append" else new
    else:
        by_id = {n.id: i for i, n in enumerate(project.notes)}
        for it in chosen:
            if it["action"] == "unchanged":
                continue
            note = Note.model_validate({**it["after"], "edited": True})
            if note.id in by_id:
                project.notes[by_id[note.id]] = note
            else:
                project.notes.append(note)
        project.notes.sort(key=lambda n: (n.start_ms, n.midi or 0))
    stored = next(r for r in project.requests if r.id == req.id)
    stored.status, stored.draft_text = "applied", text
    return len(chosen)
