"""Pause-based cutting, on real (synthesised) speech with known pauses."""

import wave
from pathlib import Path

import numpy as np
import pytest

from tarjuman.audio.segmenter import Segmenter

FIXTURE = Path(__file__).parent / "fixtures" / "speech_16k.wav"
# Pauses in the fixture (seconds): sentence ends at ~5.5, ~14.1, ~17.2, then one 17 s sentence.


@pytest.fixture(scope="module")
def speech():
    with wave.open(str(FIXTURE)) as w:
        return np.frombuffer(w.readframes(w.getnframes()), np.int16)


def run(samples, block, **kw):
    seg = Segmenter(**{"pause_ms": 550, "min_s": 1.6, "max_s": 11, "vad_level": 2, **kw})
    out = []
    for i in range(0, len(samples), block):
        out += seg.feed(samples[i : i + block])
    last = seg.flush()
    return out + ([last] if last else [])


@pytest.mark.parametrize("block", [480, 1600, 7000])  # any block size from the sound card
def test_cuts_at_sentence_pauses(speech, block):
    segs = run(speech, block)
    assert len(segs) == 5
    ends = [s.end_s for s in segs[:3]]
    for got, want in zip(ends, [5.5, 14.1, 17.2]):
        assert abs(got - want) < 0.4
    assert not any(s.forced for s in segs)
    assert all(s.duration <= 11.5 for s in segs)


def test_background_noise_does_not_merge_sentences(speech):
    rng = np.random.default_rng(0)
    noisy = (speech.astype(np.float32) + rng.normal(0, 150, len(speech))).clip(-32768, 32767).astype(np.int16)
    assert len(run(noisy, 1600)) == 5


def test_max_length_is_respected(speech):
    segs = run(speech, 1600, max_s=4.0, min_s=1.0)
    assert len(segs) > 5
    assert all(s.duration <= 4.6 for s in segs)


def test_silence_produces_nothing():
    assert run(np.zeros(16000 * 10, np.int16), 480) == []


def test_samples_are_kept_whole(speech):
    segs = run(speech, 480)
    for s in segs:
        assert len(s.samples) == pytest.approx(s.duration * 16000, abs=480)
