"""Capture audio from a device on a background thread.

The callback receives 16 kHz mono int16 blocks. A capture that fails to open
raises immediately; a capture that dies later (unplugged mic) reports the
error through ``on_error`` and stops.
"""

from __future__ import annotations

import sys
import threading
from collections.abc import Callable

import numpy as np
import sounddevice as sd

from . import SAMPLE_RATE
from .devices import resolve_mic
from .resample import StreamResampler

OnBlock = Callable[[np.ndarray], None]
OnError = Callable[[str], None]

BLOCK_MS = 30


class Capture:
    def __init__(self, device_id: str, on_block: OnBlock, on_error: OnError | None = None):
        self.device_id = device_id
        self._on_block = on_block
        self._on_error = on_error or (lambda msg: None)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._stream: sd.InputStream | None = None
        self.description = ""

    # ------------------------------------------------------------------ mic
    def _start_mic(self) -> None:
        idx = resolve_mic(self.device_id)
        if idx is None:
            raise RuntimeError("Microphone not found. Is it plugged in?")
        info = sd.query_devices(idx)
        api = sd.query_hostapis(info["hostapi"])["name"]
        extra = None
        if sys.platform == "win32" and "WASAPI" in api:
            extra = sd.WasapiSettings(auto_convert=True)

        def callback(indata, frames, time_info, status):  # PortAudio thread
            if self._stop.is_set():
                raise sd.CallbackStop()
            try:
                out = resampler.process(indata.copy())
                if out.size:
                    self._on_block(out)
            except Exception as e:  # never let the audio thread die silently
                self._on_error(f"Audio processing error: {e}")

        # Ask for 16 kHz mono directly; fall back to the device's native format.
        attempts = [(SAMPLE_RATE, 1, extra), (int(info["default_samplerate"]), min(2, info["max_input_channels"]), extra)]
        last_err: Exception | None = None
        for rate, ch, ex in attempts:
            stream = None
            try:
                resampler = StreamResampler(rate, ch)
                stream = sd.InputStream(
                    device=idx,
                    samplerate=rate,
                    channels=ch,
                    dtype="float32",
                    blocksize=int(rate * BLOCK_MS / 1000),
                    extra_settings=ex,
                    callback=callback,
                    finished_callback=self._finished,
                )
                stream.start()
                self._stream = stream
                self.description = f"{info['name']} ({api}, {rate} Hz)"
                return
            except Exception as e:
                last_err = e
                if stream is not None:
                    try:
                        stream.close()
                    except Exception:
                        pass
        raise RuntimeError(f"Could not open the microphone: {last_err}")

    def _finished(self) -> None:
        if not self._stop.is_set():
            self._on_error("The audio device stopped (unplugged or taken by another app).")

    # ------------------------------------------------------------ loopback
    def _run_loopback(self, ready: threading.Event, failure: list) -> None:
        try:
            import soundcard as sc

            try:  # soundcard needs COM on this thread
                import ctypes

                ctypes.windll.ole32.CoInitializeEx(None, 0)
            except Exception:
                pass
            lb_id = self.device_id.split("|", 1)[1]
            mic = sc.get_microphone(lb_id, include_loopback=True)
            rate = 48000
            resampler = StreamResampler(rate, 2)
            block = int(rate * BLOCK_MS / 1000)
            # Two channels: single-channel WASAPI loopback recording is unreliable.
            with mic.recorder(samplerate=rate, channels=2, blocksize=block) as rec:
                self.description = f"{mic.name} (PC sound, {rate} Hz)"
                ready.set()
                while not self._stop.is_set():
                    data = rec.record(numframes=block)
                    out = resampler.process(np.asarray(data, dtype=np.float32))
                    if out.size:
                        self._on_block(out)
        except Exception as e:
            if not ready.is_set():
                failure.append(e)
                ready.set()
            else:
                self._on_error(f"PC-sound capture stopped: {e}")

    # -------------------------------------------------------------- public
    def start(self) -> None:
        self._stop.clear()
        if self.device_id.startswith("loop|"):
            ready = threading.Event()
            failure: list = []
            self._thread = threading.Thread(target=self._run_loopback, args=(ready, failure), name="loopback", daemon=True)
            self._thread.start()
            ready.wait(10)
            if failure:
                raise RuntimeError(f"Could not capture PC sound: {failure[0]}")
        else:
            self._start_mic()

    def stop(self) -> None:
        self._stop.set()
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            self._stream = None
        if self._thread is not None:
            self._thread.join(timeout=2)
            self._thread = None
