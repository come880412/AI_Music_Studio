"""所有資料契約。UI 控制項、Prompt schema 與驗證規則都從這裡產生。"""

from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone
from typing import Annotated, Any, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SCHEMA_VERSION = 1

Technique = Literal[
    "hammer_on", "pull_off", "slide", "bend", "vibrato", "harmonic", "palm_mute", "dead"
]
# 這些技巧的實際音高不等於「空弦 + Capo + 格」，只標記待核對，不套用音高公式。
PITCH_EXEMPT: frozenset[str] = frozenset({"bend", "harmonic", "dead"})

ProjectKind = Literal["tab", "mix"]
StepStatus = Literal[
    "not_started", "running", "waiting_input", "needs_review", "done", "stale", "failed"
]
StepMode = Literal["local", "manual", "manual_external", "skip"]

STEPS: dict[str, list[str]] = {
    "tab": ["import", "setup", "analyze", "fingering", "export"],
    "mix": ["import", "measure", "propose", "export"],
}
# 可交給外部模型的步驟 → 回覆的 task 名稱
EXTERNAL_TASKS: dict[str, str] = {
    "analyze": "transcribe",
    "fingering": "fingering",
    "propose": "mix",
}


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}"


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


# ---------------------------------------------------------------- 音符


class Note(Strict):
    """專案內的音符。時間一律為原檔起點算起的整數毫秒，左閉右開。"""

    id: str = Field(default_factory=lambda: new_id("L"), min_length=1, max_length=96)
    start_ms: int = Field(ge=0)
    end_ms: int
    midi: int | None = Field(default=None, ge=0, le=127)
    string: int | None = Field(default=None, ge=1, le=6)
    fret: int | None = Field(default=None, ge=0, le=36)
    technique: Technique | None = None
    confidence: float | None = Field(default=None, ge=0, le=1)
    evidence: str | None = Field(default=None, max_length=60)
    review: bool = False
    locked: bool = False
    edited: bool = False
    remark: str = Field(default="", max_length=500)
    origin: str = "manual"

    @model_validator(mode="after")
    def _times(self) -> "Note":
        if self.start_ms >= self.end_ms:
            raise ValueError("start_ms 必須小於 end_ms")
        return self


class ExternalNote(BaseModel):
    """外部回覆的單一音符。未知值允許 null；時間以片段開頭為 0。"""

    model_config = ConfigDict(extra="ignore", allow_inf_nan=False)

    id: str = Field(min_length=1, max_length=64, description="沿用 context 的 id 代表修改，新 id 代表新增")
    start_ms: int | None = Field(default=None, ge=0, description="片段相對毫秒")
    end_ms: int | None = Field(default=None, ge=0, description="片段相對毫秒，必須大於 start_ms")
    midi: int | None = Field(default=None, ge=0, le=127, description="實際聽到的音高")
    string: int | None = Field(default=None, ge=1, le=6, description="1 是最細弦")
    fret: int | None = Field(default=None, ge=0, le=36, description="相對於 Capo 的格數，0 為空弦")
    technique: Technique | None = None
    confidence: float | None = Field(default=None, ge=0, le=1)
    evidence: str | None = Field(default=None, max_length=60)
    review: bool = True


class NotesReply(BaseModel):
    """外部音符回覆的外層。notes 逐項另行驗證，才能逐項接受。"""

    model_config = ConfigDict(extra="ignore")

    schema_version: Literal[1]
    request_id: str
    task: Literal["transcribe", "fingering"]
    timebase: Literal["clip_ms"]
    notes: list[Any] = Field(max_length=5000)
    warnings: list[str] = []


# ---------------------------------------------------------------- 效果


def _ui(label: str, unit: str = "", step: float = 1, scale: str = "linear", **bounds: float) -> dict:
    return {"label": label, "unit": unit, "step": step, "scale": scale, **bounds}


class EffectBase(Strict):
    id: str = Field(default_factory=lambda: new_id("fx"))
    enabled: bool = True
    reason: str = Field(default="", max_length=400)
    start_ms: int | None = Field(default=None, ge=0, description="作用區間起點，null 為整軌")
    end_ms: int | None = Field(default=None, ge=0, description="作用區間終點，null 為整軌")

    @model_validator(mode="after")
    def _region(self) -> "EffectBase":
        if (self.start_ms is None) != (self.end_ms is None):
            raise ValueError("start_ms 與 end_ms 必須同時填寫或同時為 null")
        if self.start_ms is not None and self.start_ms >= self.end_ms:  # type: ignore[operator]
            raise ValueError("start_ms 必須小於 end_ms")
        return self


