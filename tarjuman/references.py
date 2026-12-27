"""Recognise recited Quran verses and quoted hadith in transcribed speech.

Fully offline and deterministic; no API calls, a few milliseconds per segment.

Quran: every verse is a set of character 4-grams (robust to the letter-level
mistakes speech recognition makes). A verse "is in" a segment when most of
its 4-grams occur in the segment (containment). Consecutive matching verses
form a run; when a run covers nearly the whole segment, the segment *is*
recitation and the published translation is shown verbatim.

Hadith: each hadith's matn (the text after "the Messenger of Allah ﷺ said")
is cut into word 3-gram shingles; shingles common to many hadith (isnad
formulas, "رضي الله عنه" …) are dropped. Candidates sharing several
distinctive shingles with the speech are verified with a fuzzy substring
comparison before a reference is shown.
"""

from __future__ import annotations

import hashlib
import json
import time
from collections import Counter, deque
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from rapidfuzz import fuzz
from scipy.sparse import csr_matrix

from . import arabic, paths

QURAN_DIR = paths.DATA_DIR / "quran"
HADITH_DIR = paths.DATA_DIR / "hadith"

_AR_DIGITS = str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩")


@dataclass
class Reference:
    kind: str  # "quran" | "hadith"
    label: str  # "Al-Qaari'a 101:1–4", "Sahih al-Bukhari 1"
    label_ar: str
    score: float
    detail: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {"kind": self.kind, "label": self.label, "label_ar": self.label_ar, "score": round(self.score, 3), **self.detail}


@dataclass
class QuranMatch:
    verses: list[int]  # indices into the verse list, consecutive
    full: bool  # the segment is (almost) only this recitation
    coverage: float
    reference: Reference


