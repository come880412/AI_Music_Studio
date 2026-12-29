import json

import numpy as np
import pytest
import soundfile as sf
from conftest import SR, handoff, melody, ok, open_project

from music_agent import dsp
from music_agent.models import Compressor, Gain, HighPass, Limiter, PeakEq


@pytest.fixture(params=[1, 2], ids=["mono", "stereo"])
def take(tmp_path, request):
    y = melody([(0.5 + i * 0.4, 0.38, 45 + i % 12) for i in range(18)], 8)
    y = y[:, None] * np.array([[1.0, 0.6]])[:, : request.param]
    path = tmp_path / "take.wav"
    sf.write(path, y, SR, subtype="PCM_24")
    return path


def export(client, pid, **kw):
    r = ok(client.post(f"/api/projects/{pid}/export", json={"format": "wav", **kw}))
    return r["export"], client.store.exports(pid) / r["export"]["filename"]


def test_bypass_is_bit_identical_and_source_untouched(client, take):
    raw = take.read_bytes()
    pid = open_project(client, take, "mix")["id"]
    rec, path = export(client, pid)
    assert rec["summary"]["bypass"] and path.read_bytes() == raw == take.read_bytes()


def test_effects_keep_length_and_never_clip(client, take):
    pid = open_project(client, take, "mix")["id"]
    ok(client.put(f"/api/projects/{pid}/effects", json={"effects": [
        {"type": "gain", "gain_db": 18}, {"type": "peak_eq", "hz": 200, "gain_db": 12}, {"type": "compressor", "makeup_db": 12}]}))
    rec, path = export(client, pid)
    a, b = sf.info(take), sf.info(path)
    assert (a.frames, a.samplerate, a.channels, a.subtype) == (b.frames, b.samplerate, b.channels, b.subtype)
    y, _ = sf.read(path)
    assert np.all(np.isfinite(y)) and np.abs(y).max() <= 1.0 and rec["summary"]["warnings"]
    rec2, path2 = export(client, pid)
    assert path2 != path


@pytest.mark.parametrize("preset", ["natural", "warm", "bright"])
def test_presets_and_silence(client, tmp_path, preset):
    path = tmp_path / "silence.wav"
    sf.write(path, np.zeros((SR, 2)), SR)
    pid = open_project(client, path, "mix")["id"]
    p = ok(client.post(f"/api/projects/{pid}/steps/measure/run"))
    assert p["measurement"]["peak_dbfs"] is None and "沒有聲音" in p["measurement"]["hints"][0]
    ok(client.put(f"/api/projects/{pid}/effects", json={"preset": preset}))
    pv = ok(client.post(f"/api/projects/{pid}/mix/preview"))
    assert pv["gains"]["original_db"] == pv["gains"]["processed_db"] == 0
    _, out = export(client, pid)
    assert not np.any(sf.read(out)[0])


