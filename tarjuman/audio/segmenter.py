"""Cut continuous speech into utterances at natural pauses.

Why not fixed chunks: cutting every N seconds splits words and sentences;
overlapping chunks fix the split words but repeat phrases on screen. A
khutbah has pauses at clause and verse ends; cutting there keeps every word
in exactly one segment. Unbroken speech is still capped (``max_s``): near
the cap the pause needed to cut shrinks, and at the cap the cut goes into
the quietest moment of the last few seconds.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass

import numpy as np
import webrtcvad

from . import SAMPLE_RATE

FRAME_MS = 30
FRAME = SAMPLE_RATE * FRAME_MS // 1000  # 480 samples


@dataclass
class Segment:
    samples: np.ndarray  # int16 mono 16 kHz
    start_s: float  # seconds since the stream started
    end_s: float
    speech_s: float  # voiced duration inside the segment
    forced: bool = False  # cut by the length cap, not at a pause

    @property
    def duration(self) -> float:
        return len(self.samples) / SAMPLE_RATE


def _frame_db(frame: np.ndarray) -> float:
    x = frame.astype(np.float32) / 32768.0
    return 20.0 * np.log10(max(float(np.sqrt(np.mean(x * x))), 1e-6))


class Segmenter:
    def __init__(
        self,
        *,
        pause_ms: int = 550,
        min_s: float = 1.6,
        max_s: float = 11.0,
        vad_level: int = 2,
        energy_floor_db: float = -52.0,
        preroll_ms: int = 300,
        tail_ms: int = 240,
    ):
        self.vad = webrtcvad.Vad(vad_level)
        self.pause_frames = max(1, pause_ms // FRAME_MS)
        self.min_frames = int(min_s * 1000 / FRAME_MS)
        self.max_frames = int(max_s * 1000 / FRAME_MS)
        self.energy_floor_db = energy_floor_db
        self.tail_frames = max(1, tail_ms // FRAME_MS)
        self._buf = np.zeros(0, dtype=np.int16)
        self._preroll: deque[np.ndarray] = deque(maxlen=max(1, preroll_ms // FRAME_MS))
        self._onset: deque[bool] = deque(maxlen=6)
        self._frames: list[np.ndarray] = []
        self._voiced: list[bool] = []
        self._db: list[float] = []
        self._silence_run = 0
        self._frame_index = 0  # frames consumed since stream start
        self._seg_start_frame = 0
        self.in_speech = False
        self.last_db = -120.0

    # ---------------------------------------------------------------- utils
    def _is_voiced(self, frame: np.ndarray, db: float) -> bool:
        if db < self.energy_floor_db:
            return False
        try:
            return self.vad.is_speech(frame.tobytes(), SAMPLE_RATE)
        except Exception:
            return db > self.energy_floor_db + 10

    def _emit(self, n_frames: int, forced: bool) -> Segment:
        frames = self._frames[:n_frames]
        voiced = self._voiced[:n_frames]
        seg = Segment(
            samples=np.concatenate(frames) if frames else np.zeros(0, dtype=np.int16),
            start_s=self._seg_start_frame * FRAME_MS / 1000,
            end_s=(self._seg_start_frame + n_frames) * FRAME_MS / 1000,
            speech_s=sum(voiced) * FRAME_MS / 1000,
            forced=forced,
        )
        self._frames = self._frames[n_frames:]
        self._voiced = self._voiced[n_frames:]
        self._db = self._db[n_frames:]
        self._seg_start_frame += n_frames
        return seg

    def _quietest_cut(self) -> int:
        """Frame index (within the current segment) of the quietest 150 ms in
        the last third of the segment."""
        n = len(self._db)
        lo = max(self.min_frames, int(n * 0.6))
        best, best_i = 1e9, n
        win = 5
        db = np.array(self._db)
        for i in range(lo, n - win):
            e = float(db[i : i + win].mean())
            if e < best:
                best, best_i = e, i + win // 2
        return best_i

    # -------------------------------------------------------------- driving
    def feed(self, pcm: np.ndarray) -> list[Segment]:
        out: list[Segment] = []
        self._buf = np.concatenate([self._buf, np.asarray(pcm, dtype=np.int16)])
        while len(self._buf) >= FRAME:
            frame, self._buf = self._buf[:FRAME], self._buf[FRAME:]
            seg = self._step(frame)
            if seg is not None:
                out.append(seg)
        return out

    def _step(self, frame: np.ndarray) -> Segment | None:
        db = _frame_db(frame)
        self.last_db = db
        voiced = self._is_voiced(frame, db)
        self._frame_index += 1

        if not self.in_speech:
            self._preroll.append(frame)
            self._onset.append(voiced)
            if sum(self._onset) >= 4:  # 4 of the last 6 frames voiced: speech began
                self.in_speech = True
                pre = list(self._preroll)
                self._frames = pre
                self._voiced = [True] * len(pre)
                self._db = [_frame_db(f) for f in pre]
                self._seg_start_frame = self._frame_index - len(pre)
                self._silence_run = 0
                self._preroll.clear()
                self._onset.clear()
            return None

        self._frames.append(frame)
        self._voiced.append(voiced)
        self._db.append(db)
        self._silence_run = 0 if voiced else self._silence_run + 1
        n = len(self._frames)
        speech_frames = sum(self._voiced)

        # Near the cap, a shorter pause is enough to cut.
        pause_needed = self.pause_frames if n < self.max_frames * 0.7 else max(7, self.pause_frames // 2)

        if self._silence_run >= pause_needed:
            if speech_frames >= self.min_frames:
                keep = n - self._silence_run + min(self._silence_run, self.tail_frames)
                seg = self._emit(keep, forced=False)
                self._end_speech()
                return seg
            if self._silence_run >= max(40, pause_needed * 2):  # 1.2 s of silence after a short utterance
                if speech_frames * FRAME_MS >= 500:
                    keep = n - self._silence_run + min(self._silence_run, self.tail_frames)
                    seg = self._emit(keep, forced=False)
                    self._end_speech()
                    return seg
                self._end_speech()  # a click or a cough: drop it
                return None

        if n >= self.max_frames:
            cut = self._quietest_cut()
            seg = self._emit(cut, forced=True)
            if not any(self._voiced):
                self._end_speech()
            return seg
        return None

    def _end_speech(self) -> None:
        self.in_speech = False
        self._frames, self._voiced, self._db = [], [], []
        self._silence_run = 0
        self._seg_start_frame = self._frame_index

    def flush(self) -> Segment | None:
        """End of stream: emit whatever speech is pending."""
        if self.in_speech and sum(self._voiced) * FRAME_MS >= 500:
            seg = self._emit(len(self._frames), forced=False)
            self._end_speech()
            return seg
        self._end_speech()
        return None
