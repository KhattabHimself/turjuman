"""Arabic text normalisation for matching speech against Quran and hadith.

Speech-to-text output and the reference texts differ in diacritics, hamza
and alef forms, taa marbuta, honorific ligatures and punctuation. Matching
works on a folded form where those differences disappear.
"""

from __future__ import annotations

import re

# Harakat, Quranic annotation marks, superscript alef, tatweel.
_DIACRITICS = re.compile(r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED\u0640]")
_FOLD = str.maketrans(
    {
        "أ": "ا",
        "إ": "ا",
        "آ": "ا",
        "ٱ": "ا",
        "ٲ": "ا",
        "ٳ": "ا",
        "ى": "ي",
        "ی": "ي",  # Persian yeh
        "ة": "ه",
        "ؤ": "و",
        "ئ": "ي",
        "ء": "",
        "ک": "ك",  # Persian kaf
        "۰": "0", "۱": "1", "۲": "2", "۳": "3", "۴": "4",
        "۵": "5", "۶": "6", "۷": "7", "۸": "8", "۹": "9",
        "٠": "0", "١": "1", "٢": "2", "٣": "3", "٤": "4",
        "٥": "5", "٦": "6", "٧": "7", "٨": "8", "٩": "9",
    }
)
_LIGATURES = {
    "ﷺ": " صلى الله عليه وسلم ",
    "ﷻ": " جل جلاله ",
    "﷽": " بسم الله الرحمن الرحيم ",
    "ﷲ": " الله ",
}
_NON_ARABIC = re.compile(r"[^\u0621-\u064A\s]+")
_SPACES = re.compile(r"\s+")
_ARABIC_LETTER = re.compile(r"[\u0621-\u064A]")


def normalize(text: str) -> str:
    """Fold Arabic text to a canonical, letters-only form."""
    if not text:
        return ""
    for lig, rep in _LIGATURES.items():
        if lig in text:
            text = text.replace(lig, rep)
    text = _DIACRITICS.sub("", text)
    text = text.translate(_FOLD)
    text = _NON_ARABIC.sub(" ", text)
    return _SPACES.sub(" ", text).strip()


def words(text: str) -> list[str]:
    """Normalised word tokens."""
    n = normalize(text)
    return n.split() if n else []


def arabic_ratio(text: str) -> float:
    """Share of letters in ``text`` that are Arabic (0..1)."""
    letters = [c for c in text if c.isalpha()]
    if not letters:
        return 0.0
    return sum(1 for c in letters if _ARABIC_LETTER.match(c)) / len(letters)


def char_ngrams(normalized: str, n: int = 4) -> set[str]:
    """Character n-grams of an already normalised string, word boundaries kept."""
    s = f" {normalized} "
    if len(s) <= n:
        return {s} if s.strip() else set()
    return {s[i : i + n] for i in range(len(s) - n + 1)}


def strip_diacritics(text: str) -> str:
    return _DIACRITICS.sub("", text)
