"""A short scripted khutbah excerpt, played to every screen without any AI
calls: for positioning the projector and trying the phone page. Only a phone
that taps "Listen" causes a cost (the voice, about a cent or two)."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable

from . import languages
from .hub import Hub
from .references import Analysis, ReferenceMatcher
from .voice import Speaker

SCRIPT: list[tuple[str, dict[str, str]]] = [
    (
        "أيها الإخوة المؤمنون، اتقوا الله حق التقوى، واعلموا أن الدنيا دار ممر",
        {
            "en": "Dear believers, fear Allah as He deserves to be feared, and know that this world is only a place of passage.",
            "de": "Liebe Gläubige, fürchtet Allah, wie Er es verdient, und wisst, dass diese Welt nur ein Ort des Durchgangs ist.",
            "fr": "Chers croyants, craignez Allah comme Il mérite d'être craint, et sachez que ce monde n'est qu'un lieu de passage.",
            "tr": "Değerli müminler, Allah'tan hakkıyla korkun ve bilin ki dünya bir geçiş yeridir.",
            "ur": "اے مومن بھائیو! اللہ سے ویسے ڈرو جیسا اس سے ڈرنے کا حق ہے، اور جان لو کہ دنیا ایک گزرگاہ ہے۔",
        },
    ),
    ("قل هو الله احد الله الصمد لم يلد ولم يولد ولم يكن له كفوا احد", {}),  # Quran: published translation
    (
        "قال رسول الله صلى الله عليه وسلم إنما الأعمال بالنيات وإنما لكل امرئ ما نوى",
        {
            "en": "The Messenger of Allah ﷺ said: “Actions are only by intentions, and every person will have only what he intended.”",
            "de": "Der Gesandte Allahs ﷺ sagte: „Die Taten sind nur gemäß den Absichten, und jedem steht nur das zu, was er beabsichtigt hat.“",
            "fr": "Le Messager d'Allah ﷺ a dit : « Les actes ne valent que par les intentions, et chacun n'aura que ce qu'il a eu l'intention de faire. »",
            "tr": "Allah'ın Resulü ﷺ şöyle buyurdu: “Ameller ancak niyetlere göredir ve herkese yalnızca niyet ettiği şey vardır.”",
            "ur": "رسول اللہ ﷺ نے فرمایا: ”اعمال کا دارومدار نیتوں پر ہے، اور ہر شخص کو وہی ملے گا جس کی اس نے نیت کی۔“",
        },
    ),
    (
        "فلنصحح نياتنا في كل عمل نعمله، صغيرا كان أو كبيرا",
        {
            "en": "So let us correct our intentions in every deed we do, whether small or great.",
            "de": "So lasst uns unsere Absichten bei jeder Tat berichtigen, ob klein oder groß.",
            "fr": "Corrigeons donc nos intentions dans chacune de nos actions, petite ou grande.",
            "tr": "O hâlde küçük olsun büyük olsun, yaptığımız her işte niyetlerimizi düzeltelim.",
            "ur": "پس آئیے ہم ہر عمل میں اپنی نیت درست کریں، چاہے وہ چھوٹا ہو یا بڑا۔",
        },
    ),
]

DEMO_ID_BASE = 1_000_000


async def play(hub: Hub, matcher: ReferenceMatcher | None, langs: Callable[[], list[str]], speaker: Speaker | None = None) -> None:
    hub.clear()
    if matcher:
        matcher.reset()
    t0 = time.time()
    for n, (ar, canned) in enumerate(SCRIPT):
        line_id = DEMO_ID_BASE + n
        hub.pending(line_id)
        await asyncio.sleep(1.4)
        analysis = matcher.analyze(ar) if matcher else Analysis(quran=None, hadith=[])
        hub.line(
            {
                "id": line_id,
                "ts": time.time(),
                "start_s": round(time.time() - t0, 2),
                "end_s": round(time.time() - t0 + 4, 2),
                "ar": ar,
                "refs": [r.as_dict() for r in analysis.references],
                "quran_full": bool(analysis.quran and analysis.quran.full),
                "demo": True,
            }
        )
        await asyncio.sleep(0.8)
        for code in langs():  # asked per line: phones may join mid-demo
            official = None
            if analysis.quran and analysis.quran.full and matcher and matcher.quran:
                official = matcher.quran.official_text(analysis.quran, code)
            if official:
                text = official
                hub.translation(line_id, code, official, True)
            elif code == "ar":  # the script itself is Arabic
                hub.translation(line_id, code, ar, False)
            else:
                name = languages.LANGUAGES[code].name
                text = canned.get(code) or (f"[{name} — demo text] " + canned.get("en", ""))
                hub.translation(line_id, code, text, False)
            if speaker and (official or code in canned):
                speaker.reserve(code, line_id).set_result(text)
        await asyncio.sleep(3.5)
    if matcher:
        matcher.reset()
