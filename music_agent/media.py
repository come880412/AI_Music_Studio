"""解碼、裁切、影格與波形。全部在本機以 FFmpeg / soundfile 完成。"""

from __future__ import annotations

import io
import json
import os
import re
import shutil
import subprocess
import zipfile
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import numpy as np
import soundfile as sf

from .storage import Rejected, write_atomic, write_json

ALLOWED = {".wav", ".mp3", ".mp4"}


@lru_cache
def ffmpeg_exe() -> str:
    if env := os.environ.get("MUSIC_AGENT_FFMPEG"):
        return env
    if found := shutil.which("ffmpeg"):
        return found
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except (ImportError, RuntimeError) as e:
        raise Rejected("找不到 FFmpeg。請重新執行 start.bat 安裝依賴，或自行安裝 FFmpeg。") from e


def _run(args: list[str], check: bool = True) -> subprocess.CompletedProcess:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    p = subprocess.run(
        [ffmpeg_exe(), "-hide_banner", "-nostdin", *args], capture_output=True, creationflags=flags
    )
    if check and p.returncode != 0:
        tail = p.stderr.decode("utf-8", "replace").strip().splitlines()[-1:]
        raise Rejected(f"FFmpeg 處理失敗：{tail[0] if tail else '未知錯誤'}")
    return p


@dataclass
class Info:
    duration_ms: int
    sample_rate: int
    channels: int
    has_video: bool = False
    fps: float | None = None
    audio_streams: list[str] = field(default_factory=list)


def probe(path: Path) -> Info:
    if path.suffix.lower() not in ALLOWED:
        raise Rejected("只支援 WAV、MP3、MP4")
    if path.suffix.lower() == ".wav":
        try:
            i = sf.info(str(path))
        except (sf.LibsndfileError, RuntimeError) as e:
            raise Rejected("無法讀取這個 WAV 檔，檔案可能損壞") from e
        if i.frames == 0:
            raise Rejected("這個 WAV 沒有任何取樣")
        return Info(i.frames * 1000 // i.samplerate, i.samplerate, i.channels, audio_streams=["WAV"])

    err = _run(["-i", str(path)], check=False).stderr.decode("utf-8", "replace")
    dur = re.search(r"Duration: (\d+):(\d+):(\d+(?:\.\d+)?)", err)
    audio = re.findall(r"Stream #0:\d+.*?: Audio: (.+)", err)
    video = [v for v in re.findall(r"Stream #0:\d+.*?: Video: (.+)", err) if "attached pic" not in v]
    if not dur or not audio:
        raise Rejected("檔案裡找不到可用的音訊")
    h, m, s = dur.groups()
    sr = re.search(r"(\d+) Hz", audio[0])
    fps = re.search(r"([\d.]+) fps", video[0]) if video else None
    return Info(
        duration_ms=int((int(h) * 3600 + int(m) * 60 + float(s)) * 1000),
        sample_rate=int(sr.group(1)) if sr else 44100,
        channels=1 if "mono" in audio[0] else 2,
        has_video=bool(video),
        fps=float(fps.group(1)) if fps else None,
        audio_streams=[a.strip() for a in audio],
    )


def analysis_wav(source: Path, cache: Path, sha: str, stream: int = 0) -> Path:
    """回傳與原檔時間對齊的 WAV。WAV 來源直接使用原檔。"""
    if source.suffix.lower() == ".wav":
        return source
    out = cache / f"decoded_{sha[:16]}_{stream}.wav"
    if not out.exists():
        tmp = out.with_suffix(".part.wav")
        # first_pts=0：音軌比影片晚開始時補靜音，保留原始時間對應。
        _run(["-y", "-i", str(source), "-map", f"0:a:{stream}", "-vn",
              "-af", "aresample=async=1:first_pts=0", "-c:a", "pcm_s16le", str(tmp)])
        os.replace(tmp, out)
    return out


def read_range(wav: Path, start_ms: int, end_ms: int) -> tuple[np.ndarray, int]:
    """讀取 [start, end)，回傳 (frames, channels) float64 與取樣率。"""
    with sf.SoundFile(str(wav)) as f:
        sr = f.samplerate
        a = min(round(start_ms * sr / 1000), f.frames)
        b = min(round(end_ms * sr / 1000), f.frames)
        f.seek(a)
        return f.read(b - a, dtype="float64", always_2d=True), sr


def clip_wav(wav: Path, start_ms: int, end_ms: int) -> bytes:
    data, sr = read_range(wav, start_ms, end_ms)
    buf = io.BytesIO()
    sf.write(buf, data, sr, format="WAV", subtype="PCM_16")
    return buf.getvalue()


def clip_mp4(source: Path, cache: Path, key: str, start_ms: int, end_ms: int, stream: int) -> Path:
    out = cache / f"clip_{key}.mp4"
    if not out.exists():
        tmp = out.with_suffix(".part.mp4")
        _run(["-y", "-ss", f"{start_ms / 1000:.3f}", "-i", str(source), "-t", f"{(end_ms - start_ms) / 1000:.3f}",
              "-map", "0:v:0", "-map", f"0:a:{stream}", "-map_metadata", "-1", "-map_chapters", "-1",
              "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
              "-vf", "scale='min(1280,iw)':-2", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(tmp)])
        os.replace(tmp, out)
    return out


def frame_jpg(source: Path, cache: Path, sha: str, at_ms: int) -> Path:
    out = cache / "frames" / f"{sha[:12]}_{at_ms}.jpg"
    if not out.exists():
        out.parent.mkdir(exist_ok=True)
        p = _run(["-ss", f"{max(at_ms, 0) / 1000:.3f}", "-i", str(source), "-frames:v", "1", "-q:v", "3",
                  "-vf", "scale='min(960,iw)':-2", "-f", "image2pipe", "-c:v", "mjpeg", "-"])
        if not p.stdout:
            raise Rejected("這個時間點沒有畫面")
        write_atomic(out, p.stdout)
    return out


def frame_times(start_ms: int, end_ms: int, count: int = 8) -> list[int]:
    """均勻取樣的片段相對時間（毫秒）。"""
    n = max(2, min(count, max(2, (end_ms - start_ms) // 125)))
    return [round((end_ms - start_ms) * (i + 0.5) / n) for i in range(n)]


def frames_zip(source: Path, cache: Path, sha: str, start_ms: int, end_ms: int, offset_ms: int) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
        for t in frame_times(start_ms, end_ms):
            jpg = frame_jpg(source, cache, sha, start_ms + t + offset_ms)
            z.writestr(f"frame_{t:06d}ms.jpg", jpg.read_bytes())
    return buf.getvalue()


def peaks(wav: Path, cache: Path, sha: str, stream: int, buckets: int = 2400) -> list[float]:
    out = cache / f"peaks_{sha[:16]}_{stream}.json"
    if out.exists():
        return json.loads(out.read_text("utf-8"))
    with sf.SoundFile(str(wav)) as f:
        size = max(1, -(-f.frames // buckets))
        vals = [
            round(float(np.abs(b).max()), 4) if len(b) else 0.0
            for b in f.blocks(blocksize=size, dtype="float32", always_2d=True)
        ]
    write_json(out, vals)
    return vals
