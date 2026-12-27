"""PCM ↔ WAV helpers."""

from __future__ import annotations

import io
import wave

import numpy as np

from . import SAMPLE_RATE


def to_wav(samples: np.ndarray, sample_rate: int = SAMPLE_RATE) -> bytes:
    """Mono int16 samples → WAV file bytes."""
    pcm = np.asarray(samples, dtype=np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sample_rate)
        w.writeframes(pcm.tobytes())
    return buf.getvalue()


def rms_dbfs(samples: np.ndarray) -> float:
    if samples.size == 0:
        return -120.0
    x = samples.astype(np.float32) / 32768.0
    rms = float(np.sqrt(np.mean(x * x)))
    return 20.0 * np.log10(max(rms, 1e-6))


class WavRecorder:
    """Appends live audio to a WAV file (optional "save audio" setting)."""

    def __init__(self, path, sample_rate: int = SAMPLE_RATE):
        self._w = wave.open(str(path), "wb")
        self._w.setnchannels(1)
        self._w.setsampwidth(2)
        self._w.setframerate(sample_rate)

    def write(self, samples: np.ndarray) -> None:
        self._w.writeframes(np.asarray(samples, dtype=np.int16).tobytes())

    def close(self) -> None:
        try:
            self._w.close()
        except Exception:
            pass
