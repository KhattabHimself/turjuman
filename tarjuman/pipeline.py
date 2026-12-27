"""The live pipeline: audio → segments → Arabic text → references →
translations, pushed to every screen and phone as each step completes.

Ordering: several segments may be transcribed at once (speech-to-text is
the slowest step), but lines are published strictly in spoken order.
"""

from __future__ import annotations

import asyncio
import time
from collections import OrderedDict, deque
from collections.abc import Callable

import numpy as np

from . import languages, paths
from .audio import SAMPLE_RATE
from .audio.capture import Capture
from .audio.segmenter import Segment, Segmenter
from .audio.wav import WavRecorder, rms_dbfs, to_wav
from .history import SessionLog
from .hub import Hub
from .openrouter import OpenRouter, OpenRouterError
from .references import Analysis, ReferenceMatcher
from .settings import Settings
from .transcriber import Transcriber, Transcript
from .translator import Translation, Translator
from .voice import Speaker

STT_CONCURRENCY = 3
BACKFILL_LINES = 3  # a newly picked language also gets this many recent lines
BACKFILL_COOLDOWN_S = 30.0
KEEP_ANALYSES = 20


def main_languages(s: Settings) -> list[str]:
    """Always translated, first on phones. When the speaker does not talk in
    Arabic, Arabic takes the place of the spoken language."""
    if s.spoken_language == "ar":
        return list(s.languages)
    return ["ar"] + [c for c in s.languages if c != s.spoken_language]


def screen_languages(s: Settings) -> list[str]:
    if s.spoken_language == "ar":
        return list(s.screen_languages)
    return list(dict.fromkeys("ar" if c == s.spoken_language else c for c in s.screen_languages))


def offered_languages(s: Settings) -> list[str]:
    """What phones may choose, in menu order: the always-translated
    languages first, then (in "all" mode) every other language by name."""
    main = main_languages(s)
    if s.language_mode == "fixed":
        return main
    rest = sorted((c for c in languages.LANGUAGES if c not in main), key=lambda c: languages.LANGUAGES[c].name)
    return main + rest


def active_languages(s: Settings, hub: Hub) -> list[str]:
    """The languages each new line is translated into."""
    main = main_languages(s)
    if s.language_mode == "fixed":
        return main
    offered = set(offered_languages(s))
    watched = sorted(c for c, n in hub.viewers().items() if n and c in offered)
    return list(dict.fromkeys([*main, *screen_languages(s), *watched]))


class Costs:
    def __init__(self) -> None:
        self.stt = 0.0
        self.translation = 0.0
        self.voice = 0.0
        self.audio_s = 0.0

    def as_dict(self) -> dict:
        return {
            "stt": round(self.stt, 5),
            "translation": round(self.translation, 5),
            "voice": round(self.voice, 5),
            "total": round(self.stt + self.translation + self.voice, 5),
            "audio_s": round(self.audio_s, 1),
        }


async def translate_line(
    translator: Translator,
    matcher: ReferenceMatcher | None,
    text: str,
    analysis: Analysis,
    lang_code: str,
    *,
    context_ar: list[str],
    context_tr: list[str],
) -> Translation:
    """One language for one line: the published Quran translation when the
    segment is recitation, the AI otherwise."""
    lang = languages.get(lang_code)
    assert lang is not None
    if lang_code == translator.source.code:  # reading along in the speaker's own language
        return Translation(lang=lang_code, text=text, cost=0.0, latency=0.0, model="none")
    q = analysis.quran
    if q is not None and matcher is not None and matcher.quran is not None:
        official = matcher.quran.official_text(q, lang_code)
        if q.full and official:
            return Translation(lang=lang_code, text=official, cost=0.0, latency=0.0, model="quran", official=True)
        quran_hint = (q.reference, official) if official else None
    else:
        quran_hint = None
    return await translator.translate(
        text,
        lang,
        context_ar=context_ar,
        context_tr=context_tr,
        quran_hint=quran_hint,
        hadith_hints=analysis.hadith,
    )


