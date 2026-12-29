"""本機 HTTP 介面。GUI 視窗只是這一層的客戶端，核心邏輯都在 workflow。"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from fastapi import Body, FastAPI, File, Form, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError

from . import __version__, dsp, external, media
from .export import export as run_export
from .fretting import candidates, find_issues
from .models import EFFECT_TYPES, EXTERNAL_TASKS, STEPS, Project, Technique, TimeRange
from .storage import NotFound, Rejected, Store, write_json
from .workflow import Workflow

STATIC = Path(__file__).parent / "static"
LOCAL_HOSTS = {"127.0.0.1", "localhost", "testserver"}


def create_app(store: Store | None = None, workflow: Workflow | None = None) -> FastAPI:
    store = store or Store()
    wf = workflow or Workflow(store)
    store.recover_interrupted()
    app = FastAPI(title="Music Agent", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.workflow = wf
    app.state.pick_file = None  # 有桌面視窗時由啟動程式填入
    config_path = store.root / "settings.json"

    def global_cfg() -> dict[str, Any]:
        if config_path.exists():
            return json.loads(config_path.read_text("utf-8"))
        return {"steps": {}, "profiles": {}}

    # ---- 安全：只接受本機來源，避免其他網站的網頁操作這個服務

    @app.middleware("http")
    async def local_only(request: Request, call_next):
        host = urlparse(f"//{request.headers.get('host', '')}").hostname
        origin = request.headers.get("origin")
        if host not in LOCAL_HOSTS or (origin and urlparse(origin).hostname not in LOCAL_HOSTS):
            return JSONResponse({"error": "只接受本機連線"}, 403)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
            "media-src 'self' blob:; object-src 'none'; frame-ancestors 'none'"
        )
        if not request.url.path.startswith("/api/") or request.method != "GET":
            response.headers["Cache-Control"] = "no-cache"
        return response

    @app.exception_handler(Rejected)
    def rejected(_: Request, e: Rejected):
        return JSONResponse({"error": str(e), "details": e.details}, 409)

    @app.exception_handler(NotFound)
    def not_found(_: Request, e: NotFound):
        return JSONResponse({"error": str(e)}, 404)

    @app.exception_handler(ValidationError)
    def invalid(_: Request, e: ValidationError):
        details = external._errors(e)
        return JSONResponse({"error": details[0]["message"] if details else "內容不正確", "details": details}, 422)

    @app.exception_handler(RequestValidationError)
    def bad_request(_: Request, e: RequestValidationError):
        return JSONResponse({"error": "請求格式不正確", "details": [str(x["loc"]) for x in e.errors()]}, 422)

    @app.exception_handler(ValueError)
    def value_error(_: Request, e: ValueError):
        return JSONResponse({"error": str(e)}, 422)

    def view(p: Project) -> dict[str, Any]:
        """回傳給 GUI 的完整狀態。"""
        data = p.model_dump(mode="json")
        cfg = global_cfg()
        data["source"]["missing"] = not store.source_path(p).is_file()
        data["issues"] = find_issues(p.notes, p.settings, p.locked_ranges) if p.kind == "tab" else []
        data["resolved_config"] = {
            s: external.resolve_config(p, s, cfg).model_dump() for s in STEPS[p.kind] if s not in ("import", "export")
        }
        data["undo_label"] = store.undo_label(p.id)
        minutes = p.source.duration_ms / 60000
        data["metrics"]["edit_minutes_per_minute"] = round(p.metrics.edit_seconds / 60 / minutes, 2) if minutes else 0
        data["metrics"]["unplayable"] = sum(i["kind"] == "conflict" for i in data["issues"])
        return data

    # ---- 基本

    @app.get("/api/ping")
    def ping():
        return {"app": "music-agent", "version": __version__}

    @app.get("/api/meta")
    def meta():
        ok, why = wf.transcriber.available()
        try:
            ffmpeg = Path(media.ffmpeg_exe()).name
        except Rejected:
            ffmpeg = None
        effects = {}
        for cls in EFFECT_TYPES:
            schema = cls.model_json_schema()
            effects[schema["properties"]["type"]["const"]] = {
                "label": cls.__doc__,
                "params": {k: v for k, v in schema["properties"].items() if "label" in v},
                "defaults": cls().model_dump(mode="json", exclude={"id"}),
            }
        cfg = global_cfg()
        return {
            "version": __version__,
            "transcriber": {"name": wf.transcriber.name, "available": ok, "message": why},
            "ffmpeg": ffmpeg,
            "native_picker": app.state.pick_file is not None,
            "workspace": str(store.root),
            "steps": STEPS,
            "external_steps": list(EXTERNAL_TASKS),
            "techniques": list(Technique.__args__),  # type: ignore[attr-defined]
            "effects": effects,
            "presets": {k: v["label"] for k, v in dsp.PRESETS.items()},
            "profiles": cfg.get("profiles", {}),
            "prompt_defaults": external.DEFAULTS,
            "variables": external.VARIABLES,
        }

    @app.post("/api/pick-file")
    def pick_file(body: dict = Body()):
        if app.state.pick_file is None:
            raise Rejected("目前沒有桌面視窗，請改用瀏覽器選檔")
        return {"path": app.state.pick_file(body.get("kind", "tab"))}

    # ---- 專案

    async def save_upload(file: UploadFile) -> Path:
        ext = Path(file.filename or "").suffix.lower()
        if ext not in media.ALLOWED:
            raise Rejected("只支援 WAV、MP3、MP4")
        folder = store.root / "incoming"
        folder.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(suffix=ext, dir=folder)
        with os.fdopen(fd, "wb") as out:
            while chunk := await file.read(1 << 20):
                out.write(chunk)
        return Path(name)

    @app.get("/api/projects")
    def projects():
        return store.list()

    @app.post("/api/projects/upload")
    async def upload(kind: str = Form(), name: str = Form(""), file: UploadFile = File()):
        from starlette.concurrency import run_in_threadpool

        tmp = await save_upload(file)
        try:
            return view(await run_in_threadpool(
                wf.import_media, tmp, kind, filename=Path(file.filename or "").name, name=name, move=True))
        finally:
            tmp.unlink(missing_ok=True)

    @app.post("/api/projects/from-path")
    def from_path(body: dict = Body()):
        return view(wf.import_media(Path(body["path"]), body["kind"], name=body.get("name", "")))

    @app.post("/api/projects/import-json")
    async def import_json(file: UploadFile = File()):
        return view(wf.import_json(await file.read()))

    @app.get("/api/projects/{pid}")
    def get_project(pid: str):
        return view(store.load(pid))

    @app.patch("/api/projects/{pid}")
    def patch_project(pid: str, body: dict = Body()):
        return view(wf.update(pid, body))

    @app.post("/api/projects/{pid}/relink-upload")
    async def relink_upload(pid: str, force: bool = Form(False), file: UploadFile = File()):
        tmp = await save_upload(file)
        try:
            return view(wf.relink(pid, tmp, filename=Path(file.filename or "").name, move=True, force=force))
        finally:
            tmp.unlink(missing_ok=True)

    @app.post("/api/projects/{pid}/relink")
    def relink(pid: str, body: dict = Body()):
        return view(wf.relink(pid, Path(body["path"]), force=bool(body.get("force"))))

    @app.post("/api/projects/{pid}/undo")
    def undo(pid: str):
        p, label = store.undo(pid)
        return view(p) | {"undone": label}

    @app.get("/api/projects/{pid}/versions")
    def versions(pid: str):
        return store.snapshots(pid)

    @app.post("/api/projects/{pid}/versions")
    def save_version(pid: str, body: dict = Body()):
        return store.snapshot(pid, body.get("name", ""))

    @app.post("/api/projects/{pid}/versions/{vid}/restore")
    def restore_version(pid: str, vid: str):
        return view(store.restore_snapshot(pid, vid))

    # ---- 編輯與步驟

    @app.post("/api/projects/{pid}/notes")
    def notes(pid: str, body: dict = Body()):
        return view(wf.note_ops(pid, body["ops"]))

    @app.get("/api/projects/{pid}/candidates")
    def note_candidates(pid: str, midi: int):
        return [{"string": s, "fret": f} for s, f in candidates(midi, store.load(pid).settings)]

    @app.post("/api/projects/{pid}/locks")
    def locks(pid: str, body: dict = Body()):
        rng = TimeRange(start_ms=body["start_ms"], end_ms=body["end_ms"])
        return view(wf.set_lock_range(pid, rng, bool(body["locked"])))

    @app.post("/api/projects/{pid}/steps/{step}/run")
    def run(pid: str, step: str, body: dict = Body(default={})):
        return view(wf.run_step(pid, step, global_cfg(), replace_edited=bool(body.get("replace_edited"))))

    @app.post("/api/projects/{pid}/steps/{step}/mark")
    def mark(pid: str, step: str, body: dict = Body()):
        return view(wf.mark(pid, step, body["action"]))

    @app.post("/api/projects/{pid}/advance")
    def advance(pid: str):
        return view(wf.advance(pid, global_cfg()))

    # ---- 每步設定

    @app.put("/api/projects/{pid}/config")
    def put_config(pid: str, body: dict = Body()):
        """scope：selection / project / global。values 為 null 代表還原預設。"""
        step, scope, values = body["step"], body["scope"], body.get("values")
        if step not in {s for v in STEPS.values() for s in v} - {"import", "export"}:
            raise Rejected("這個步驟沒有可調整的設定")
        if values is not None:
            external.check_config_values(step, values)
        if scope == "global":
            cfg = global_cfg()
            cfg.setdefault("steps", {}).pop(step, None)
            if values is not None:
                cfg["steps"][step] = values
            write_json(config_path, cfg)
        elif scope in ("project", "selection"):

            def fn(p: Project) -> None:
                if scope == "project":
                    p.config.pop(step, None)
                    if values is not None:
                        p.config[step] = values
                    return
                sel = p.selection
                p.selection_config = [
                    r for r in p.selection_config
                    if (r["step"], r["start_ms"], r["end_ms"]) != (step, sel.start_ms, sel.end_ms)
                ]
                if values is not None:
                    p.selection_config.append(
                        {"step": step, "start_ms": sel.start_ms, "end_ms": sel.end_ms, "values": values})

            store.mutate(pid, "", fn, undoable=False)
        else:
            raise Rejected("不支援的設定層級")
        if values and values.get("profile") and "prompt_template" in values:
            cfg = global_cfg()
            cfg.setdefault("profiles", {}).setdefault(values["profile"], {})[step] = {
                k: values[k] for k in ("prompt_template", "media") if k in values}
            write_json(config_path, cfg)
        return view(store.load(pid))

    @app.get("/api/projects/{pid}/config/export")
    def export_config(pid: str):
        """設定檔只含環境變數名稱，不含任何金鑰值。"""
        p = store.load(pid)
        body = json.dumps({"global": global_cfg(), "project": p.config}, ensure_ascii=False, indent=1)
        return Response(body, media_type="application/json",
                        headers={"Content-Disposition": "attachment; filename=music-agent-settings.json"})

    # ---- 外部接力

    @app.post("/api/projects/{pid}/requests/preview")
    def preview_request(pid: str, body: dict = Body()):
        return wf.preview_request(pid, body["step"], global_cfg(), body.get("media"))

    @app.post("/api/projects/{pid}/requests")
    def create_request(pid: str, body: dict = Body()):
        return view(wf.create_request(pid, body)[0])

    @app.post("/api/projects/{pid}/requests/{rid}/evaluate")
    def evaluate(pid: str, rid: str, body: dict = Body()):
        return wf.evaluate_reply(pid, rid, body.get("text", ""))

    @app.post("/api/projects/{pid}/requests/{rid}/apply")
    def apply_reply(pid: str, rid: str, body: dict = Body()):
        p, count = wf.apply_reply(
            pid, rid, body["text"], body["accept"], bool(body.get("confirm_stale")), body.get("mode", "replace"))
        return view(p) | {"applied": count}

    @app.post("/api/projects/{pid}/requests/{rid}/remark")
    def remark(pid: str, rid: str, body: dict = Body()):
        return view(wf.save_remark(pid, rid, body["text"]))

    @app.post("/api/projects/{pid}/requests/{rid}/dismiss")
    def dismiss(pid: str, rid: str):
        def fn(p: Project) -> None:
            wf.request(p, rid).status = "dismissed"

        return view(store.mutate(pid, "", fn, undoable=False)[0])

    @app.get("/api/projects/{pid}/requests/{rid}/files/{kind}")
    def request_file(pid: str, rid: str, kind: str):
        body, name, mime = wf.request_file(pid, rid, kind)
        headers = {"Content-Disposition": f"attachment; filename={name}"}
        if isinstance(body, Path):
            return FileResponse(body, media_type=mime, headers=headers)
        return Response(body, media_type=mime, headers=headers)

    @app.post("/api/projects/{pid}/requests/{rid}/folder")
    def request_folder(pid: str, rid: str):
        """把這次要交出去的檔案存到專案資料夾並打開，方便拖進外部工具。"""
        req = wf.request(store.load(pid), rid)
        folder = store.dir(pid) / "handoff" / req.id
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "prompt.txt").write_text(req.prompt, "utf-8")
        for kind in req.media:
            body, name, _ = wf.request_file(pid, rid, kind)
            (folder / name).write_bytes(body.read_bytes() if isinstance(body, Path) else body)
        reveal(folder)
        return {"folder": str(folder)}

    # ---- 媒體

    @app.get("/api/projects/{pid}/audio")
    def audio(pid: str):
        return FileResponse(wf.wav(store.load(pid)), media_type="audio/wav")

    @app.get("/api/projects/{pid}/video")
    def video(pid: str):
        p = store.load(pid)
        if not p.source.has_video:
            raise NotFound("這個素材沒有影像")
        return FileResponse(wf.source(p), media_type="video/mp4")

    @app.get("/api/projects/{pid}/frame")
    def frame(pid: str, ms: int):
        p = store.load(pid)
        if not p.source.has_video:
            raise NotFound("這個素材沒有影像")
        at = max(0, min(ms + p.settings.video_offset_ms, p.source.duration_ms - 1))
        return FileResponse(media.frame_jpg(wf.source(p), store.cache(pid), p.source.sha256, at), media_type="image/jpeg")

    @app.get("/api/projects/{pid}/peaks")
    def peaks(pid: str):
        p = store.load(pid)
        return media.peaks(wf.wav(p), store.cache(pid), p.source.sha256, p.source.audio_stream)

    # ---- 後製

    @app.put("/api/projects/{pid}/effects")
    def effects(pid: str, body: dict = Body()):
        if preset := body.get("preset"):
            if preset not in dsp.PRESETS:
                raise Rejected("沒有這個預設")
            return view(wf.set_effects(pid, dsp.PRESETS[preset]["effects"]))
        return view(wf.set_effects(pid, body["effects"]))

    @app.post("/api/projects/{pid}/mix/preview")
    def mix_preview(pid: str):
        return wf.mix_preview(pid)

    @app.get("/api/projects/{pid}/mix/preview/{key}/{which}")
    def mix_audio(pid: str, key: str, which: str):
        if not re.fullmatch(r"[0-9a-f]{20}", key) or which not in ("original", "processed"):
            raise NotFound("找不到試聽檔")
        path = store.cache(pid) / f"preview_{key}_{which}.wav"
        if not path.exists():
            raise NotFound("試聽檔已過期，請重新產生")
        return FileResponse(path, media_type="audio/wav")

    @app.post("/api/projects/{pid}/mix/vote")
    def vote(pid: str, body: dict = Body()):
        return view(wf.vote(pid, body["choice"]))

    # ---- 匯出

    @app.post("/api/projects/{pid}/export")
    def export(pid: str, body: dict = Body()):
        p, record = run_export(wf, pid, body)
        return view(p) | {"export": record.model_dump(mode="json")}

    @app.get("/api/projects/{pid}/exports/{name}")
    def exported(pid: str, name: str):
        p = store.load(pid)
        if not any(e.filename == name for e in p.exports):
            raise NotFound("找不到這個輸出檔")
        return FileResponse(store.exports(pid) / name, filename=name)

    @app.post("/api/projects/{pid}/reveal")
    def reveal_exports(pid: str):
        store.load(pid)
        reveal(store.exports(pid))
        return {"ok": True}

    @app.get("/")
    def index():
        return FileResponse(STATIC / "index.html")

    app.mount("/", StaticFiles(directory=STATIC), name="static")
    return app


def reveal(folder: Path) -> None:
    if os.environ.get("MUSIC_AGENT_NO_REVEAL"):
        return
    if sys.platform == "win32":
        os.startfile(folder)  # type: ignore[attr-defined]
    else:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(folder)])
