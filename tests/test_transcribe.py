"""以真正的 Basic Pitch 權重執行。合成音只證明接頭正確，不代表真實錄音的準確率。"""

import numpy as np
import pytest
from conftest import SR, melody

from music_agent.transcribe import TRANSCRIBER, Params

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
