"""可替換的本機多音轉譜器。

預設實作直接以 onnxruntime 執行 Spotify Basic Pitch 隨套件附帶的 ONNX 權重。
只讀取權重檔，不匯入 basic_pitch 套件本體，因此不需要 TensorFlow、librosa 或 numba。
音符解碼移植自 basic_pitch/note_creation.py（Copyright 2022 Spotify AB, Apache-2.0）。
"""

from __future__ import annotations

import importlib.util
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import numpy as np
from scipy.signal import argrelmax, butter, resample_poly, sosfiltfilt

SR = 22050
HOP = 256
FPS = SR // HOP
WINDOW = SR * 2 - HOP
OVERLAP_FRAMES = 30
MIDI_OFFSET = 21
N_PITCH = 88
ENERGY_TOL = 11
# 同音緊接著再出現時，兩項都偏弱才視為延音。誤刪真音比多留一個候選更難發現，所以從嚴。
SUSTAIN_GAP_MS = 80
SUSTAIN_MAX_RISE_DB = 1.5
SUSTAIN_MAX_ONSET = 0.8


@dataclass(frozen=True)
class RawNote:
    start_ms: int
    end_ms: int
    midi: int
    confidence: float


@dataclass(frozen=True)
class Params:
    onset_threshold: float = 0.5
    frame_threshold: float = 0.3
    min_note_ms: int = 100
    midi_min: int = 40
    midi_max: int = 84


class Transcriber(Protocol):
    name: str
    version: str

    def available(self) -> tuple[bool, str]: ...

    def transcribe(self, audio: np.ndarray, sr: int, params: Params) -> list[RawNote]: ...


def _model_path() -> Path | None:
    spec = importlib.util.find_spec("basic_pitch")
    if not spec or not spec.submodule_search_locations:
        return None
    p = Path(list(spec.submodule_search_locations)[0]) / "saved_models" / "icassp_2022" / "nmp.onnx"
    return p if p.exists() else None


