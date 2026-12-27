"""Target languages offered to attendees.

``quran`` names the published translation (fawazahmed0/quran-api edition)
shown verbatim when a recited verse is recognised; the AI translates
everything else.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Language:
    code: str
    name: str  # English name (admin page)
    native: str  # shown to attendees
    rtl: bool
    quran: str | None  # quran-api edition id, None = AI only


LANGUAGES: dict[str, Language] = {
    lang.code: lang
    for lang in [
        Language("en", "English", "English", False, "eng-ummmuhammad"),
        Language("de", "German", "Deutsch", False, "deu-asfbubenheimand"),
        Language("fr", "French", "Français", False, "fra-muhammadhamidul"),
        Language("es", "Spanish", "Español", False, "spa-juliocortes"),
        Language("it", "Italian", "Italiano", False, "ita-hamzarobertopic"),
        Language("nl", "Dutch", "Nederlands", False, "nld-fredleemhuis"),
        Language("pt", "Portuguese", "Português", False, "por-helminasr"),
        Language("sv", "Swedish", "Svenska", False, "swe-knutbernstrom"),
        Language("tr", "Turkish", "Türkçe", False, "tur-diyanetisleri"),
        Language("bs", "Bosnian", "Bosanski", False, "bos-besimkorkut"),
        Language("sq", "Albanian", "Shqip", False, "sqi-sherifahmeti"),
        Language("ru", "Russian", "Русский", False, "rus-elmirkuliev"),
        Language("uk", "Ukrainian", "Українська", False, "ukr-mykhayloyakubov"),
        Language("ur", "Urdu", "اردو", True, "urd-fatehmuhammadja"),
        Language("fa", "Persian", "فارسی", True, "fas-hussainansarian"),
        Language("ps", "Pashto", "پښتو", True, "pus-zakariaabulsala"),
        Language("ku", "Kurdish", "Kurdî", False, None),
        Language("hi", "Hindi", "हिन्दी", False, "hin-suhelfarooqkhan"),
        Language("bn", "Bengali", "বাংলা", False, "ben-muhiuddinkhan"),
        Language("ta", "Tamil", "தமிழ்", False, "tam-janturstfoundat"),
        Language("ml", "Malayalam", "മലയാളം", False, "mal-abdulhameedmada"),
        Language("id", "Indonesian", "Bahasa Indonesia", False, "ind-indonesianislam"),
        Language("ms", "Malay", "Bahasa Melayu", False, "msa-abdullahmuhamma"),
        Language("so", "Somali", "Soomaali", False, "som-mahmudmuhammada"),
        Language("sw", "Swahili", "Kiswahili", False, "swa-alimuhsinalbarw"),
        Language("ha", "Hausa", "Hausa", False, "hau-abubakarmahmoud"),
        Language("am", "Amharic", "አማርኛ", False, "amh-muhammedsadiqan"),
        Language("zh", "Chinese", "中文", False, "zho-majian"),
        Language("ja", "Japanese", "日本語", False, "jpn-ryoichimita"),
        Language("ko", "Korean", "한국어", False, "kor-hamidchoi"),
        Language("vi", "Vietnamese", "Tiếng Việt", False, "vie-rowwadtranslati"),
        Language("th", "Thai", "ไทย", False, "tha-kingfahadquranc"),
        Language("uz", "Uzbek", "Oʻzbekcha", False, "uzb-muhammadsodikmu"),
        Language("az", "Azerbaijani", "Azərbaycanca", False, "aze-alikhanmusayev"),
        Language("pl", "Polish", "Polski", False, "pol-jozefabielawski"),
    ]
}

# The source language: Arabic. Attendees can show it alongside a translation.
ARABIC = Language("ar", "Arabic", "العربية", True, None)


def get(code: str) -> Language | None:
    if code == "ar":
        return ARABIC
    return LANGUAGES.get(code)


def public_list(codes: list[str]) -> list[dict]:
    """The languages an attendee may pick, in the admin's order."""
    out = []
    for c in codes:
        lang = get(c)
        if lang:
            out.append({"code": lang.code, "name": lang.name, "native": lang.native, "rtl": lang.rtl})
    return out