class Gain(EffectBase):
    """增益"""

    type: Literal["gain"] = "gain"
    gain_db: float = Field(0, ge=-18, le=18, json_schema_extra=_ui("增益", "dB", 0.5))


class HighPass(EffectBase):
    """高通"""

    type: Literal["highpass"] = "highpass"
    hz: float = Field(65, gt=0, json_schema_extra=_ui("截止頻率", "Hz", 1, "log", ui_min=20, ui_max=1000))


class PeakEq(EffectBase):
    """參數 EQ"""

    type: Literal["peak_eq"] = "peak_eq"
    hz: float = Field(1000, gt=0, json_schema_extra=_ui("中心頻率", "Hz", 1, "log", ui_min=20, ui_max=20000))
    q: float = Field(1.0, ge=0.1, le=12, json_schema_extra=_ui("Q", "", 0.1))
    gain_db: float = Field(0, ge=-12, le=12, json_schema_extra=_ui("增益", "dB", 0.5))


class Compressor(EffectBase):
    """壓縮"""

    type: Literal["compressor"] = "compressor"
    threshold_db: float = Field(-18, ge=-60, le=0, json_schema_extra=_ui("門檻", "dBFS", 0.5))
    ratio: float = Field(2.5, ge=1, le=20, json_schema_extra=_ui("壓縮比", ": 1", 0.1))
    attack_ms: float = Field(15, gt=0, le=500, json_schema_extra=_ui("Attack", "ms", 1, ui_min=1))
    release_ms: float = Field(150, gt=0, le=5000, json_schema_extra=_ui("Release", "ms", 5, ui_min=5, ui_max=2000))
    makeup_db: float = Field(0, ge=0, le=18, json_schema_extra=_ui("補償增益", "dB", 0.5))


class Limiter(EffectBase):
    """輸出限幅"""

    type: Literal["limiter"] = "limiter"
    ceiling_db: float = Field(-1, ge=-12, le=0, json_schema_extra=_ui("上限", "dBFS", 0.1))


EFFECT_TYPES: list[type[EffectBase]] = [Gain, HighPass, PeakEq, Compressor, Limiter]
Effect = Annotated[Union[Gain, HighPass, PeakEq, Compressor, Limiter], Field(discriminator="type")]


class MixReply(BaseModel):
    model_config = ConfigDict(extra="ignore")

    schema_version: Literal[1]
    request_id: str
    task: Literal["mix"]
    effects: list[Any] = Field(max_length=64)
    warnings: list[str] = []


# ---------------------------------------------------------------- 設定


class StepConfig(Strict):
    """每一步可保存的設定。第一版只有手動接力，API 欄位保留但不啟用。"""

    step: str
    mode: StepMode = "local"
    profile: str = Field(default="Gemini Neon", min_length=1, max_length=60)
    model_id: str = Field(default="", max_length=120)
    prompt_template: str = Field(default="", max_length=20000)
    media: list[Literal["clip", "video", "frames", "json"]] = ["clip"]
    endpoint: str = Field(default="", max_length=300)
    api_key_env: str = Field(default="", max_length=80)
    max_api_calls_per_project: int = Field(default=0, ge=0, le=10000)
    auto_retry: Literal[False] = False

    @field_validator("api_key_env")
    @classmethod
    def _env_name(cls, v: str) -> str:
        # 只收環境變數「名稱」，避免有人把金鑰本身貼進設定檔。
        if v and not re.fullmatch(r"[A-Z_][A-Z0-9_]*", v):
            raise ValueError("只能填環境變數名稱（大寫英文、數字、底線），不可填金鑰本身")
        return v

    @field_validator("endpoint")
    @classmethod
    def _no_credentials(cls, v: str) -> str:
        if "@" in v or "?" in v:
            raise ValueError("endpoint 不可包含帳密或查詢參數")
        return v


class TabSettings(Strict):
    tuning: list[int] = Field(default=[40, 45, 50, 55, 59, 64], min_length=6, max_length=6)
    capo: int = Field(default=0, ge=0, le=12)
    max_fret: int = Field(default=20, ge=5, le=36)
    tuning_assumed: bool = True
    capo_assumed: bool = True
    instrument: str = Field(default="木吉他", max_length=60)
    bpm: float | None = Field(default=None, gt=0, le=400)
    time_signature: str | None = Field(default=None, pattern=r"^\d{1,2}/(1|2|4|8|16)$")
    beat_offset_ms: int = Field(default=0, ge=0)
    known_fingering: str = Field(default="", max_length=2000)
    open_strings: Literal["prefer", "neutral", "avoid"] = "neutral"
    max_span: int = Field(default=4, ge=2, le=7)
    video_offset_ms: int = Field(default=0, ge=-60000, le=60000)
    ignore_video: bool = False
    onset_threshold: float = Field(default=0.5, ge=0.05, le=0.95)
    frame_threshold: float = Field(default=0.3, ge=0.05, le=0.95)
    min_note_ms: int = Field(default=100, ge=20, le=2000)

    @field_validator("tuning")
    @classmethod
    def _tuning_range(cls, v: list[int]) -> list[int]:
        if any(not 0 <= m <= 127 for m in v):
            raise ValueError("空弦音必須是 0–127 的 MIDI 數值")
        return v

    def open_midi(self, string: int) -> int:
        """第 string 弦（1 為最細）在 Capo 後的空弦音高。"""
        return self.tuning[6 - string] + self.capo