class LivePipeline:
    def __init__(
        self,
        *,
        hub: Hub,
        settings: Settings,
        client: OpenRouter,
        matcher: ReferenceMatcher | None,
        device_id: str,
        on_state: Callable[[str, str | None], None],
        speaker: Speaker | None = None,
    ):
        self.hub = hub
        self.s = settings
        self.client = client
        self.matcher = matcher
        self.device_id = device_id
        self.on_state = on_state
        self.speaker = speaker
        self.setup_models()
        self.segmenter = Segmenter(
            pause_ms=settings.pause_ms,
            min_s=settings.min_segment_s,
            max_s=settings.max_segment_s,
            vad_level=settings.vad_level,
        )
        self.costs = Costs()
        self.started_at = 0.0
        self.capture: Capture | None = None
        self.log: SessionLog | None = None
        self.recorder: WavRecorder | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._audio_q: asyncio.Queue = asyncio.Queue(maxsize=2000)
        self._tasks: set[asyncio.Task] = set()
        self._audio_task: asyncio.Task | None = None
        self._stt_sem = asyncio.Semaphore(STT_CONCURRENCY)
        self._seq = 0
        self._next_publish = 1
        self._results: dict[int, tuple[Segment, Transcript | None]] = {}
        self._ar_context: deque[str] = deque(maxlen=3)
        self._tr_context: dict[str, deque[str]] = {}
        self._last_text = ""
        self._level_peak = -120.0
        self._level_sent = 0.0
        self._running = False
        self.lines_done = 0
        self.last_error: str | None = None
        self._analyses: OrderedDict[int, Analysis] = OrderedDict()  # recent lines, for late languages
        self._requested: dict[int, set[str]] = {}  # line id → languages already asked for
        self._backfilled: dict[str, float] = {}

    def setup_models(self) -> None:
        """(Re)create the AI steps from the current settings."""
        s = self.s
        self.transcriber = Transcriber(self.client, s.stt_model, s.dialect_hint, s.spoken_language)
        self.translator = Translator(self.client, s.translation_model, languages.get(s.spoken_language) or languages.ARABIC)

    # ------------------------------------------------------------ control
    async def start(self) -> None:
        self._loop = asyncio.get_running_loop()
        self.capture = Capture(self.device_id, self._on_block, self._on_capture_error)
        await asyncio.to_thread(self.capture.start)
        self.started_at = time.time()
        self._running = True
        self.log = SessionLog(
            {
                "device": self.capture.description,
                "stt_model": self.s.stt_model,
                "translation_model": self.s.translation_model,
                "languages": main_languages(self.s),
                "spoken": self.s.spoken_language,
            }
        )
        if self.s.save_audio:
            self.recorder = WavRecorder(paths.SESSIONS_DIR / f"{self.log.id}.wav")
        if self.matcher:
            self.matcher.reset()
        self._audio_task = asyncio.create_task(self._audio_loop())

    async def stop(self) -> None:
        if not self._running:
            return
        self._running = False
        if self.capture:
            await asyncio.to_thread(self.capture.stop)
        if self._audio_task:
            self._audio_task.cancel()
        seg = self.segmenter.flush()
        if seg is not None:
            self._dispatch(seg)
        if self._tasks:  # let in-flight lines finish (bounded)
            await asyncio.wait(list(self._tasks), timeout=25)
        if self.speaker:
            await self.speaker.drain(10)
        if self.recorder:
            self.recorder.close()
        if self.log:
            self.log.close({"costs": self.costs.as_dict(), "lines": self.lines_done})

    # -------------------------------------------------------------- audio
    def _on_block(self, block: np.ndarray) -> None:  # capture thread
        loop = self._loop
        if loop is None or not self._running:
            return
        try:
            loop.call_soon_threadsafe(self._enqueue, block)
        except RuntimeError:  # loop closed during shutdown
            pass

    def _enqueue(self, block: np.ndarray) -> None:
        try:
            self._audio_q.put_nowait(block)
        except asyncio.QueueFull:  # event loop stalled for ~60 s: drop audio rather than memory
            pass

    def _on_capture_error(self, msg: str) -> None:  # capture thread
        if self._loop is not None:
            self._loop.call_soon_threadsafe(self.on_state, "error", msg)

    async def _audio_loop(self) -> None:
        while self._running:
            block = await self._audio_q.get()
            if self.recorder:
                self.recorder.write(block)
            db = rms_dbfs(block)
            self._level_peak = max(self._level_peak, db)
            now = time.monotonic()
            if now - self._level_sent >= 0.1:
                self.hub.admin({"t": "level", "db": round(self._level_peak, 1), "speech": self.segmenter.in_speech})
                self._level_sent = now
                self._level_peak = -120.0
            for seg in self.segmenter.feed(block):
                self._dispatch(seg)

    def _dispatch(self, seg: Segment) -> None:
        self._seq += 1
        seq = self._seq
        self.hub.pending(seq)
        self.costs.audio_s += seg.duration
        self._spawn(self._transcribe(seq, seg))

    def _spawn(self, coro) -> None:
        t = asyncio.create_task(coro)
        self._tasks.add(t)
        t.add_done_callback(self._tasks.discard)

    # ---------------------------------------------------------- pipeline
    async def _transcribe(self, seq: int, seg: Segment) -> None:
        transcript: Transcript | None = None
        async with self._stt_sem:
            try:
                transcript = await self.transcriber.transcribe(
                    to_wav(seg.samples), previous=self._last_text, speech_s=seg.speech_s
                )
                self.costs.stt += transcript.cost
            except OpenRouterError as e:
                self.report_error(e, "Speech recognition")
            except Exception as e:  # never kill the session over one segment
                self.report_error(e, "Speech recognition")
        self._results[seq] = (seg, transcript)
        # Publish every finished line that is next in spoken order.
        while self._next_publish in self._results:
            s = self._next_publish
            seg_s, tr_s = self._results.pop(s)
            self._next_publish += 1
            self._publish(s, seg_s, tr_s)

    def _publish(self, seq: int, seg: Segment, transcript: Transcript | None) -> None:
        text = transcript.text if transcript else ""
        if not text:
            self.hub.drop(seq)
            return
        context = self._last_text
        self._last_text = text
        if self.matcher and self.s.spoken_language == "ar":  # the references are matched on Arabic
            analysis = self.matcher.analyze(
                text, context, quran=self.s.quran_matching, hadith=self.s.hadith_matching
            )
        else:
            analysis = Analysis(quran=None, hadith=[])
        line = {
            "id": seq,
            "ts": time.time(),
            "start_s": round(seg.start_s, 2),
            "end_s": round(seg.end_s, 2),
            "ar": text,
            "refs": [r.as_dict() for r in analysis.references],
            "quran_full": bool(analysis.quran and analysis.quran.full),
            "stt_latency": round(transcript.latency, 2) if transcript else None,
        }
        self.hub.line(line)
        self._analyses[seq] = analysis
        while len(self._analyses) > KEEP_ANALYSES:
            old_id, _ = self._analyses.popitem(last=False)
            self._requested.pop(old_id, None)
        ctx_ar = list(self._ar_context)
        self._ar_context.append(text)
        self._spawn(self._translate_all(line, analysis, ctx_ar, transcript))

    async def _translate_lang(
        self, line: dict, analysis: Analysis, code: str, ctx_ar: list[str], *, keep_context: bool = True
    ) -> Translation | None:
        ctx_tr = list(self._tr_context.setdefault(code, deque(maxlen=3)))
        try:
            tr = await translate_line(
                self.translator, self.matcher, line["ar"], analysis, code, context_ar=ctx_ar, context_tr=ctx_tr
            )
        except Exception as e:
            self.report_error(e, f"Translation ({code})")
            self.hub.translation(line["id"], code, "⚠", False)
            return None
        self.costs.translation += tr.cost
        if tr.text and keep_context:
            self._tr_context[code].append(tr.text)
        self.hub.translation(line["id"], code, tr.text, tr.official)
        return tr

    async def _translate_all(self, line: dict, analysis: Analysis, ctx_ar: list[str], transcript: Transcript | None) -> None:
        asked = self._requested.setdefault(line["id"], set())
        langs = [c for c in active_languages(self.s, self.hub) if c not in asked]
        asked.update(langs)

        # Speaking turns are taken now, in spoken order; translations may finish out of order.
        turns = {c: self.speaker.reserve(c, line["id"]) for c in langs} if self.speaker else {}

        async def one(code: str) -> tuple[str, Translation | None]:
            tr = None
            try:
                tr = await self._translate_lang(line, analysis, code, ctx_ar)
            finally:
                turn = turns.get(code)
                if turn is not None and not turn.done():
                    turn.set_result(tr.text if tr and self._may_speak(code, tr.text) else None)
            return code, tr

        results = await asyncio.gather(*(one(c) for c in langs))
        self.lines_done += 1
        cost = (transcript.cost if transcript else 0.0) + sum(t.cost for _, t in results if t)
        self.hub.admin({"t": "costs", "costs": self.costs.as_dict()})
        if self.log:
            self.log.line(
                {
                    "id": line["id"],
                    "start_s": line["start_s"],
                    "end_s": line["end_s"],
                    "ar": line["ar"],
                    "spoken": self.translator.source.code,
                    "refs": line["refs"],
                    "tr": {c: {"text": t.text, "official": t.official} for c, t in results if t},
                    "cost": round(cost, 6),
                    "stt_model": transcript.model if transcript else None,
                }
            )

    def _may_speak(self, code: str, text: str) -> bool:
        """Translations are read aloud. The speaker's own language is not, and
        neither is a Quran verse in Arabic: a synthetic voice must not recite."""
        if code == self.translator.source.code:
            return False
        if code == "ar" and self.matcher:
            return self.matcher.analyze(text, hadith=False).quran is None
        return True

    def request_language(self, lang: str) -> None:
        """A phone started reading `lang`. If nobody was, translate the
        last few lines into it so the screen is not empty until the next
        sentence. Rate-limited per language."""
        if not self._running or lang not in offered_languages(self.s) or self.s.language_mode == "fixed":
            return
        now = time.monotonic()
        if now - self._backfilled.get(lang, -1e9) < BACKFILL_COOLDOWN_S:
            return
        self._backfilled[lang] = now
        ids = list(self._analyses)
        for pos in range(max(0, len(ids) - BACKFILL_LINES), len(ids)):
            line_id = ids[pos]
            line = self.hub.lines.get(line_id)
            asked = self._requested.setdefault(line_id, set())
            if not line or lang in asked:
                continue
            asked.add(lang)
            ctx_ar = [self.hub.lines[i]["ar"] for i in ids[max(0, pos - 3) : pos] if i in self.hub.lines]
            self._spawn(self._translate_lang(line, self._analyses[line_id], lang, ctx_ar, keep_context=False))

    def report_error(self, e: Exception, where: str) -> None:
        if isinstance(e, OpenRouterError):
            if e.is_busy:
                msg = f"{where} skipped a sentence: the OpenRouter balance is low, so it limits how many calls run at once. Add credit at openrouter.ai/settings/credits."
            elif e.is_credit:
                msg = "OpenRouter credit is used up: add credit at openrouter.ai/settings/credits."
            elif e.is_auth:
                msg = "The OpenRouter key was rejected. Check it on the Settings tab."
            else:
                msg = f"{where} failed: {e.message}"
        else:
            msg = f"{where} failed: {type(e).__name__}: {e}"
        self.last_error = msg
        self.hub.admin({"t": "error", "msg": msg, "ts": time.time()})


class MicTest:
    """Level meter without any AI calls (the "Test" button)."""

    def __init__(self, hub: Hub, device_id: str):
        self.hub = hub
        self.capture = Capture(device_id, self._on_block)
        self._loop: asyncio.AbstractEventLoop | None = None
        self._peak = -120.0
        self._sent = 0.0

    def _on_block(self, block: np.ndarray) -> None:
        db = rms_dbfs(block)
        self._peak = max(self._peak, db)
        now = time.monotonic()
        if now - self._sent >= 0.1 and self._loop is not None:
            ev = {"t": "level", "db": round(self._peak, 1), "speech": False, "test": True}
            self._loop.call_soon_threadsafe(self.hub.admin, ev)
            self._sent = now
            self._peak = -120.0

    async def start(self) -> None:
        self._loop = asyncio.get_running_loop()
        await asyncio.to_thread(self.capture.start)

    async def stop(self) -> None:
        await asyncio.to_thread(self.capture.stop)


__all__ = ["LivePipeline", "MicTest", "translate_line", "Costs", "SAMPLE_RATE", "main_languages", "screen_languages", "offered_languages", "active_languages"]
