"""Stateful streaming resampler (any rate/channels → 16 kHz mono int16).

PyAV's libswresample keeps filter state between calls, so block edges do
not click the way independent per-block resampling would.
"""

from __future__ import annotations

import av
import numpy as np

from . import SAMPLE_RATE


class StreamResampler:
    def __init__(self, in_rate: int, in_channels: int):
        self.in_rate = int(in_rate)
        self.in_channels = int(in_channels)
        self._passthrough = self.in_rate == SAMPLE_RATE and self.in_channels == 1
        self._layout = "mono" if in_channels == 1 else "stereo"
        self._r = None if self._passthrough else av.AudioResampler(format="s16", layout="mono", rate=SAMPLE_RATE)

    def process(self, block: np.ndarray) -> np.ndarray:
        """``block``: float32 in [-1, 1] or int16, shape (frames,) or (frames, channels)."""
        if block.ndim == 1:
            block = block[:, None]
        if block.shape[1] > 2:
            block = block[:, :2]
        if block.dtype != np.float32:
            block = block.astype(np.float32) / 32768.0
        if self._passthrough:
            return np.clip(block[:, 0] * 32768.0, -32768, 32767).astype(np.int16)
        chans = block.shape[1]
        layout = "mono" if chans == 1 else "stereo"
        # PyAV wants planar float: shape (channels, frames)
        frame = av.AudioFrame.from_ndarray(np.ascontiguousarray(block.T), format="fltp", layout=layout)
        frame.sample_rate = self.in_rate
        out = []
        for f in self._r.resample(frame):
            out.append(f.to_ndarray().reshape(-1))
        if not out:
            return np.zeros(0, dtype=np.int16)
        return np.concatenate(out).astype(np.int16)