# ============================================================== Quran
class QuranIndex:
    NGRAM = 4

    def __init__(self, data_dir: Path = QURAN_DIR):
        verses = json.loads((data_dir / "ar.json").read_text(encoding="utf-8"))
        self.surahs = {s["n"]: s for s in json.loads((data_dir / "surahs.json").read_text(encoding="utf-8"))}
        self.keys: list[tuple[int, int]] = [(v[0], v[1]) for v in verses]
        self.text = [v[2] for v in verses]
        self.norm = [arabic.normalize(t) for t in self.text]
        self.nwords = np.array([len(n.split()) for n in self.norm])
        self.vocab: dict[str, int] = {}
        rows, cols = [], []
        for i, n in enumerate(self.norm):
            for g in arabic.char_ngrams(n, self.NGRAM):
                j = self.vocab.setdefault(g, len(self.vocab))
                rows.append(i)
                cols.append(j)
        self.M = csr_matrix(
            (np.ones(len(rows), dtype=np.float32), (rows, cols)), shape=(len(self.norm), len(self.vocab))
        )
        self.M.sum_duplicates()
        self.M.data[:] = 1.0
        self.sizes = np.asarray(self.M.sum(axis=1)).ravel()
        self._tr_dir = data_dir / "tr"
        self._translations: dict[str, list[str]] = {}
        self._recent: deque[tuple[float, int]] = deque(maxlen=64)

    # ------------------------------------------------------------ helpers
    def translation(self, lang: str, idx: int) -> str | None:
        if lang not in self._translations:
            f = self._tr_dir / f"{lang}.json"
            if not f.exists():
                self._translations[lang] = []
            else:
                self._translations[lang] = json.loads(f.read_text(encoding="utf-8"))["verses"]
        tr = self._translations[lang]
        return tr[idx] if idx < len(tr) and tr[idx] else None

    def has_translation(self, lang: str) -> bool:
        return (self._tr_dir / f"{lang}.json").exists()

    def label(self, verses: list[int]) -> tuple[str, str]:
        s, a0 = self.keys[verses[0]]
        a1 = self.keys[verses[-1]][1]
        sur = self.surahs.get(s, {})
        rng = f"{a0}" if a0 == a1 else f"{a0}–{a1}"
        en = f"{sur.get('name', 'Surah')} {s}:{rng}"
        ar_name = arabic.strip_diacritics(sur.get("ar", "")).replace("سورة", "").replace("سوره", "").strip()
        ar = f"{ar_name} {str(s).translate(_AR_DIGITS)}:{rng.translate(_AR_DIGITS)}"
        return en, ar

    def _query_vec(self, norm: str) -> tuple[csr_matrix, int]:
        grams = arabic.char_ngrams(norm, self.NGRAM)
        cols = sorted({self.vocab[g] for g in grams if g in self.vocab})
        q = csr_matrix((np.ones(len(cols), dtype=np.float32), ([0] * len(cols), cols)), shape=(1, len(self.vocab)))
        return q, max(1, len(grams))

    # -------------------------------------------------------------- match
    def match(self, text: str, *, now: float | None = None) -> QuranMatch | None:
        norm = arabic.normalize(text)
        if len(norm.split()) < 3:
            return None
        q, qsize = self._query_vec(norm)
        if q.nnz == 0:
            return None
        inter = np.asarray((self.M @ q.T).todense()).ravel()
        cont = inter / np.maximum(self.sizes, 1)  # share of each verse heard
        inside = inter / qsize  # share of the segment that lies in the verse
        qwords = len(norm.split())
        # Whole verses heard, or a quote from inside one long verse.
        cand = np.nonzero((cont >= 0.6) | ((inside >= 0.7) & (qwords >= 5)))[0]
        # The basmala (1:1) shares "الله الرحمن الرحيم" with 1:3: only count it when it was said.
        if "بسم" not in norm:
            cand = cand[cand != 0]
        if cand.size == 0:
            return None
        # Long verse lists happen for very generic text; keep the strongest.
        if cand.size > 60:
            cand = cand[np.argsort(-cont[cand])[:60]]
        cand = np.sort(cand)

        runs: list[list[int]] = []
        for i in cand.tolist():
            if runs and i == runs[-1][-1] + 1 and self.keys[i][0] == self.keys[runs[-1][-1]][0]:
                runs[-1].append(i)
            else:
                runs.append([i])

        best = None
        for run in runs:
            words = int(self.nwords[run].sum())
            quoted = len(run) == 1 and cont[run[0]] < 0.6  # part of one long verse
            if (words < 5 and not quoted) or (quoted and qwords < 5):
                continue  # basmala alone, "الحمد لله رب العالمين" alone, "الم" …
            union = np.asarray(self.M[run].sum(axis=0)).ravel() > 0
            covered = float(union[q.indices].sum())
            coverage = covered / qsize
            key = (coverage, len(run))
            if best is None or key > best[0]:
                best = (key, run, coverage)
        if best is None:
            return None
        _, run, coverage = best
        scores = [float(cont[i]) for i in run]

        inner_ok = all(s >= 0.7 for s in scores[1:-1])
        edges_ok = scores[0] >= 0.5 and scores[-1] >= 0.5
        single_ok = len(run) > 1 or scores[0] >= 0.75
        full = coverage >= 0.8 and inner_ok and edges_ok and single_ok

        if not full and coverage < 0.3 and max(scores) < 0.8:
            return None

        # A verse cut by a pause appears half in this segment, half in the
        # next: do not show the same verse twice within a minute.
        now = time.time() if now is None else now
        recent = {i for t, i in self._recent if now - t < 60}
        shown = [i for i, s in zip(run, scores) if not (i in recent and s < 0.9)]
        if not shown:
            return None
        for i in shown:
            self._recent.append((now, i))
        en, ar = self.label(shown)
        ref = Reference(
            kind="quran",
            label=en,
            label_ar=ar,
            score=coverage,
            detail={"surah": self.keys[shown[0]][0], "ayah_from": self.keys[shown[0]][1], "ayah_to": self.keys[shown[-1]][1]},
        )
        return QuranMatch(verses=shown, full=full, coverage=coverage, reference=ref)

    def official_text(self, m: QuranMatch, lang: str) -> str | None:
        parts = []
        for i in m.verses:
            t = self.translation(lang, i)
            if not t:
                return None
            parts.append(f"{t} ({self.keys[i][1]})" if len(m.verses) > 1 else t)
        return " ".join(parts)

    def reset_recent(self) -> None:
        self._recent.clear()


# ============================================================= Hadith
_MATN_MARKERS = ("رسول الله صلي الله عليه وسلم", "النبي صلي الله عليه وسلم")
_SAYS = {"قال", "يقول", "انه", "قالت", "فقال"}


def _matn(norm: str) -> str:
    """Text after the first mention of the Prophet ﷺ (skips most of the isnad)."""
    pos = -1
    for m in _MATN_MARKERS:
        p = norm.find(m)
        if p != -1 and (pos == -1 or p < pos):
            pos = p + len(m)
    if pos == -1 or pos > len(norm) * 0.8:
        return norm
    words = norm[pos:].split()
    while words and words[0] in _SAYS:
        words.pop(0)
    return " ".join(words[:400]) if len(words) >= 4 else norm


def _h64(s: str) -> int:
    return int.from_bytes(hashlib.blake2b(s.encode("utf-8"), digest_size=8).digest(), "little")


