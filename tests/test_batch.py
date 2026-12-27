"""Recording → .srt files, with a fake OpenRouter."""

import asyncio
import shutil
from pathlib import Path

from tarjuman import batch
from tarjuman.openrouter import ChatResult, STTResult
from tarjuman.settings import Settings

FIXTURE = Path(__file__).parent / "fixtures" / "speech_16k.wav"


class Fake:
    def __init__(self):
        self.n = 0

    async def transcribe(self, wav, *, model, **kw):
        self.n += 1
        return STTResult(text=f"جملة رقم {self.n}", cost=0.001, latency=0.01, model=model)

    async def chat(self, messages, *, model, **kw):
        return ChatResult(text="Sentence", cost=0.0001, latency=0.01, model=model)


def test_recording_to_srt(tmp_path):
    src = tmp_path / "khutbah.wav"
    shutil.copy(FIXTURE, src)
    job = batch.new_job("khutbah.wav", ["en", "de"])
    seen = []
    asyncio.run(batch.run(job, src, client=Fake(), settings=Settings(), matcher=None, notify=lambda j: seen.append(j.status)))
    assert job.status == "done", job.message
    assert job.segments == 5 and abs(job.duration_s - 37.5) < 0.5
    assert job.outputs == ["khutbah.ar.srt", "khutbah.en.srt", "khutbah.de.srt", "khutbah.transcript.txt"]
    en = (job.dir / "khutbah.en.srt").read_text(encoding="utf-8")
    assert en.count("-->") == 5 and en.startswith("1\n00:00:00,")
    assert "transcribing" in seen and seen[-1] == "done"
    assert not src.exists()  # upload removed afterwards


def test_bad_file_reports_error(tmp_path):
    src = tmp_path / "x.mp3"
    src.write_bytes(b"not audio at all")
    job = batch.new_job("x.mp3", ["en"])
    asyncio.run(batch.run(job, src, client=Fake(), settings=Settings(), matcher=None, notify=lambda j: None))
    assert job.status == "error" and job.message
