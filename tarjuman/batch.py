"""Recording → subtitle files (.srt per language, plus a transcript).

The same steps as live (pause-based cuts, speech-to-text, Quran/hadith
recognition, translation), run over a file as fast as the API allows.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

import av
import numpy as np

from . import languages, paths
from .audio import SAMPLE_RATE
from .audio.segmenter import Segment, Segmenter
from .audio.wav import to_wav
from .openrouter import OpenRouter, OpenRouterError
from .pipeline import translate_line
from .references import Analysis, ReferenceMatcher
from .settings import Settings
from .srt import to_srt
from .transcriber import Transcriber
from .translator import Translator

STT_PARALLEL = 4
TR_PARALLEL = 6


@dataclass
class BatchJob:
    id: str
    filename: str
    languages: list[str]
    status: str = "queued"  # queued | decoding | transcribing | translating | done | error
    progress: float = 0.0
    message: str = ""
    duration_s: float = 0.0
    segments: int = 0
    cost: float = 0.0
    outputs: list[str] = field(default_factory=list)
    created: float = field(default_factory=time.time)

    @property
    def dir(self) -> Path:
        return paths.BATCH_DIR / self.id

    def as_dict(self) -> dict:
        return {
            "id": self.id,
            "filename": self.filename,
            "languages": self.languages,
            "status": self.status,
            "progress": round(self.progress, 3),
            "message": self.message,
            "duration_s": round(self.duration_s),
            "segments": self.segments,
            "cost": round(self.cost, 4),
            "outputs": self.outputs,
            "created": self.created,
        }


def new_job(filename: str, langs: list[str]) -> BatchJob:
    job = BatchJob(id=uuid.uuid4().hex[:12], filename=filename, languages=langs)
    job.dir.mkdir(parents=True, exist_ok=True)
    return job


def decode(path: Path) -> np.ndarray:
    """Any audio/video file → 16 kHz mono int16."""
    out = []
    with av.open(str(path)) as container:
        stream = next((s for s in container.streams if s.type == "audio"), None)
        if stream is None:
            raise RuntimeError("This file has no audio track.")
        resampler = av.AudioResampler(format="s16", layout="mono", rate=SAMPLE_RATE)
        for frame in container.decode(stream):
            for f in resampler.resample(frame):
                out.append(f.to_ndarray().reshape(-1))
        for f in resampler.resample(None):
            out.append(f.to_ndarray().reshape(-1))
    if not out:
        raise RuntimeError("Could not read any audio from this file.")
    return np.concatenate(out).astype(np.int16)


def segment_all(samples: np.ndarray, s: Settings) -> list[Segment]:
    seg = Segmenter(pause_ms=s.pause_ms, min_s=s.min_segment_s, max_s=s.max_segment_s, vad_level=s.vad_level)
    out: list[Segment] = []
    step = SAMPLE_RATE  # feed 1 s at a time
    for i in range(0, len(samples), step):
        out.extend(seg.feed(samples[i : i + step]))
    last = seg.flush()
    if last is not None:
        out.append(last)
    return out


_SAFE = re.compile(r"[^A-Za-z0-9_\-\u0600-\u06FF]+")


async def run(job: BatchJob, src: Path, *, client: OpenRouter, settings: Settings, matcher: ReferenceMatcher | None, notify) -> None:
    try:
        job.status, job.message = "decoding", "Reading the audio…"
        notify(job)
        samples = await asyncio.to_thread(decode, src)
        job.duration_s = len(samples) / SAMPLE_RATE
        segments = await asyncio.to_thread(segment_all, samples, settings)
        job.segments = len(segments)
        if not segments:
            raise RuntimeError("No speech found in this file.")

        # 1. Speech → text (parallel)
        job.status, job.message = "transcribing", f"Transcribing {len(segments)} parts…"
        notify(job)
        transcriber = Transcriber(client, settings.stt_model, settings.dialect_hint)
        texts: list[str] = [""] * len(segments)
        sem = asyncio.Semaphore(STT_PARALLEL)
        done = 0

        async def stt(i: int, seg: Segment) -> None:
            nonlocal done
            async with sem:
                try:
                    r = await transcriber.transcribe(to_wav(seg.samples), speech_s=seg.speech_s)
                    texts[i] = r.text
                    job.cost += r.cost
                except OpenRouterError as e:
                    if e.is_auth or e.is_credit:
                        raise
            done += 1
            job.progress = 0.6 * done / len(segments)
            if done % 5 == 0:
                notify(job)

        await asyncio.gather(*(stt(i, s) for i, s in enumerate(segments)))

        # 2. References (in order) and translations (parallel)
        job.status, job.message = "translating", "Translating…"
        notify(job)
        if matcher:
            matcher.reset()
        analyses: list[Analysis] = []
        prev = ""
        for t in texts:
            if t and matcher:
                analyses.append(matcher.analyze(t, prev, quran=settings.quran_matching, hadith=settings.hadith_matching))
            else:
                analyses.append(Analysis(quran=None, hadith=[]))
            prev = t or prev
        translator = Translator(client, settings.translation_model)
        results: dict[str, list[str]] = {c: [""] * len(segments) for c in job.languages}
        tsem = asyncio.Semaphore(TR_PARALLEL)
        work = [(i, c) for i in range(len(segments)) if texts[i] for c in job.languages]
        tdone = 0

        async def tr(i: int, code: str) -> None:
            nonlocal tdone
            ctx = [t for t in texts[max(0, i - 3) : i] if t]
            async with tsem:
                try:
                    r = await translate_line(translator, matcher, texts[i], analyses[i], code, context_ar=ctx, context_tr=[])
                    results[code][i] = r.text
                    job.cost += r.cost
                except OpenRouterError as e:
                    if e.is_auth or e.is_credit:
                        raise
                    results[code][i] = "[…]"
            tdone += 1
            job.progress = 0.6 + 0.4 * tdone / max(1, len(work))
            if tdone % 10 == 0:
                notify(job)

        await asyncio.gather(*(tr(i, c) for i, c in work))

        # 3. Files
        stem = _SAFE.sub("_", Path(job.filename).stem)[:60] or "recording"
        spans = [(s.start_s, s.end_s) for s in segments]
        outputs = []
        ar_entries = [(a, b, t) for (a, b), t in zip(spans, texts) if t]
        (job.dir / f"{stem}.ar.srt").write_text(to_srt(ar_entries), encoding="utf-8")
        outputs.append(f"{stem}.ar.srt")
        for code in job.languages:
            entries = [(a, b, t) for (a, b), t in zip(spans, results[code]) if t]
            name = f"{stem}.{code}.srt"
            (job.dir / name).write_text(to_srt(entries), encoding="utf-8")
            outputs.append(name)
        # Transcript with references
        lines = []
        for i, ((a, b), t) in enumerate(zip(spans, texts)):
            if not t:
                continue
            m, s = divmod(int(a), 60)
            h, m = divmod(m, 60)
            lines.append(f"[{h:02d}:{m:02d}:{s:02d}] {t}")
            for r in analyses[i].references:
                lines.append(f"    ↳ {r.label}")
            for code in job.languages:
                lines.append(f"    {languages.LANGUAGES[code].name}: {results[code][i]}")
            lines.append("")
        (job.dir / f"{stem}.transcript.txt").write_text("\n".join(lines), encoding="utf-8")
        outputs.append(f"{stem}.transcript.txt")
        (job.dir / "job.json").write_text(json.dumps(job.as_dict(), ensure_ascii=False), encoding="utf-8")
        job.outputs = outputs
        job.status, job.progress, job.message = "done", 1.0, "Finished"
    except Exception as e:
        job.status = "error"
        if isinstance(e, OpenRouterError) and e.is_credit:
            job.message = "OpenRouter credit is used up."
        elif isinstance(e, OpenRouterError) and e.is_auth:
            job.message = "The OpenRouter key was rejected."
        else:
            job.message = f"{type(e).__name__}: {e}"
    finally:
        try:
            src.unlink(missing_ok=True)
        except OSError:
            pass
        notify(job)
