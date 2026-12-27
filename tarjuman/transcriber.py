"""Speech → Arabic text, with model fallback and hallucination filtering."""

from __future__ import annotations

import re
from dataclasses import dataclass

from . import arabic
from .openrouter import OpenRouter, OpenRouterError

FALLBACK_STT = ["openai/gpt-4o-transcribe", "openai/gpt-4o-mini-transcribe", "openai/whisper-large-v3-turbo"]

# Phrases speech models invent on silence, music or noise (YouTube-caption
# training data). Compared after normalisation.
_HALLUCINATIONS = [
    "اشتركوا في القناه",
    "اشترك في القناه",
    "لا تنسوا الاشتراك",
    "شكرا للمشاهده",
    "شكرا على المشاهده",
    "ترجمه نانسي قنقر",
    "نانسي قنقر",
    "مترجم من قبل",
    "تفريغ نصي",
    "موسيقي",
    "السلام عليكم ورحمه الله وبركاته شكرا",
]
_BRACKETED = re.compile(r"[\[\(（【♪].*?[\]\)）】♪]")


@dataclass
class Transcript:
    text: str
    cost: float
    latency: float
    model: str


def clean(text: str, speech_s: float) -> str:
    """Drop hallucinated or empty transcripts; collapse looping repeats."""
    text = _BRACKETED.sub(" ", text).strip()
    if not text:
        return ""
    norm = arabic.normalize(text)
    for h in _HALLUCINATIONS:
        if h in norm and len(norm) < len(h) + 25:
            return ""
    # "الله الله الله الله ..." loops: keep at most 3 consecutive repeats of a word
    words = text.split()
    out: list[str] = []
    for w in words:
        if len(out) >= 3 and out[-1] == w and out[-2] == w and out[-3] == w:
            continue
        out.append(w)
    text = " ".join(out)
    # Implausibly long text for the amount of speech: a loop or an invention.
    if speech_s > 0 and len(text) > 40 + speech_s * 45:
        text = text[: int(40 + speech_s * 45)]
    return text


def _is_prompt_echo(text: str, prompt: str) -> bool:
    t, p = arabic.normalize(text), arabic.normalize(prompt)
    if not t:  # not Arabic script
        t, p = text.lower().strip(" ."), prompt.lower()
    return len(t) >= 8 and t in p


class Transcriber:
    def __init__(self, client: OpenRouter, model: str, dialect_hint: str = "", language: str = "ar"):
        self.client = client
        self.models = [model] + [m for m in FALLBACK_STT if m != model]
        self.dialect_hint = dialect_hint.strip()
        self.language = language
        self.last_error: str | None = None

    def _prompt(self, previous: str) -> str:
        tail = previous[-220:] if previous else ""
        if self.language != "ar":
            base = "Friday khutbah in a mosque, with Islamic terms: Allah, Quran, Sunnah, taqwa." if self.language == "en" else ""
            return f"{base} {tail}".strip()
        base = "خطبة جمعة ودرس ديني في المسجد، باللغة العربية الفصحى"
        if self.dialect_hint:
            base += f" مع بعض {self.dialect_hint}"
        base += ". يتضمن آيات قرآنية وأحاديث نبوية."
        return f"{base} {tail}".strip()

    async def transcribe(self, wav: bytes, *, previous: str = "", speech_s: float = 0.0) -> Transcript:
        last_exc: Exception | None = None
        for i, model in enumerate(self.models):
            try:
                r = await self.client.transcribe(
                    wav,
                    model=model,
                    language=self.language,
                    prompt=self._prompt(previous),
                    retries=1 if i == 0 else 0,
                    timeout=20.0 if i == 0 else 15.0,
                )
                self.last_error = None
                text = clean(r.text, speech_s)
                if text and _is_prompt_echo(text, self._prompt(previous)):
                    text = ""  # some models read the prompt back when they hear only noise
                return Transcript(text=text, cost=r.cost, latency=r.latency, model=model)
            except OpenRouterError as e:
                last_exc = e
                self.last_error = str(e)
                if e.is_auth or e.is_credit:
                    raise  # no other model will help
        assert last_exc is not None
        raise last_exc