class BasicPitchOnnx:
    name = "Basic Pitch"
    version = "icassp_2022-onnx-2"

    def __init__(self) -> None:
        self._session = None

    def available(self) -> tuple[bool, str]:
        missing = []
        if importlib.util.find_spec("onnxruntime") is None:
            missing.append("onnxruntime")
        if _model_path() is None:
            missing.append("basic-pitch 權重")
        if missing:
            return False, f"尚未安裝：{'、'.join(missing)}"
        return True, "本機 CPU 執行，不需網路"

    def activations(self, audio: np.ndarray, sr: int) -> tuple[np.ndarray, np.ndarray]:
        """回傳 (frames, onsets)，形狀 (時間, 88)。"""
        if self._session is None:
            import onnxruntime as ort

            opts = ort.SessionOptions()
            opts.log_severity_level = 3
            self._session = ort.InferenceSession(
                str(_model_path()), opts, providers=["CPUExecutionProvider"]
            )
        mono = audio.mean(axis=1) if audio.ndim == 2 else audio
        if sr != SR:
            g = math.gcd(sr, SR)
            mono = resample_poly(mono, SR // g, sr // g)
        mono = mono.astype(np.float32)
        overlap = OVERLAP_FRAMES * HOP
        hop = WINDOW - overlap
        padded = np.concatenate([np.zeros(overlap // 2, np.float32), mono])
        note_parts, onset_parts = [], []
        for i in range(0, len(padded), hop):
            w = padded[i : i + WINDOW]
            w = np.pad(w, (0, WINDOW - len(w)))
            note, onset = self._session.run(
                ["StatefulPartitionedCall:1", "StatefulPartitionedCall:2"],
                {"serving_default_input_2:0": w[None, :, None]},
            )
            k = OVERLAP_FRAMES // 2
            note_parts.append(note[0, k:-k])
            onset_parts.append(onset[0, k:-k])
        n = int(len(mono) * FPS / SR)
        return np.concatenate(note_parts)[:n], np.concatenate(onset_parts)[:n]

    def transcribe(self, audio: np.ndarray, sr: int, params: Params) -> list[RawNote]:
        if len(audio) < sr // 20 or not np.any(audio):
            return []
        frames, onsets = self.activations(audio, sr)
        min_len = max(1, round(params.min_note_ms / 1000 * SR / HOP))
        times = frame_times(len(frames))
        out = []
        for a, b, midi, amp in decode_notes(
            frames, onsets, params.onset_threshold, params.frame_threshold,
            min_len, params.midi_min, params.midi_max,
        ):
            s, e = round(times[a] * 1000), round(times[b] * 1000)
            if e > s:
                out.append(RawNote(max(s, 0), e, midi, round(min(1.0, max(0.0, amp)), 3)))
        return merge_sustained(sorted(out, key=lambda n: (n.start_ms, n.midi)), audio, sr, onsets, times)


def merge_sustained(
    notes: list[RawNote], audio: np.ndarray, sr: int, onsets: np.ndarray, times: np.ndarray,
) -> list[RawNote]:
    """把「同音相接、該音高能量沒有上升、起音也弱」的候選併回前一個音。"""
    mono = audio.mean(axis=1) if audio.ndim == 2 else audio
    levels: dict[int, np.ndarray] = {}

    def rise_db(midi: int, start_ms: int) -> float:
        if midi not in levels:
            f = 440 * 2 ** ((midi - 69) / 12)
            band = sosfiltfilt(butter(2, [f * 0.96, f * 1.04], "band", fs=sr, output="sos"), mono)
            k = max(1, sr // 50)
            levels[midi] = np.convolve(band * band, np.ones(k) / k, "same") + 1e-12
        e, i = levels[midi], start_ms * sr // 1000
        before, after = e[max(0, i - sr * 60 // 1000) : i - sr // 100], e[i : i + sr // 10]
        if not len(before) or not len(after):
            return math.inf
        return 10 * math.log10(after.max() / before.min())

    out: list[RawNote] = []
    last: dict[int, int] = {}  # midi → out 的位置
    for n in notes:
        j = last.get(n.midi)
        if j is not None and abs(n.start_ms - out[j].end_ms) <= SUSTAIN_GAP_MS:
            at = int(np.argmin(np.abs(times - n.start_ms / 1000)))
            onset = onsets[max(0, at - 2) : at + 3, n.midi - MIDI_OFFSET].max()
            if onset < SUSTAIN_MAX_ONSET and rise_db(n.midi, n.start_ms) < SUSTAIN_MAX_RISE_DB:
                p = out[j]
                out[j] = RawNote(p.start_ms, max(p.end_ms, n.end_ms), p.midi, max(p.confidence, n.confidence))
                continue
        last[n.midi] = len(out)
        out.append(n)
    return out


def frame_times(n: int) -> np.ndarray:
    annot_frames = FPS * 2
    idx = np.arange(n)
    offset = (HOP / SR) * (annot_frames - WINDOW / HOP) + 0.0018
    return idx * HOP / SR - offset * np.floor(idx / annot_frames)


def _infer_onsets(onsets: np.ndarray, frames: np.ndarray, n_diff: int = 2) -> np.ndarray:
    diffs = []
    for n in range(1, n_diff + 1):
        padded = np.concatenate([np.zeros((n, frames.shape[1])), frames])
        diffs.append(padded[n:] - padded[:-n])
    d = np.maximum(np.min(diffs, axis=0), 0)
    d[:n_diff] = 0
    if d.max() <= 0:
        return onsets
    return np.maximum(onsets, onsets.max() * d / d.max())


def decode_notes(
    frames: np.ndarray, onsets: np.ndarray, onset_thresh: float, frame_thresh: float,
    min_len: int, midi_min: int, midi_max: int,
) -> list[tuple[int, int, int, float]]:
    n_frames = len(frames)
    if n_frames < 3:
        return []
    frames, onsets = frames.copy(), onsets.copy()
    lo, hi = max(0, midi_min - MIDI_OFFSET), min(N_PITCH, midi_max - MIDI_OFFSET + 1)
    for m in (frames, onsets):
        m[:, :lo] = 0
        m[:, hi:] = 0
    onsets = _infer_onsets(onsets, frames)

    peak = np.zeros_like(onsets)
    at = argrelmax(onsets, axis=0)
    peak[at] = onsets[at]
    ts, fs = np.where(peak >= onset_thresh)
    energy = frames.astype(np.float64)
    notes: list[tuple[int, int, int, float]] = []

    def clear(a: int, b: int, f: int) -> None:
        energy[a:b, max(0, f - 1) : f + 2] = 0

    for start, f in zip(ts[::-1], fs[::-1]):
        if start >= n_frames - 1:
            continue
        i, k = start + 1, 0
        while i < n_frames - 1 and k < ENERGY_TOL:
            k = k + 1 if energy[i, f] < frame_thresh else 0
            i += 1
        i -= k
        if i - start <= min_len:
            continue
        clear(start, i, f)
        notes.append((int(start), int(i), int(f) + MIDI_OFFSET, float(frames[start:i, f].mean())))

    # melodia：把沒有明確起音、但仍有能量的音補回來
    while energy.max() > frame_thresh:
        mid, f = np.unravel_index(np.argmax(energy), energy.shape)
        energy[mid, f] = 0
        i, k = mid + 1, 0
        while i < n_frames - 1 and k < ENERGY_TOL:
            k = k + 1 if energy[i, f] < frame_thresh else 0
            clear(i, i + 1, f)
            i += 1
        end = i - 1 - k
        i, k = mid - 1, 0
        while i > 0 and k < ENERGY_TOL:
            k = k + 1 if energy[i, f] < frame_thresh else 0
            clear(i, i + 1, f)
            i -= 1
        start = i + 1 + k
        if end - start <= min_len:
            continue
        notes.append((int(start), int(end), int(f) + MIDI_OFFSET, float(frames[start:end, f].mean())))
    return notes


TRANSCRIBER: Transcriber = BasicPitchOnnx()
