"""Arabic → target language, one call per language (in parallel).

Separate calls per language keep each one short and fast, and one language
failing never blocks the others.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from . import arabic
from .languages import ARABIC, Language
from .openrouter import OpenRouter, OpenRouterError
from .references import Reference

FALLBACK_TRANSLATION = ["google/gemini-3.1-flash-lite", "openai/gpt-5.6-luna", "anthropic/claude-haiku-5.5"]

SYSTEM_PROMPT = """You are the live interpreter of a mosque. You translate what the imam says during a Friday khutbah or a lesson from Arabic (Classical / Modern Standard Arabic and colloquial dialects) into {lang}. Your output is shown immediately as live subtitles.

Rules:
1. Translate only the CURRENT SEGMENT, completely and faithfully. Never summarise, explain, comment or add content.
2. Segments are cut at pauses and may begin or end mid-sentence. Translate a fragment as a fragment; do not complete it and do not repeat the context.
3. Quran: if an official {lang} translation of a quoted verse is provided, use its wording for that part. Never invent verses or verse numbers.
4. Hadith and du'a are translated too. Narrator names are transliterated (Abu Hurairah, Aishah, Ibn Abbas).
5. Always write "Allah" (never "God"). Keep established Islamic terms in the form {lang}-speaking Muslims use (Quran, Sunnah, Salah, Zakah, Jumu'ah, Iman, Taqwa, Jannah, …).
6. Honorifics only where the imam says them: صلى الله عليه وسلم → ﷺ; رضي الله عنه/عنها/عنهم → the usual {lang} phrase ("may Allah be pleased with him"); عز وجل / سبحانه وتعالى / تبارك وتعالى → the usual {lang} phrase ("the Exalted").
7. Words already in {lang} or in another language stay natural in {lang}.
8. If the segment is only noise, a cough, filler ("يعني… آه…"), or cannot be understood, output an empty response.
9. Output only the {lang} subtitle text: no quotation marks, labels, notes, Arabic, or transliteration of whole sentences. Use clear, natural {lang} with short sentences."""

# The speaker talks in another language; {arabic_rule} is filled for Arabic.
SYSTEM_PROMPT_OTHER = """You are the live interpreter of a mosque. You translate what the speaker says during a Friday khutbah or a lesson from {src} into {lang}. Your output is shown immediately as live subtitles and may be read aloud.

Rules:
1. Translate only the CURRENT SEGMENT, completely and faithfully. Never summarise, explain, comment or add content.
2. Segments are cut at pauses and may begin or end mid-sentence. Translate a fragment as a fragment; do not complete it and do not repeat the context.
3. Never invent Quran verses, verse numbers or hadith.{arabic_rule}
4. Use the established Islamic terms of {lang}-speaking Muslims. Always say Allah, never a generic word for God.
5. Honorifics only where the speaker says them ("peace be upon him" after the Prophet → ﷺ).
6. If the segment is only noise, a cough, filler, or cannot be understood, output an empty response.
7. Output only the {lang} subtitle text: no quotation marks around it, labels or notes. Use clear, natural {lang}."""
_ARABIC_RULE = " When a verse or hadith is quoted, use its original Arabic wording only if you are certain of it word for word; otherwise translate the meaning as ordinary prose. Write clear Modern Standard Arabic, adding diacritics only where a word would be misread."


def system_prompt(src: Language, lang: Language) -> str:
    if src.code == "ar":
        return SYSTEM_PROMPT.format(lang=lang.name)
    return SYSTEM_PROMPT_OTHER.format(src=src.name, lang=lang.name, arabic_rule=_ARABIC_RULE if lang.code == "ar" else "")


_LABEL = re.compile(r"^\s*(translation|subtitle|current segment)\s*[:：-]\s*", re.I)
_QUOTES = "\"'“”«»„‚‘’"


@dataclass
class Translation:
    lang: str
    text: str
    cost: float
    latency: float
    model: str
    official: bool = False  # verbatim published Quran translation


def _clean_output(text: str, lang: Language) -> str:
    text = _LABEL.sub("", text.strip())
    if len(text) > 2 and text[0] in _QUOTES and text[-1] in _QUOTES:
        text = text[1:-1].strip()
    if text.lower() in ("", "(empty)", "[empty]", "empty", "-", "…", "..."):
        return ""
    if not lang.rtl:
        # A model sometimes leaves an Arabic word untranslated. Drop stray
        # Arabic-script tokens, but keep ﷺ.
        if 0 < arabic.arabic_ratio(text) < 0.3:
            text = " ".join(w for w in text.split() if arabic.arabic_ratio(w) < 0.5 or w == "ﷺ")
    return re.sub(r"\s+", " ", text).strip()


class Translator:
    def __init__(self, client: OpenRouter, model: str, source: Language = ARABIC):
        self.client = client
        self.source = source
        self.models = [model] + [m for m in FALLBACK_TRANSLATION if m != model]
        self.last_error: str | None = None

    async def translate(
        self,
        text: str,
        lang: Language,
        *,
        context_ar: list[str] | None = None,
        context_tr: list[str] | None = None,
        quran_hint: tuple[Reference, str] | None = None,
        hadith_hints: list[Reference] | None = None,
    ) -> Translation:
        parts: list[str] = []
        if context_ar:
            parts.append("Previous segments (context only, do not translate):\n" + "\n".join(context_ar[-3:]))
        if context_tr:
            parts.append(f"Your previous {lang.name} subtitles (keep terminology consistent):\n" + "\n".join(context_tr[-3:]))
        if quran_hint:
            ref, official = quran_hint
            parts.append(f"This segment quotes the Quran ({ref.label}). Official {lang.name} translation of the full verse(s):\n{official}")
        for h in hadith_hints or []:
            en = h.detail.get("english", "")
            if en:
                parts.append(f"This segment quotes a hadith ({h.label}). Its English text, for reference only:\n{en[:500]}")
        parts.append(f"CURRENT SEGMENT:\n{text}")
        messages = [
            {"role": "system", "content": system_prompt(self.source, lang)},
            {"role": "user", "content": "\n\n".join(parts)},
        ]
        max_tokens = min(900, 80 + len(text) * 3)
        last_exc: Exception | None = None
        cut: Translation | None = None
        spent = 0.0
        for i, model in enumerate(self.models):
            try:
                r = await self.client.chat(
                    messages,
                    model=model,
                    max_tokens=max_tokens,
                    temperature=0.2,
                    retries=1 if i == 0 else 0,
                    timeout=15.0 if i == 0 else 12.0,
                )
                self.last_error = None
                spent += r.cost
                result = Translation(lang=lang.code, text=_clean_output(r.text, lang), cost=spent, latency=r.latency, model=r.model)
                if not r.truncated:
                    return result
                # Cut off (or used up by thinking): a half sentence is worse than a
                # second try with another model. Keep it only as a last resort.
                if cut is None or len(result.text) > len(cut.text):
                    cut = result
            except OpenRouterError as e:
                last_exc = e
                self.last_error = str(e)
                if e.is_auth or e.is_credit:
                    raise
        if cut is not None:
            cut.cost = spent
            return cut
        assert last_exc is not None
        raise last_exc
