"""Quran / hadith recognition on real transcripts of khutbah speech."""

import pytest

from tarjuman import corpus

pytestmark = pytest.mark.skipif(not corpus.is_built(), reason="corpus not downloaded")


@pytest.fixture(scope="module")
def matcher():
    from tarjuman.references import ReferenceMatcher

    return ReferenceMatcher()


def analyze(m, text):
    m.reset()
    return m.analyze(text)


def quran(m, text):
    a = analyze(m, text)
    return a.quran


@pytest.mark.parametrize(
    "text, surah, ayahs",
    [
        ("القارعة ما القارعة وما أدراك ما القارعة يوم يكون الناس كالفراش المبثوث", 101, (1, 4)),
        ("وأما من خفت موازينه فأمه هاوية وما أدراك ما هية نار حامية", 101, (8, 11)),
        ("الحمد لله رب العالمين الرحمن الرحيم مالك يوم الدين", 1, (2, 4)),
        ("ألهاكم التكاثر حتى زرتم المقابر كلا سوف ت كلا سوف تعلمون ثم كلا سوف تعلمون", 102, (1, 4)),
        ("قل هو الله احد الله الصمد لم يلد ولم يولد ولم يكن له كفوا احد", 112, (1, 4)),
        ("يا ايها الذين امنوا اتقوا الله حق تقاته ولا تموتن الا وانتم مسلمون", 3, (102, 102)),
    ],
)
def test_full_recitation(matcher, text, surah, ayahs):
    q = quran(matcher, text)
    assert q is not None and q.full
    d = q.reference.detail
    assert (d["surah"], d["ayah_from"], d["ayah_to"]) == (surah, *ayahs)


def test_full_recitation_uses_published_translation(matcher):
    q = quran(matcher, "قل هو الله احد الله الصمد لم يلد ولم يولد ولم يكن له كفوا احد")
    en = matcher.quran.official_text(q, "en")
    assert en and "(1)" in en and "(4)" in en


@pytest.mark.parametrize(
    "text, surah, ayah",
    [
        ("الناس اتقوا ربكم الذي خلقكم من نفس واحدة وخلق منها زوجها وبث", 4, 1),
        ("أعمالكم ويغفر لكم ذنوبكم ومن يطع الله ورسوله فقد فاز فوزا عظيما أما", 33, 71),
        ("واتقوا الله ويعلمكم الله والله بكل شيء عليم", 2, 282),
    ],
)
def test_quoted_verse(matcher, text, surah, ayah):
    q = quran(matcher, text)
    assert q is not None
    d = q.reference.detail
    assert d["surah"] == surah and d["ayah_from"] <= ayah <= d["ayah_to"]


@pytest.mark.parametrize(
    "text, expected",
    [
        ("فقد روى أبو داود بسند صحيح عن أوس بن أوس رضي الله عنه قال: قال رسول الله صلى الله عليه وسلم: إن من أفضل أيامكم يوم الجمعة فيه خلق آدم وفيه قبض وفيه النفخة وفيه الصعقة فأكثروا علي من الصلاة فيه", ("abudawud", "1047")),
        ("لان يهدي الله بك رجلا واحدا خير لك من ان يكون لك حمر النعم.", ("muslim", "2406")),
        ("نحن الآخرون السابقون يوم القيامة بيد أنهم أوتوا الكتاب من قبلنا", ("bukhari", "876")),
        ("قال النبي صلى الله عليه وسلم إنما الأعمال بالنيات وإنما لكل امرئ ما نوى", ("bukhari", "1")),
        ("عن ابي هريره قال قال رسول الله من كان يؤمن بالله واليوم الاخر فليقل خيرا او ليصمت", ("bukhari", "6018")),
    ],
)
def test_hadith(matcher, text, expected):
    refs = analyze(matcher, text).hadith
    got = {(r.detail["book"], str(r.detail["number"])) for r in refs}
    assert expected in got, got


@pytest.mark.parametrize(
    "text",
    [
        "إن الحمد لله، نحمده ونستعينه، ونعوذ بالله من شرور أنفسنا ومن سيئات أعمالنا",  # khutbah opening
        "أيها الإخوة المؤمنون إن أفضل أيام الأسبوع هو يوم الجمعة",
        "بسم الله الرحمن الرحيم",
        "هو عمال بيصلح دلوقتي إن شاء الله هيكون جاهز يعني",  # Egyptian dialect, unrelated
    ],
)
def test_no_false_references(matcher, text):
    a = analyze(matcher, text)
    assert a.hadith == []
    assert a.quran is None or not a.quran.full


def test_verse_split_by_a_pause_is_not_shown_twice(matcher):
    matcher.reset()
    first = matcher.analyze("قل هو الله احد الله الصمد لم يلد ولم").quran
    second = matcher.analyze("ولم يولد ولم يكن له كفوا احد").quran
    assert first.reference.detail["ayah_to"] == 3
    assert (second.reference.detail["ayah_from"], second.reference.detail["ayah_to"]) == (4, 4)
    matcher.reset()
    matcher.analyze("يا ايها الذين امنوا اتقوا الله حق تقاته ولا تموتن")
    assert matcher.analyze("تقاته ولا تموتن الا وانتم مسلمون").quran is None


def test_verse_recited_again_in_full_is_shown_again(matcher):
    text = "قل هو الله احد الله الصمد لم يلد ولم يولد ولم يكن له كفوا احد"
    matcher.reset()
    assert matcher.analyze(text).quran is not None
    assert matcher.analyze(text).quran is not None
