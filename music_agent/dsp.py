"""量測與效果處理。零延遲、樣本數不變，全部以 NumPy / SciPy 完成。"""

from __future__ import annotations

import math
import warnings
from pathlib import Path

import numpy as np
import pyloudnorm
import soundfile as sf
from scipy.ndimage import minimum_filter1d, uniform_filter1d
from scipy.signal import butter, sosfilt

from .models import Compressor, EffectBase, Gain, HighPass, Limiter, PeakEq

SAFETY_DB = -0.1
FADE_MS = 10
BLOCK = 32

PRESETS: dict[str, dict] = {
    "original": {"label": "原音", "effects": []},
    "natural": {
        "label": "自然",
        "effects": [
            {"type": "highpass", "hz": 65, "reason": "減少低頻震動與碰撞聲"},
            {"type": "peak_eq", "hz": 280, "q": 1.0, "gain_db": -1.5, "reason": "減少混濁感"},
            {"type": "compressor", "threshold_db": -20, "ratio": 2, "attack_ms": 25, "release_ms": 180,
             "reason": "輕微拉近大小聲"},
            {"type": "limiter", "ceiling_db": -1, "reason": "避免輸出削波"},
        ],
    },
    "warm": {
        "label": "溫暖",
        "effects": [
            {"type": "highpass", "hz": 55, "reason": "減少低頻震動"},
            {"type": "peak_eq", "hz": 180, "q": 0.8, "gain_db": 2, "reason": "增加琴身厚度，過多會混濁"},
            {"type": "peak_eq", "hz": 3800, "q": 0.9, "gain_db": -2.5, "reason": "柔化撥弦與刺耳感"},
            {"type": "compressor", "threshold_db": -22, "ratio": 2.5, "attack_ms": 20, "release_ms": 200,
             "reason": "讓延音更平均"},
            {"type": "limiter", "ceiling_db": -1, "reason": "避免輸出削波"},
        ],
    },
    "bright": {
        "label": "明亮",
        "effects": [
            {"type": "highpass", "hz": 80, "reason": "清理低頻，低音弦可能變薄"},
            {"type": "peak_eq", "hz": 300, "q": 1.0, "gain_db": -2, "reason": "減少混濁感"},
            {"type": "peak_eq", "hz": 5000, "q": 0.7, "gain_db": 2.5, "reason": "增加撥弦清晰度，也會凸顯摩擦聲"},
            {"type": "limiter", "ceiling_db": -1, "reason": "避免輸出削波"},
        ],
    },
}


def to_db(x: float) -> float | None:
    return round(20 * math.log10(x), 2) if x > 0 else None


def from_db(db: float) -> float:
    return 10 ** (db / 20)


# ---------------------------------------------------------------- 效果


def _peak_sos(hz: float, q: float, gain_db: float, sr: int) -> np.ndarray:
    a = 10 ** (gain_db / 40)
    w = 2 * math.pi * hz / sr
    alpha = math.sin(w) / (2 * q)
    b = [1 + alpha * a, -2 * math.cos(w), 1 - alpha * a]
    c = [1 + alpha / a, -2 * math.cos(w), 1 - alpha / a]
    return np.array([[*(v / c[0] for v in b), *(v / c[0] for v in c)]])


def _compress(x: np.ndarray, sr: int, fx: Compressor) -> np.ndarray:
    n = len(x)
    level = np.abs(x).max(axis=1)
    pad = -n % BLOCK
    blocks = np.pad(level, (0, pad)).reshape(-1, BLOCK).max(axis=1)
    db = 20 * np.log10(np.maximum(blocks, 1e-9))
    over = db - fx.threshold_db
    knee = 6.0
    soft = np.where(over <= -knee / 2, 0, np.where(over >= knee / 2, over, (over + knee / 2) ** 2 / (2 * knee)))
    target = soft * (1 / fx.ratio - 1)
    att = math.exp(-BLOCK / (sr * fx.attack_ms / 1000))
    rel = math.exp(-BLOCK / (sr * fx.release_ms / 1000))
    gain, g = [], 0.0
    for t in target.tolist():
        k = att if t < g else rel
        g = k * g + (1 - k) * t
        gain.append(g)
    centers = np.arange(len(gain)) * BLOCK + BLOCK / 2
    curve = np.interp(np.arange(n), centers, gain) + fx.makeup_db
    return x * (10 ** (curve / 20))[:, None]