class MixPrefs(Strict):
    source_type: Literal["guitar", "vocal", "other"] = "guitar"
    pickup: str = Field(default="", max_length=200)
    microphone: str = Field(default="", max_length=200)
    preference: str = Field(default="", max_length=1000)
    noise_start_ms: int | None = Field(default=None, ge=0)
    noise_end_ms: int | None = Field(default=None, ge=0)


class TimeRange(Strict):
    start_ms: int = Field(ge=0)
    end_ms: int

    @model_validator(mode="after")
    def _order(self) -> "TimeRange":
        if self.start_ms >= self.end_ms:
            raise ValueError("起點必須早於終點")
        return self


class PositionHint(TimeRange):
    """軟性提示：這段左手大約在第幾格。"""

    id: str = Field(default_factory=lambda: new_id("hint"))
    fret: int = Field(ge=0, le=24)
    text: str = Field(default="", max_length=200)


# ---------------------------------------------------------------- 專案


class SourceMedia(Strict):
    path: str  # copied=True 時相對於專案資料夾，否則為絕對路徑
    copied: bool
    filename: str
    sha256: str
    size: int
    duration_ms: int
    sample_rate: int
    channels: int
    has_video: bool = False
    fps: float | None = None
    audio_streams: list[str] = []
    audio_stream: int = 0


class StepState(Strict):
    status: StepStatus = "not_started"
    message: str = ""
    source: str = ""  # 本機 / 手動 / 外部模型名稱 / 略過
    options: list[str] = []


class ExternalRequest(Strict):
    id: str
    step: str
    task: str
    profile: str
    created_at: str = Field(default_factory=now_iso)
    revision: int
    source_sha256: str
    start_ms: int
    end_ms: int
    input_hash: str
    prompt: str
    media: list[str] = []
    context_note_ids: list[str] = []
    status: Literal["waiting", "draft", "applied", "dismissed"] = "waiting"
    draft_text: str = ""


class Metrics(Strict):
    api_calls: int = 0
    manual_handoffs: int = 0
    transcribe_runs: int = 0
    edit_seconds: float = 0
    last_edit_at: str | None = None
    blind_votes: list[dict[str, Any]] = []


class ExportRecord(Strict):
    version: int
    format: str
    filename: str
    created_at: str = Field(default_factory=now_iso)
    revision: int
    summary: dict[str, Any] = {}


class Project(Strict):
    schema_version: Literal[1] = 1
    id: str = Field(default_factory=lambda: new_id("p"))
    name: str = Field(min_length=1, max_length=120)
    kind: ProjectKind
    created_at: str = Field(default_factory=now_iso)
    updated_at: str = Field(default_factory=now_iso)
    revision: int = 1
    source: SourceMedia
    selection: TimeRange
    request_text: str = Field(default="", max_length=4000)
    stop_on_doubt: bool = True
    settings: TabSettings = TabSettings()
    notes: list[Note] = []
    locked_ranges: list[TimeRange] = []
    analyzed_ranges: list[TimeRange] = []  # 已辨識過的範圍，縮小選段時不必重跑
    hints: list[PositionHint] = []
    remarks: list[dict[str, Any]] = []
    mix: MixPrefs = MixPrefs()
    effects: list[Effect] = []
    measurement: dict[str, Any] | None = None
    steps: dict[str, StepState] = {}
    config: dict[str, dict[str, Any]] = {}  # 專案層級覆寫
    selection_config: list[dict[str, Any]] = []  # 本次選段覆寫 {start_ms,end_ms,step,values}
    requests: list[ExternalRequest] = []
    metrics: Metrics = Metrics()
    exports: list[ExportRecord] = []


# 復原只回到這些「可編輯內容」；請求紀錄、計數與輸出版本不倒退。
EDITABLE_FIELDS = [
    "selection", "request_text", "stop_on_doubt", "settings", "notes", "locked_ranges", "analyzed_ranges",
    "hints", "remarks", "mix", "effects", "measurement", "steps",
]