def _shingles(words: list[str], n: int = 3) -> list[str]:
    return [" ".join(words[i : i + n]) for i in range(len(words) - n + 1)]


class HadithIndex:
    VERSION = 2
    MAX_DF = 40

    def __init__(self, data_dir: Path = HADITH_DIR):
        self.books = json.loads((data_dir / "books.json").read_text(encoding="utf-8"))
        self.book_order = list(self.books)
        self.items: list[tuple[str, dict]] = []
        for book in self.book_order:
            for h in json.loads((data_dir / f"{book}.json").read_text(encoding="utf-8")):
                self.items.append((book, h))
        cache = data_dir / "index.npz"
        if cache.exists():
            z = np.load(cache)
            if int(z["version"]) == self.VERSION and int(z["count"]) == len(self.items):
                self.H, self.D, self.nsh = z["H"], z["D"], z["nsh"]
                self.matn = None  # built lazily for verification
                return
        self._build()
        np.savez(cache, version=self.VERSION, count=len(self.items), H=self.H, D=self.D, nsh=self.nsh)

    def _build(self) -> None:
        hashes: list[int] = []
        docs: list[int] = []
        df: Counter[int] = Counter()
        per_doc: list[set[int]] = []
        for hid, (_, h) in enumerate(self.items):
            m = _matn(arabic.normalize(h["ar"]))
            hs = {_h64(s) for s in _shingles(m.split())}
            per_doc.append(hs)
            df.update(hs)
        nsh = np.zeros(len(self.items), dtype=np.int32)
        for hid, hs in enumerate(per_doc):
            keep = [x for x in hs if df[x] <= self.MAX_DF]
            nsh[hid] = len(keep)
            hashes.extend(keep)
            docs.extend([hid] * len(keep))
        H = np.array(hashes, dtype=np.uint64)
        D = np.array(docs, dtype=np.int32)
        order = np.argsort(H, kind="stable")
        self.H, self.D, self.nsh = H[order], D[order], nsh

    def _matn_of(self, hid: int) -> str:
        return _matn(arabic.normalize(self.items[hid][1]["ar"]))

    def reference(self, hid: int, score: float) -> Reference:
        book, h = self.items[hid]
        num = h.get("an") or h["n"]
        try:
            numf = float(num)
            num_s = str(int(numf)) if book == "muslim" or numf.is_integer() else str(num)
        except (TypeError, ValueError):
            num_s = str(num)
        en_book = self.books[book]["en"]
        ar_book = self.books[book]["ar"]
        grade = ""
        if book not in ("bukhari", "muslim") and h.get("g"):
            g = next((g for g in h["g"] if "albani" in g[0].lower()), h["g"][0])
            grade = f"{g[1]} ({g[0]})" if g[1] else ""
        return Reference(
            kind="hadith",
            label=f"{en_book} {num_s}",
            label_ar=f"{ar_book} {num_s.translate(_AR_DIGITS)}",
            score=score,
            detail={"book": book, "number": num_s, "grade": grade, "english": h.get("en", "")[:600]},
        )

    @staticmethod
    def _quoted_region(q_shingles: list[str], hadith_shingles: set[str]) -> tuple[int, int, int]:
        """Best contiguous stretch of the speech that quotes this hadith.

        Returns (matched shingles, first word, last word) of the densest
        cluster of matching shingles, allowing small gaps for mis-heard words.
        """
        pos = [i for i, s in enumerate(q_shingles) if s in hadith_shingles]
        if not pos:
            return 0, 0, 0
        best = (0, 0, 0)
        start = prev = pos[0]
        count = 1
        for p in pos[1:]:
            if p - prev <= 4:  # gap of up to ~3 mis-heard words
                count += 1
            else:
                if count > best[0]:
                    best = (count, start, prev + 2)
                start, count = p, 1
            prev = p
        if count > best[0]:
            best = (count, start, prev + 2)
        return best

    def match(self, text: str, *, max_refs: int = 2, suppress: set[str] | None = None) -> list[Reference]:
        norm = arabic.normalize(text)
        words = norm.split()
        if len(words) < 5:
            return []
        q_list = _shingles(words)
        qs = {_h64(s) for s in q_list}
        counts: Counter[int] = Counter()
        for x in qs:
            lo = np.searchsorted(self.H, np.uint64(x), "left")
            hi = np.searchsorted(self.H, np.uint64(x), "right")
            if hi > lo:
                counts.update(self.D[lo:hi].tolist())
        cands = sorted(((c, hid) for hid, c in counts.items() if c >= 3), reverse=True)[:30]
        verified: list[tuple[float, int, int, int]] = []
        for c, hid in cands:
            matn = self._matn_of(hid)
            m_words = matn.split()
            h_sh = set(_shingles(m_words))
            if suppress and h_sh and len(h_sh & suppress) / len(h_sh) > 0.5:
                continue  # khutbah opening formulas: said every week, not a quote
            matched, w0, w1 = self._quoted_region(q_list, h_sh)
            span = w1 - w0 + 1
            if matched < 4 or span < 6 or matched / max(1, span - 2) < 0.5:
                continue
            region = " ".join(words[w0 : w1 + 1])
            if suppress:
                r_sh = set(_shingles(region.split()))
                if r_sh and len(r_sh & suppress) / len(r_sh) > 0.6:
                    continue
            ratio = fuzz.partial_ratio(region, matn) if len(region) <= len(matn) else fuzz.partial_ratio(matn, region)
            if ratio < 75:
                continue
            frac = matched / max(1, len(h_sh))  # how much of the hadith was quoted
            score = ratio / 100 * min(1.0, 0.6 + frac)
            verified.append((score, matched, self.book_order.index(self.items[hid][0]), hid))
        if not verified:
            return []
        top = max(v[1] for v in verified)
        # Same narration in several collections: prefer the strongest match,
        # then the collection order (Bukhari, Muslim, …), then the first
        # occurrence in that collection (the number people cite).
        verified = [v for v in verified if v[1] >= top * 0.75]
        verified.sort(key=lambda v: (-round(v[0], 1), v[2], -v[1], float(self.items[v[3]][1]["n"])))
        out: list[Reference] = []
        seen_books: set[str] = set()
        for score, _, _, hid in verified:
            book = self.items[hid][0]
            if book in seen_books:
                continue
            seen_books.add(book)
            out.append(self.reference(hid, score))
            if len(out) >= max_refs:
                break
        return out