def _limit(x: np.ndarray, sr: int, ceiling: float) -> np.ndarray:
    peak = np.abs(x).max(axis=1)
    if peak.max(initial=0) <= ceiling:
        return x
    need = np.minimum(1.0, ceiling / np.maximum(peak, 1e-12))
    size = 2 * max(1, int(sr * 0.004)) + 1
    # 先取視窗最小值再平均，保證每個樣本都不超過上限，且不產生延遲。
    curve = uniform_filter1d(minimum_filter1d(need, size, mode="nearest"), size, mode="nearest")
    return np.clip(x * curve[:, None], -ceiling, ceiling)


def _apply(x: np.ndarray, sr: int, fx: EffectBase) -> np.ndarray:
    if isinstance(fx, Gain):
        return x * from_db(fx.gain_db)
    if isinstance(fx, HighPass):
        return sosfilt(butter(2, fx.hz, "highpass", fs=sr, output="sos"), x, axis=0)
    if isinstance(fx, PeakEq):
        return sosfilt(_peak_sos(fx.hz, fx.q, fx.gain_db, sr), x, axis=0)
    if isinstance(fx, Compressor):
        return _compress(x, sr, fx)
    if isinstance(fx, Limiter):
        return _limit(x, sr, from_db(fx.ceiling_db))
    raise TypeError(f"未支援的效果：{type(fx).__name__}")


