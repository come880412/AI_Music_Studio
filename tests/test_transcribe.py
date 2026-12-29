"""以真正的 Basic Pitch 權重執行。合成音只證明接頭正確，不代表真實錄音的準確率。"""

import numpy as np
import pytest
from conftest import SR, melody

from music_agent.transcribe import TRANSCRIBER, Params, RawNote, merge_sustained

pytestmark = pytest.mark.skipif(not TRANSCRIBER.available()[0], reason="未安裝 Basic Pitch 權重")


@pytest.mark.parametrize("sr", [44100, 48000])
def test_synthetic_melody(sr):
    want = [(0.5, 60), (1.2, 64), (1.9, 67), (2.6, 55)]
    y = melody([(t, 0.65, m) for t, m in want], 3.6, sr)
    got = TRANSCRIBER.transcribe(y[:, None], sr, Params())
    for t, m in want:
        assert any(n.midi == m and abs(n.start_ms - t * 1000) < 60 for n in got), (t, m, got)


def test_two_voices_and_silence():
    y = melody([(0.3, 1.2, 45), (0.3, 1.2, 64)], 2)
    assert {45, 64} <= {n.midi for n in TRANSCRIBER.transcribe(y[:, None], SR, Params())}
    assert TRANSCRIBER.transcribe(np.zeros((SR, 2)), SR, Params()) == []


def test_merge_sustained_keeps_real_repluck():
    """第二次撥弦要留下；延音中途的弱候選要併回，而且結束時間要延長。"""
    y = melody([(0.2, 1.0, 57), (1.2, 1.0, 57)], 2.4)
    times = np.arange(240) / 100
    weak = np.full((240, 88), 0.6)
    notes = [RawNote(200, 700, 57, 0.6), RawNote(700, 1200, 57, 0.4), RawNote(1200, 2100, 57, 0.6)]
    got = merge_sustained(notes, y[:, None], SR, weak, times)
    assert [(n.start_ms, n.end_ms) for n in got] == [(200, 1200), (1200, 2100)]


def test_merge_sustained_respects_strong_onset_and_gap():
    y = melody([(0.2, 2.0, 57)], 2.4)
    times = np.arange(240) / 100
    notes = [RawNote(200, 700, 57, 0.6), RawNote(700, 1200, 57, 0.4)]
    assert len(merge_sustained(notes, y[:, None], SR, np.full((240, 88), 0.9), times)) == 2
    apart = [notes[0], RawNote(900, 1200, 57, 0.4)]
    assert len(merge_sustained(apart, y[:, None], SR, np.full((240, 88), 0.6), times)) == 2
