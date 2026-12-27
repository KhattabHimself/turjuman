"""Download and compact the Quran and hadith reference data.

Sources (public domain / Unlicense), fetched from jsDelivr:
  * github.com/fawazahmed0/quran-api   – Arabic text + published translations
  * github.com/fawazahmed0/hadith-api  – 9 hadith collections, Arabic + English

Run once:  python -m tarjuman.corpus      (≈150 MB download, ≈60 MB on disk)
"""

from __future__ import annotations

import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx

from . import languages, paths

QURAN_CDN = "https://cdn.jsdelivr.net/gh/fawazahmed0/quran-api@1"
HADITH_CDN = "https://cdn.jsdelivr.net/gh/fawazahmed0/hadith-api@1"
QURAN_ARABIC = "ara-quransimple"

# Collection id → (English name, Arabic name). Order = priority when the same
# hadith appears in several collections.
HADITH_BOOKS: dict[str, tuple[str, str]] = {
    "bukhari": ("Sahih al-Bukhari", "صحيح البخاري"),
    "muslim": ("Sahih Muslim", "صحيح مسلم"),
    "abudawud": ("Sunan Abi Dawud", "سنن أبي داود"),
    "tirmidhi": ("Jami' at-Tirmidhi", "جامع الترمذي"),
    "nasai": ("Sunan an-Nasa'i", "سنن النسائي"),
    "ibnmajah": ("Sunan Ibn Majah", "سنن ابن ماجه"),
    "malik": ("Muwatta Malik", "موطأ مالك"),
    "nawawi": ("40 Hadith an-Nawawi", "الأربعون النووية"),
    "qudsi": ("40 Hadith Qudsi", "الأحاديث القدسية"),
}

QURAN_DIR = paths.DATA_DIR / "quran"
HADITH_DIR = paths.DATA_DIR / "hadith"


def strip_basmala(surah: int, ayah: int, text: str) -> str:
    """This edition prefixes verse 1 of every surah (except 1 and 9) with the
    basmala, which is not part of the verse. Remove it, keeping diacritics."""
    if ayah != 1 or surah in (1, 9):
        return text
    words = text.split()
    from .arabic import normalize

    for k in range(3, 6):  # the basmala is 4 words; tolerate odd spacing
        if normalize(" ".join(words[:k])) == "بسم الله الرحمن الرحيم":
            return " ".join(words[k:]).strip() or text
    return text


def _get_json(client: httpx.Client, url: str, tries: int = 4):
    for i in range(tries):
        try:
            r = client.get(url, timeout=120)
            r.raise_for_status()
            return r.json()
        except Exception:
            if i == tries - 1:
                raise
            time.sleep(2 * (i + 1))


def _write(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    tmp.replace(path)


def build_quran(client: httpx.Client, log=print) -> None:
    info = _get_json(client, f"{QURAN_CDN}/info.json")
    surahs = [
        {"n": c["chapter"], "name": c["name"], "en": c["englishname"], "ar": c["arabicname"], "verses": len(c["verses"])}
        for c in info["chapters"]
    ]
    _write(QURAN_DIR / "surahs.json", surahs)
    ar = _get_json(client, f"{QURAN_CDN}/editions/{QURAN_ARABIC}.min.json")["quran"]
    verses = [[v["chapter"], v["verse"], strip_basmala(v["chapter"], v["verse"], v["text"])] for v in ar]
    assert len(verses) == 6236, len(verses)
    _write(QURAN_DIR / "ar.json", verses)
    log(f"Quran Arabic: {len(verses)} verses")
    order = {(v[0], v[1]): i for i, v in enumerate(verses)}

    def fetch(lang: languages.Language):
        data = _get_json(client, f"{QURAN_CDN}/editions/{lang.quran}.min.json")["quran"]
        texts = [""] * len(verses)
        for v in data:
            i = order.get((v["chapter"], v["verse"]))
            if i is not None:
                texts[i] = v["text"].strip()
        missing = sum(1 for t in texts if not t)
        _write(QURAN_DIR / "tr" / f"{lang.code}.json", {"edition": lang.quran, "verses": texts})
        return lang.code, missing

    todo = [lang for lang in languages.LANGUAGES.values() if lang.quran]
    with ThreadPoolExecutor(6) as ex:
        for code, missing in ex.map(fetch, todo):
            log(f"Quran {code}: ok" + (f" ({missing} verses missing)" if missing else ""))


def build_hadith(client: httpx.Client, log=print) -> None:
    def fetch(book: str):
        ar = _get_json(client, f"{HADITH_CDN}/editions/ara-{book}.min.json")
        try:
            en = _get_json(client, f"{HADITH_CDN}/editions/eng-{book}.min.json")
        except Exception:
            en = {"hadiths": []}
        en_by_num = {h["hadithnumber"]: h for h in en.get("hadiths", [])}
        items = []
        for h in ar["hadiths"]:
            text = (h.get("text") or "").strip()
            if not text:
                continue
            num = h["hadithnumber"]
            e = en_by_num.get(num, {})
            an = h.get("arabicnumber") or e.get("arabicnumber")
            grades = [[g.get("name", ""), g.get("grade", "")] for g in (e.get("grades") or h.get("grades") or [])]
            items.append(
                {
                    "n": num,
                    "an": an,
                    "ar": text,
                    "en": (e.get("text") or "").strip(),
                    "g": grades,
                }
            )
        _write(HADITH_DIR / f"{book}.json", items)
        return book, len(items)

    with ThreadPoolExecutor(4) as ex:
        for book, n in ex.map(fetch, HADITH_BOOKS):
            log(f"Hadith {book}: {n}")
    _write(HADITH_DIR / "books.json", {k: {"en": v[0], "ar": v[1]} for k, v in HADITH_BOOKS.items()})


def is_built() -> bool:
    return (QURAN_DIR / "ar.json").exists() and (HADITH_DIR / "books.json").exists()


def main() -> int:
    t0 = time.time()
    with httpx.Client(follow_redirects=True, headers={"User-Agent": "tarjuman-corpus"}) as client:
        build_quran(client)
        build_hadith(client)
    print(f"Done in {time.time() - t0:.0f}s → {paths.DATA_DIR}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