# ============================================================ facade
# Said in (almost) every khutbah. They are hadith texts themselves (khutbat
# al-hajah), but labelling them every Friday would be noise.
KHUTBAH_FORMULAS = [
    "ان الحمد لله نحمده ونستعينه ونستغفره ونعوذ بالله من شرور انفسنا ومن سييات اعمالنا "
    "من يهده الله فلا مضل له ومن يضلل فلا هادي له واشهد ان لا اله الا الله وحده لا شريك له "
    "واشهد ان محمدا عبده ورسوله",
    "اما بعد فان اصدق الحديث كتاب الله وخير الهدي هدي محمد صلي الله عليه وسلم وشر الامور "
    "محدثاتها وكل محدثه بدعه وكل بدعه ضلاله وكل ضلاله في النار",
    "اما بعد فان خير الحديث كتاب الله وخير الهدي هدي محمد صلي الله عليه وسلم",
]


@dataclass
class Analysis:
    quran: QuranMatch | None
    hadith: list[Reference]

    @property
    def references(self) -> list[Reference]:
        refs = [self.quran.reference] if self.quran else []
        return refs + self.hadith


class ReferenceMatcher:
    """Loads both indexes once; remembers recently shown references."""

    def __init__(self, quran: bool = True, hadith: bool = True):
        t0 = time.time()
        self.quran = QuranIndex() if quran and (QURAN_DIR / "ar.json").exists() else None
        self.hadith = HadithIndex() if hadith and (HADITH_DIR / "books.json").exists() else None
        self.load_seconds = time.time() - t0
        self._recent_hadith: deque[tuple[float, str]] = deque(maxlen=32)
        self._formula_shingles = {s for f in KHUTBAH_FORMULAS for s in _shingles(f.split())}

    def match_hadith(self, text: str, context: str = "") -> list[Reference]:
        if not self.hadith:
            return []
        refs = self.hadith.match(f"{context} {text}".strip(), suppress=self._formula_shingles)
        now = time.time()
        recent = {lbl for t, lbl in self._recent_hadith if now - t < 180}
        if refs and not any(r.label in recent for r in refs):
            for r in refs:
                self._recent_hadith.append((now, r.label))
            return refs
        return []

    def analyze(self, text: str, context: str = "", *, quran: bool = True, hadith: bool = True) -> Analysis:
        q = self.quran.match(text) if (quran and self.quran) else None
        # Speech that is recitation: hadith quoting the same verse are not a separate reference.
        h = [] if (q and q.coverage >= 0.6) or not hadith else self.match_hadith(text, context)
        return Analysis(quran=q, hadith=h)

    def reset(self) -> None:
        self._recent_hadith.clear()
        if self.quran:
            self.quran.reset_recent()
