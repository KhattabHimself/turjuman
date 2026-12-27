"""Spoken translation for phones ("Listen").

A sentence is turned into speech once per language, and only while at least
one phone is listening in that language; every listener then downloads the
same small MP3. Clips are announced strictly in spoken order.

The published Quran translation is read like any other translation. The
Arabic recitation itself is never synthesised.
"""

from __future__ import annotations

import asyncio
import io
import re
import secrets
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np

from .hub import Hub
from .openrouter import OpenRouter
from .settings import Settings

MAX_VOICE_LANGS = 8  # spending guard: only the most listened-to languages are spoken
CONCURRENCY = 4
KEEP_CLIPS = 120
ORDER_WAIT_S = 12.0  # a stuck sentence may hold back later ones this long at most
MAX_CHARS = 1500


@dataclass(frozen=True)
class VoiceModel:
    id: str
    label: str
    male: str
    female: str
    per_char: float = 0.0  # USD per input character
    per_second: float = 0.0  # USD per second of generated audio
    instructions: str | None = None

    def cost(self, chars: int, seconds: float) -> float:
        return chars * self.per_char + seconds * self.per_second


_STYLE = "Read calmly, clearly and respectfully, at a natural, slightly brisk pace, like a live interpreter of a sermon."

# ElevenLabs first: it is priced per character. Gemini is priced per audio
# token, and on a low balance OpenRouter reserves the longest possible clip
# for each call, which can make it refuse parallel calls (subtitles included).
VOICE_MODELS: list[VoiceModel] = [
    VoiceModel("elevenlabs/eleven-v4-turbo", "ElevenLabs v4 Turbo (recommended, fastest)", "george", "sarah", per_char=0.00004),
    VoiceModel(
        "google/gemini-3.8-flash-lite-tts", "Google Gemini 3.8 Flash Lite (cheaper, needs a higher OpenRouter balance)",
        "Charon", "Kore", per_second=25 * 0.000006, instructions=_STYLE,
    ),
]
_BY_ID = {m.id: m for m in VOICE_MODELS}


def choose(s: Settings) -> tuple[VoiceModel, str | None]:
    """The voice model and voice to use: built in, or added by the user."""
    built_in = _BY_ID.get(s.voice_model)
    if built_in is None:
        for m in s.custom_models:
            if m.kind == "voice" and m.id == s.voice_model:
                name = s.voice_name if s.voice_name in m.voices else (m.voices[0] if m.voices else None)
                return VoiceModel(m.id, m.label, "", "", per_char=m.per_char, per_second=m.per_second), name
        built_in = VOICE_MODELS[0]
    return built_in, built_in.female if s.voice_gender == "female" else built_in.male


