"""測試素材全部是合成訊號，只驗證工程行為，不代表真實音樂的辨識品質。"""

import os
import socket

os.environ["MUSIC_AGENT_NO_REVEAL"] = "1"

import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

from music_agent import media
from music_agent.server import create_app
from music_agent.storage import Store
from music_agent.transcribe import RawNote
from music_agent.workflow import Workflow

SR = 44100


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """任何對外連線都會讓測試失敗，等同斷網執行。"""
    real = socket.socket.connect

    def guard(self, address):
        if isinstance(address, tuple) and address[0] not in ("127.0.0.1", "::1", "localhost"):
            raise AssertionError(f"出現外部連線：{address}")
        return real(self, address)

    monkeypatch.setattr(socket.socket, "connect", guard)


def pluck(midi: int, seconds: float, sr: int = SR, amp: float = 0.4) -> np.ndarray:
    """以衰減泛音近似撥弦聲。"""
    t = np.arange(int(seconds * sr)) / sr
    f = 440 * 2 ** ((midi - 69) / 12)
    y = sum(np.sin(2 * np.pi * f * k * t) * np.exp(-t * (1.5 + k)) / k for k in range(1, 7) if f * k < sr / 2)
    return amp * y / np.abs(y).max() * np.minimum(1, t / 0.003)


def melody(notes, seconds: float, sr: int = SR) -> np.ndarray:
    y = np.zeros(int(seconds * sr))
    for start, dur, midi in notes:
        p = pluck(midi, dur, sr)
        a = int(start * sr)
        y[a : a + len(p)] += p[: len(y) - a]
    return y


class CountingTranscriber:
    """固定輸出的轉譜器：只用來驗證流程與快取，不驗證辨識。"""

    name, version = "counting", "1"

    def __init__(self, notes=()):
        self.notes, self.calls, self.ok = list(notes), 0, True

    def available(self):
        return self.ok, "" if self.ok else "尚未安裝"

    def transcribe(self, audio, sr, params):
        self.calls += 1
        return list(self.notes)


@pytest.fixture
def stub():
    return CountingTranscriber([RawNote(500 * i, 500 * i + 400, 60 + i % 5, 0.8) for i in range(1, 40)])


@pytest.fixture
def client(tmp_path, stub):
    store = Store(tmp_path / "ws")
    with TestClient(create_app(store, Workflow(store, stub))) as c:
        c.store = store
        yield c


@pytest.fixture
def wav20(tmp_path):
    path = tmp_path / "song.wav"
    sf.write(path, melody([(i * 0.5, 0.45, 60 + i % 5) for i in range(40)], 20), SR, subtype="PCM_16")
    return path


@pytest.fixture(scope="session")
def video(tmp_path_factory):
    """5 秒測試影片：畫面計時器加 440 Hz。"""
    out = tmp_path_factory.mktemp("v") / "clip.mp4"
    media._run(["-y", "-f", "lavfi", "-i", "testsrc=size=320x180:rate=25:duration=5", "-f", "lavfi", "-i",
                "sine=frequency=440:duration=5", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(out)])
    return out


def ok(r):
    assert r.status_code == 200, r.text
    return r.json()


def open_project(client, path, kind="tab"):
    return ok(client.post("/api/projects/from-path", json={"path": str(path), "kind": kind}))


def handoff(client, pid, step="fingering", start=12000, end=14000):
    ok(client.patch(f"/api/projects/{pid}", json={"selection": {"start_ms": start, "end_ms": end}}))
    pv = ok(client.post(f"/api/projects/{pid}/requests/preview", json={"step": step}))
    ok(client.post(f"/api/projects/{pid}/requests", json=pv))
    return pv["request_id"]


def sample_reply(rid, **note):
    return {
        "schema_version": 1, "request_id": rid, "task": "fingering", "timebase": "clip_ms",
        "notes": [{"id": "n01", "start_ms": 100, "end_ms": 600, "midi": 64, "string": 2, "fret": 5, "technique": None,
                   "confidence": 0.72, "evidence": "visual_estimate", "review": True, **note}],
    }
