"""專案檔案儲存：暫存後替換、復原、版本快照。"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import threading
import time
from collections import defaultdict
from pathlib import Path
from typing import Any, Callable, TypeVar

from .models import EDITABLE_FIELDS, Project, new_id, now_iso

T = TypeVar("T")
HISTORY_LIMIT = 100


class NotFound(Exception):
    pass


class Rejected(Exception):
    """操作被拒絕，專案內容不變。訊息直接顯示給使用者。"""

    def __init__(self, message: str, details: Any = None):
        super().__init__(message)
        self.details = details


def default_root() -> Path:
    env = os.environ.get("MUSIC_AGENT_HOME")
    return Path(env) if env else Path(__file__).resolve().parent.parent / "workspace"


def write_atomic(path: Path, data: str | bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    raw = data.encode("utf-8") if isinstance(data, str) else data
    with open(tmp, "wb") as f:
        f.write(raw)
        f.flush()
        os.fsync(f.fileno())
    # Windows 上防毒或索引程式可能短暫占用目標檔。
    for attempt in range(10):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if attempt == 9:
                tmp.unlink(missing_ok=True)
                raise
            time.sleep(0.05 * (attempt + 1))


def write_json(path: Path, obj: Any) -> None:
    write_atomic(path, json.dumps(obj, ensure_ascii=False, indent=1))


def digest(obj: Any) -> str:
    raw = json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:20]


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def safe_name(name: str, fallback: str = "music") -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", name).strip(" .")[:80]
    if re.fullmatch(r"(?i)(con|prn|aux|nul|com\d|lpt\d)", cleaned.split(".")[0] or "x"):
        cleaned = f"_{cleaned}"
    return cleaned or fallback


class Store:
    def __init__(self, root: Path | None = None):
        self.root = Path(root) if root else default_root()
        self.projects = self.root / "projects"
        self.projects.mkdir(parents=True, exist_ok=True)
        self._locks: dict[str, threading.RLock] = defaultdict(threading.RLock)

    def lock(self, pid: str) -> threading.RLock:
        return self._locks[pid]

    # ---- 路徑

    def dir(self, pid: str) -> Path:
        if not re.fullmatch(r"p_[0-9a-f]{10}", pid):
            raise NotFound("找不到專案")
        return self.projects / pid

    def cache(self, pid: str) -> Path:
        d = self.dir(pid) / "cache"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def exports(self, pid: str) -> Path:
        d = self.dir(pid) / "exports"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def source_path(self, project: Project) -> Path:
        p = Path(project.source.path)
        return self.dir(project.id) / p if project.source.copied else p

    # ---- 讀寫

    def load(self, pid: str) -> Project:
        path = self.dir(pid) / "project.json"
        if not path.exists():
            raise NotFound("找不到專案")
        return Project.model_validate_json(path.read_text("utf-8"))

    def create(self, project: Project) -> Project:
        write_json(self.dir(project.id) / "project.json", project.model_dump(mode="json"))
        return project

    def mutate(
        self, pid: str, label: str, fn: Callable[[Project], T], *, undoable: bool = True
    ) -> tuple[Project, T]:
        """在鎖內讀取、修改、驗證、寫回。fn 拋例外時磁碟內容完全不變。"""
        with self.lock(pid):
            project = self.load(pid)
            before = {k: v for k, v in project.model_dump(mode="json").items() if k in EDITABLE_FIELDS}
            result = fn(project)
            project = Project.model_validate(project.model_dump(mode="json"))
            after = {k: v for k, v in project.model_dump(mode="json").items() if k in EDITABLE_FIELDS}
            if after != before:
                if undoable:
                    self._push_history(pid, project.revision, label, before)
                project.revision += 1
            project.updated_at = now_iso()
            write_json(self.dir(pid) / "project.json", project.model_dump(mode="json"))
            return project, result

    def list(self) -> list[dict[str, Any]]:
        rows = []
        for path in self.projects.glob("p_*/project.json"):
            try:
                raw = json.loads(path.read_text("utf-8"))
                rows.append(
                    {k: raw[k] for k in ("id", "name", "kind", "updated_at", "revision")}
                    | {
                        "filename": raw["source"]["filename"],
                        "duration_ms": raw["source"]["duration_ms"],
                        "note_count": len(raw["notes"]),
                        "waiting": sum(r["status"] in ("waiting", "draft") for r in raw["requests"]),
                    }
                )
            except (ValueError, KeyError, TypeError):
                rows.append({"id": path.parent.name, "name": path.parent.name, "broken": True, "updated_at": ""})
        return sorted(rows, key=lambda r: r["updated_at"], reverse=True)

    # ---- 復原

    def _history(self, pid: str) -> list[Path]:
        return sorted((self.dir(pid) / "history").glob("*.json"))

    def _push_history(self, pid: str, revision: int, label: str, before: dict) -> None:
        write_json(
            self.dir(pid) / "history" / f"{revision:08d}.json",
            {"revision": revision, "label": label, "fields": before},
        )
        for old in self._history(pid)[:-HISTORY_LIMIT]:
            old.unlink(missing_ok=True)

    def undo_label(self, pid: str) -> str | None:
        items = self._history(pid)
        return json.loads(items[-1].read_text("utf-8"))["label"] if items else None

    def undo(self, pid: str) -> tuple[Project, str]:
        with self.lock(pid):
            items = self._history(pid)
            if not items:
                raise Rejected("沒有可以復原的步驟")
            entry = json.loads(items[-1].read_text("utf-8"))
            project = self._restore(pid, entry["fields"])
            items[-1].unlink()
            return project, entry["label"]

    def _restore(self, pid: str, fields: dict) -> Project:
        raw = self.load(pid).model_dump(mode="json")
        raw.update({k: v for k, v in fields.items() if k in EDITABLE_FIELDS})
        for state in raw["steps"].values():
            if state["status"] == "running":  # 快照可能剛好拍在執行途中
                state |= {"status": "not_started", "message": ""}
        raw["revision"] += 1  # 版本號只增不減，舊的外部回覆才不會誤判為最新
        raw["updated_at"] = now_iso()
        project = Project.model_validate(raw)
        write_json(self.dir(pid) / "project.json", project.model_dump(mode="json"))
        return project

    # ---- 另存版本

    def snapshot(self, pid: str, name: str) -> dict:
        with self.lock(pid):
            project = self.load(pid)
            sid = new_id("v")
            entry = {
                "id": sid,
                "name": name.strip()[:80] or f"版本 {project.revision}",
                "created_at": now_iso(),
                "revision": project.revision,
                "fields": {k: v for k, v in project.model_dump(mode="json").items() if k in EDITABLE_FIELDS},
            }
            write_json(self.dir(pid) / "versions" / f"{sid}.json", entry)
            return {k: v for k, v in entry.items() if k != "fields"}

    def snapshots(self, pid: str) -> list[dict]:
        rows = [json.loads(p.read_text("utf-8")) for p in (self.dir(pid) / "versions").glob("v_*.json")]
        rows.sort(key=lambda r: r["created_at"], reverse=True)
        return [{k: v for k, v in r.items() if k != "fields"} for r in rows]

    def restore_snapshot(self, pid: str, sid: str) -> Project:
        if not re.fullmatch(r"v_[0-9a-f]{10}", sid):
            raise NotFound("找不到版本")
        path = self.dir(pid) / "versions" / f"{sid}.json"
        if not path.exists():
            raise NotFound("找不到版本")
        with self.lock(pid):
            entry = json.loads(path.read_text("utf-8"))
            current = self.load(pid)
            before = {k: v for k, v in current.model_dump(mode="json").items() if k in EDITABLE_FIELDS}
            self._push_history(pid, current.revision, f"還原版本「{entry['name']}」", before)
            return self._restore(pid, entry["fields"])

    def recover_interrupted(self) -> None:
        """啟動時把上次被中斷的「執行中」改成失敗，避免永遠卡住。"""
        for path in self.projects.glob("p_*/project.json"):
            try:
                project = Project.model_validate_json(path.read_text("utf-8"))
            except ValueError:
                continue
            stuck = [s for s in project.steps.values() if s.status == "running"]
            if stuck:
                for s in stuck:
                    s.status, s.message = "failed", "上次執行被中斷，請重新執行"
                write_json(path, project.model_dump(mode="json"))

    def copy_into(self, pid: str, src: Path, filename: str) -> str:
        ext = Path(filename).suffix.lower()
        rel = f"source/original{ext}"
        dst = self.dir(pid) / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), dst)
        return rel