def _region_mask(n: int, sr: int, fx: EffectBase) -> np.ndarray | None:
    if fx.start_ms is None or fx.end_ms is None:
        return None
    a, b = round(fx.start_ms * sr / 1000), min(round(fx.end_ms * sr / 1000), n)
    mask = np.zeros(n)
    if b <= a:
        return mask
    fade = min(int(sr * FADE_MS / 1000), (b - a) // 2)
    mask[a:b] = 1
    if fade:
        ramp = np.linspace(0, 1, fade, endpoint=False)
        if a > 0:
            mask[a : a + fade] = ramp
        if b < n:
            mask[b - fade : b] = ramp[::-1]
    return mask


def check_effect(fx: EffectBase, sr: int) -> str | None:
    """與取樣率有關、型別本身無法檢查的限制。"""
    hz = getattr(fx, "hz", None)
    if hz is not None and hz >= sr / 2:
        return f"頻率 {hz:g} Hz 必須低於 Nyquist（{sr / 2:g} Hz）"
    return None


def process(x: np.ndarray, sr: int, effects: list[EffectBase]) -> tuple[np.ndarray, list[str]]:
    """依序套用啟用的效果。全旁通時原樣回傳。"""
    active = [e for e in effects if e.enabled]
    if not active:
        return x, []
    notes: list[str] = []
    y = x
    for fx in active:
        if err := check_effect(fx, sr):
            raise ValueError(err)
        wet = _apply(y, sr, fx)
        mask = _region_mask(len(y), sr, fx)
        y = wet if mask is None else y + (wet - y) * mask[:, None]
    if not np.all(np.isfinite(y)):
        raise ValueError("處理結果含有 NaN 或 Inf，已中止")
    if np.abs(y).max(initial=0) > 1.0:
        y = _limit(y, sr, from_db(SAFETY_DB))
        notes.append(f"處理後超過數位滿刻度，已自動加上 {SAFETY_DB} dBFS 安全限幅")
    return y, notes


# ---------------------------------------------------------------- 量測


def loudness(x: np.ndarray, sr: int) -> tuple[float | None, str]:
    """整合響度 (LUFS)。太短或無聲時退回 RMS，並標明是近似值。"""
    if len(x) >= sr * 0.4 and np.any(x):
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            value = pyloudnorm.Meter(sr).integrated_loudness(x[:, :2])
        if math.isfinite(value):
            return round(float(value), 2), "LUFS"
    return to_db(float(np.sqrt(np.mean(x**2))) if len(x) else 0), "RMS"


def clip_regions(x: np.ndarray, sr: int, limit: int = 200) -> list[dict]:
    """連續三個以上樣本貼在滿刻度附近，視為疑似削波。"""
    hot = np.concatenate([[False], (np.abs(x) >= 0.999).any(axis=1), [False]])
    edges = np.flatnonzero(np.diff(hot.astype(np.int8)))
    out: list[dict] = []
    for a, b in zip(edges[::2], edges[1::2]):
        if b - a < 3:
            continue
        start, end = int(a * 1000 / sr), int(math.ceil(b * 1000 / sr))
        if out and start - out[-1]["end_ms"] < 50:
            out[-1]["end_ms"] = end
        elif len(out) < limit:
            out.append({"start_ms": start, "end_ms": end})
    return out


def measure(x: np.ndarray, sr: int, noise: tuple[int, int] | None = None) -> dict:
    peak = to_db(float(np.abs(x).max(initial=0)))
    rms = to_db(float(np.sqrt(np.mean(x**2))) if len(x) else 0)
    loud, unit = loudness(x, sr)
    clips = clip_regions(x, sr)
    floor = None
    hints = []
    if noise:
        seg = x[round(noise[0] * sr / 1000) : round(noise[1] * sr / 1000)]
        floor = to_db(float(np.sqrt(np.mean(seg**2)))) if len(seg) else None
    if peak is None:
        hints.append("整段沒有聲音，請檢查錄音輸入與匯出設定")
    elif peak < -30:
        hints.append("音量非常小。請先檢查錄音訊號與輸入增益；放大音量也會一起放大底噪，不等於修復")
    if clips:
        hints.append(f"有 {len(clips)} 處疑似削波。這類失真無法靠 EQ 或限幅還原，建議重錄")
    if floor is not None and rms is not None and rms - floor < 20:
        hints.append("底噪與演奏音量相差不到 20 dB，壓縮或增益會讓底噪更明顯")
    return {
        "sample_rate": sr,
        "channels": x.shape[1],
        "samples": len(x),
        "duration_ms": len(x) * 1000 // sr,
        "peak_dbfs": peak,
        "rms_dbfs": rms,
        "loudness": loud,
        "loudness_unit": unit,
        "clipping": clips,
        "noise_floor_dbfs": floor,
        "hints": hints,
    }


def match_gains(a: np.ndarray, b: np.ndarray, sr: int) -> dict:
    """等響度試聽補償：只把較大聲的一方降下來，不影響匯出。"""
    la, ua = loudness(a, sr)
    lb, ub = loudness(b, sr)
    if ua != ub:  # 兩邊尺度不同就都改用 RMS
        la, lb = (to_db(float(np.sqrt(np.mean(v**2)))) for v in (a, b))
        ua = "RMS"
    if la is None or lb is None:
        return {"original_db": 0.0, "processed_db": 0.0, "unit": ua, "approximate": True}
    target = min(la, lb)
    return {
        "original_db": round(target - la, 2),
        "processed_db": round(target - lb, 2),
        "original_loudness": la,
        "processed_loudness": lb,
        "unit": ua,
        "approximate": ua == "RMS",
    }


def read_all(path: Path) -> tuple[np.ndarray, int, str]:
    with sf.SoundFile(str(path)) as f:
        return f.read(dtype="float64", always_2d=True), f.samplerate, f.subtype