def test_no_latency_and_filters_do_their_job():
    t = np.arange(SR) / SR
    x = np.zeros((SR, 1))
    x[1000] = 0.5
    for fx in (HighPass(hz=80), PeakEq(hz=1000, gain_db=6), Compressor(), Limiter(ceiling_db=-12)):
        y, _ = dsp.process(x, SR, [fx])
        assert len(y) == len(x) and np.abs(y).argmax() == 1000
    tone = lambda f: 0.2 * np.sin(2 * np.pi * f * t)[:, None]  # noqa: E731
    rms = lambda v: 20 * np.log10(np.sqrt(np.mean(v[SR // 2 :] ** 2)))  # noqa: E731
    gain = lambda f, fx: rms(dsp.process(tone(f), SR, [fx])[0]) - rms(tone(f))  # noqa: E731
    assert abs(gain(1000, PeakEq(hz=1000, q=1, gain_db=6)) - 6) < 0.05
    assert abs(gain(100, HighPass(hz=100)) + 3) < 0.1
    # 峰值 -14 dBFS，門檻 -34、比例 4:1 → 衰減 15 dB
    assert abs(gain(1000, Compressor(threshold_db=-34, ratio=4, attack_ms=1, release_ms=200)) + 15) < 0.7


def test_region_only_changes_inside():
    x = 0.2 * np.sin(np.arange(SR) * 0.1)[:, None]
    y, _ = dsp.process(x, SR, [Gain(gain_db=6, start_ms=300, end_ms=600)])
    a, b = int(0.3 * SR), int(0.6 * SR)
    assert np.array_equal(x[:a], y[:a]) and np.array_equal(x[b:], y[b:])
    assert np.abs(np.diff(y[:, 0])).max() < 0.06


def test_out_of_range_and_unknown_effects_rejected(client, take):
    pid = open_project(client, take, "mix")["id"]
    put = lambda *e: client.put(f"/api/projects/{pid}/effects", json={"effects": list(e)}).status_code  # noqa: E731
    assert put({"type": "gain", "gain_db": 19}) == 422
    assert put({"type": "reverb"}) == 422
    assert put({"type": "highpass", "hz": 30000}) == 409
    assert put({"type": "peak_eq", "q": 0}) == 422
    assert client.store.load(pid).effects == []


def test_external_mix_reply(client, take, stub):
    pid = open_project(client, take, "mix")["id"]
    rid = handoff(client, pid, "propose", 1000, 5000)
    reply = {"schema_version": 1, "request_id": rid, "task": "mix", "warnings": ["請確認低音弦沒有變薄"], "effects": [
        {"type": "highpass", "enabled": True, "hz": 65, "reason": "試減低頻震動"},
        {"type": "vst", "path": "C:/x.dll"},
        {"type": "peak_eq", "hz": 250, "q": 1.0, "gain_db": -1.5, "start_ms": 500, "end_ms": 900}]}
    url = f"/api/projects/{pid}/requests/{rid}"
    ev = ok(client.post(f"{url}/evaluate", json={"text": json.dumps(reply)}))
    assert [i["status"] for i in ev["items"]] == ["ok", "error", "ok"]
    assert client.post(f"{url}/apply", json={"text": json.dumps(reply), "accept": [0, 1]}).status_code == 409
    assert client.store.load(pid).effects == []
    p = ok(client.post(f"{url}/apply", json={"text": json.dumps(reply), "accept": [0, 2]}))
    assert [e["type"] for e in p["effects"]] == ["highpass", "peak_eq"]
    assert (p["effects"][1]["start_ms"], p["effects"][1]["end_ms"]) == (1500, 1900)
    assert client.get(f"{url}/files/json").json()["selected_clip"]["duration_ms"] == 4000
    ok(client.post(f"/api/projects/{pid}/mix/preview"))
    p = ok(client.get(f"/api/projects/{pid}"))
    assert stub.calls == 0 and p["metrics"]["transcribe_runs"] == p["metrics"]["api_calls"] == 0


def test_loudness_matched_preview(client, take):
    pid = open_project(client, take, "mix")["id"]
    ok(client.put(f"/api/projects/{pid}/effects", json={"effects": [{"type": "gain", "gain_db": -6}]}))
    pv = ok(client.post(f"/api/projects/{pid}/mix/preview"))
    assert abs(pv["gains"]["original_db"] + 6) < 0.05 and pv["gains"]["processed_db"] == 0
    assert client.get(f"/api/projects/{pid}/mix/preview/{pv['key']}/processed").status_code == 200


def test_clipping_and_noise_floor(client, tmp_path):
    x = np.concatenate([np.random.default_rng(0).normal(0, 0.001, SR), np.clip(1.5 * np.sin(np.arange(SR) * 0.05), -1, 1)])
    sf.write(tmp_path / "c.wav", x, SR, subtype="PCM_16")
    pid = open_project(client, tmp_path / "c.wav", "mix")["id"]
    p = ok(client.post(f"/api/projects/{pid}/steps/measure/run"))
    assert p["measurement"]["clipping"][0]["start_ms"] >= 1000 and p["measurement"]["noise_floor_dbfs"] is None
    ok(client.patch(f"/api/projects/{pid}", json={"mix": {"noise_start_ms": 0, "noise_end_ms": 900}}))
    p = ok(client.post(f"/api/projects/{pid}/steps/measure/run"))
    assert abs(p["measurement"]["noise_floor_dbfs"] + 60) < 1
