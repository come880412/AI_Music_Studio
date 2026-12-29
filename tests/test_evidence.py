"""採譜證據工具。合成音只證明量測正確，不代表真實錄音的涵蓋率。"""

import importlib.util
from pathlib import Path

import pytest
import soundfile as sf
from conftest import SR, melody

spec = importlib.util.spec_from_file_location(
    "evidence", Path(__file__).resolve().parents[1] / "tools" / "agent_transcribe" / "evidence.py")
ev = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ev)

NOTES = [(0.3, 45), (0.8, 57), (1.3, 64), (1.8, 57)]


@pytest.fixture
def clip(tmp_path):
    path = tmp_path / "clip.wav"
    sf.write(path, melody([(t, 0.9, m) for t, m in NOTES], 3.0), SR)
    return path


def test_pack_finds_attacks_and_pitches(clip, tmp_path):
    marks = ev.pack(clip, tmp_path / "out", 0, {})
    for t, m in NOTES:
        near = [o for o in marks if abs(o["ms"] - t * 1000) < 40]
        assert near, (t, marks)
        assert m in [c["midi"] for c in near[0]["candidates"]]
    assert "A2" in (tmp_path / "out" / "evidence.md").read_text("utf-8")


def test_check_flags_note_that_is_not_there(clip):
    notes, _ = ev.parse_draft("300 4.1\n", 0)
    assert "<-" in ev.check(ev.load(clip), notes)[0]
    assert notes[0]["confidence"] == 0.5


def test_silence_has_no_attacks():
    assert ev.onsets(ev.np.zeros(SR)) == []


def test_check_builds_result_from_draft(clip):
    notes, doubts = ev.parse_draft("# 尾音不確定\n300 5.0\n800 3.2?\n", 0)
    assert [(n["midi"], n["string"], n["fret"]) for n in notes] == [(45, 5, 0), (57, 3, 2)]
    assert doubts == ["尾音不確定"]
    x = ev.load(clip)
    report = ev.check(x, notes)
    assert len(report) == 2 and "A2" in report[0]
    assert all(n["start_ms"] < n["end_ms"] <= 3001 for n in notes)
    assert notes[1]["confidence"] < notes[0]["confidence"]


@pytest.mark.parametrize("bad", ["300", "300 7.0", "300 5", "abc 5.0", "300 5.0 5.2"])
def test_bad_draft_is_rejected(bad):
    with pytest.raises(SystemExit, match="第 1 行"):
        ev.parse_draft(bad, 0)


def test_note_end_follows_damping(tmp_path):
    x = melody([(0.2, 0.8, 57)], 2.5)
    assert abs(ev.note_end(x, 200, 57, 2500) - 1000) < 80