def speakable(text: str | None) -> str | None:
    """The translation as it should be read aloud, or None if there is nothing to say."""
    if not text or text.strip() == "⚠":
        return None
    t = re.sub(r"[(\[]\s*ﷺ\s*[)\]]", "ﷺ", text)
    # Said in Arabic in every Muslim community; the voices pronounce it well.
    t = t.replace("ﷺ", " صلى الله عليه وسلم ").replace("ﷻ", " جل جلاله ")
    t = re.sub(r"[(\[]\s*\d+\s*[)\]]", ", ", t)  # verse numbers
    t = re.sub(r"[\[\]{}*_#📖📜]", "", t)
    t = re.sub(r"([.!?,;:،؛۔]\s*),", r"\1", t)
    t = re.sub(r"\s+([,.!?;:])", r"\1", t)
    t = re.sub(r"\s+", " ", t).strip(" ,")
    if not re.search(r"\w", t):
        return None
    if len(t) > MAX_CHARS:
        cut = t[:MAX_CHARS]
        t = cut[: max(cut.rfind(" "), MAX_CHARS // 2)]
    return t


def to_mp3(pcm: bytes, rate: int) -> tuple[bytes, float]:
    """Mono 16-bit PCM → small MP3 (32 kbit/s: many phones share the laptop's upload)."""
    import av

    samples = np.frombuffer(pcm[: len(pcm) // 2 * 2], np.int16)
    buf = io.BytesIO()
    with av.open(buf, "w", format="mp3") as out:
        stream = out.add_stream("libmp3lame", rate=rate, layout="mono")
        stream.bit_rate = 32_000
        frame = av.AudioFrame.from_ndarray(samples.reshape(1, -1), format="s16", layout="mono")
        frame.sample_rate = rate
        resampler = av.AudioResampler(format=stream.codec_context.format, layout="mono", rate=rate, frame_size=stream.codec_context.frame_size or 576)
        for f in [*resampler.resample(frame), *resampler.resample(None)]:
            out.mux(stream.encode(f))
        out.mux(stream.encode(None))
    return buf.getvalue(), len(samples) / rate


class Speaker:
    def __init__(
        self,
        hub: Hub,
        *,
        client: Callable[[], OpenRouter | None],
        settings: Callable[[], Settings],
        on_cost: Callable[[float], None],
        on_error: Callable[[Exception], None],
    ):
        self.hub = hub
        self._client = client
        self._settings = settings
        self._on_cost = on_cost
        self._on_error = on_error
        self._clips: OrderedDict[str, bytes] = OrderedDict()
        self._tail: dict[str, asyncio.Task] = {}  # last sentence per language
        self._tasks: set[asyncio.Task] = set()
        self._sem = asyncio.Semaphore(CONCURRENCY)

    def clip(self, token: str) -> bytes | None:
        return self._clips.get(token)

    def wanted(self, lang: str) -> bool:
        """Is anyone listening in this language (within the language limit)?"""
        if not self._settings().voice_enabled or self._client() is None:
            return False
        ranked = sorted(((n, c) for c, n in self.hub.listeners().items() if n), key=lambda x: (-x[0], x[1]))
        return lang in [c for _, c in ranked[:MAX_VOICE_LANGS]]

    def reserve(self, lang: str, line_id: int) -> asyncio.Future:
        """Take the next speaking turn in `lang`. Set the returned future to
        the translation (or None to skip) once it is known."""
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        task = asyncio.create_task(self._speak(lang, line_id, fut, self._tail.get(lang)))
        self._tail[lang] = task
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return fut

    async def _speak(self, lang: str, line_id: int, fut: asyncio.Future, previous: asyncio.Task | None) -> None:
        text = speakable(await fut)
        clip = None
        if text and self.wanted(lang):
            try:
                clip = await self._synthesize(text)
            except Exception as e:  # the subtitles matter more: never stop over a voice
                self._on_error(e)
        if previous is not None and not previous.done():
            await asyncio.wait({previous}, timeout=ORDER_WAIT_S)
        if clip:
            mp3, seconds = clip
            token = secrets.token_urlsafe(9)
            self._clips[token] = mp3
            while len(self._clips) > KEEP_CLIPS:
                self._clips.popitem(last=False)
            self.hub.voice(line_id, lang, f"/voice/{token}.mp3", round(seconds, 1))

    async def _synthesize(self, text: str) -> tuple[bytes, float] | None:
        s = self._settings()
        client = self._client()
        if client is None:
            return None
        model, voice = choose(s)
        async with self._sem:
            pcm, rate = await client.speech(
                text, model=model.id, voice=voice,
                instructions=model.instructions,
            )
        mp3, seconds = await asyncio.to_thread(to_mp3, pcm, rate)
        self._on_cost(model.cost(len(text), seconds))
        return mp3, seconds

    async def drain(self, timeout: float) -> None:
        if self._tasks:
            await asyncio.wait(list(self._tasks), timeout=timeout)

    def reset(self) -> None:
        for t in list(self._tasks):
            t.cancel()
        self._tail.clear()
