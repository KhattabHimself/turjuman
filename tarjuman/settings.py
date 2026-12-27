"""User settings, persisted as JSON in the user folder."""

from __future__ import annotations

import json
import threading
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from . import languages, paths

# Models offered in the admin page. The first of each list is the default.
STT_MODELS: list[tuple[str, str]] = [
    ("openai/gpt-4o-transcribe", "OpenAI GPT-4o Transcribe (recommended)"),
    ("openai/gpt-transcribe", "OpenAI GPT Transcribe (newest)"),
    ("openai/gpt-4o-mini-transcribe", "OpenAI GPT-4o mini Transcribe (cheaper)"),
    ("elevenlabs/scribe-v2", "ElevenLabs Scribe v2"),
    ("google/gemini-3.5-transcribe", "Google Gemini 3.5 Transcribe"),
    ("openai/whisper-large-v3-turbo", "Whisper large-v3 turbo (fastest)"),
    ("openai/whisper-large-v3", "Whisper large-v3"),
    ("cohere/transcribe-2", "Cohere Transcribe 2 (good with echo, cheap)"),
    ("cohere/transcribe-2-nano", "Cohere Transcribe 2 Nano (cheapest)"),
    ("deepgram/nova-3", "Deepgram Nova 3"),
    ("microsoft/mai-transcribe-2.5", "Microsoft MAI Transcribe 2.5"),
    ("mistralai/voxtral-small-transcribe-3-0", "Mistral Voxtral Small Transcribe"),
]

TRANSLATION_MODELS: list[tuple[str, str]] = [
    ("google/gemini-3.1-flash-lite", "Google Gemini 3.1 Flash Lite (recommended)"),
    ("anthropic/claude-haiku-5.5", "Anthropic Claude Haiku 5.5"),
    ("openai/gpt-5.6-luna", "OpenAI GPT-5.6 Luna"),
    ("google/gemini-3.5-flash-lite", "Google Gemini 3.5 Flash Lite"),
    ("deepseek/deepseek-v4.1-flash", "DeepSeek V4.1 Flash (cheapest)"),
    ("anthropic/claude-sonnet-5.5", "Anthropic Claude Sonnet 5.5 (highest quality, slower)"),
]


class CustomModel(BaseModel):
    """A model the user added by name on the Settings tab."""

    id: str
    label: str
    kind: Literal["stt", "translation", "voice"]
    voices: list[str] = Field(default_factory=list)
    per_char: float = 0.0  # voice only, USD
    per_second: float = 0.0


class Settings(BaseModel):
    # Audio
    input_device: str | None = None  # device id from audio.devices.list_devices()
    pause_ms: int = Field(550, ge=200, le=2000)  # silence that ends a sentence
    min_segment_s: float = Field(1.6, ge=0.5, le=10)
    max_segment_s: float = Field(11.0, ge=4, le=25)
    vad_level: int = Field(2, ge=0, le=3)  # webrtcvad aggressiveness
    save_audio: bool = False  # keep the session's audio (WAV) for review

    # AI
    stt_model: str = STT_MODELS[0][0]
    translation_model: str = TRANSLATION_MODELS[0][0]
    custom_models: list[CustomModel] = Field(default_factory=list)
    dialect_hint: str = ""  # e.g. "Egyptian Arabic", improves STT prompts

    # Languages
    spoken_language: str = "ar"  # what the speaker talks in; if not Arabic, Arabic becomes a translation
    languages: list[str] = Field(default_factory=lambda: ["en"])  # always translated; listed first on phones
    # "all": phones may pick any language; it is translated while someone reads it.
    # "fixed": phones may pick only `languages`.
    language_mode: Literal["all", "fixed"] = "all"
    screen_languages: list[str] = Field(default_factory=lambda: ["en"])  # max 2 on projector
    screen_show_arabic: bool = True

    # Spoken translation on phones ("Listen"); costs money only while someone listens
    voice_enabled: bool = True
    voice_model: str = "elevenlabs/eleven-v4-turbo"  # see voice.VOICE_MODELS
    voice_gender: Literal["male", "female"] = "male"
    voice_name: str = ""  # for voice models the user added

    # References
    quran_matching: bool = True
    hadith_matching: bool = True

    # Projector appearance
    screen_font_px: int = Field(54, ge=20, le=140)
    screen_lines: int = Field(3, ge=1, le=8)
    screen_theme: Literal["dark", "light"] = "dark"
    screen_show_qr: bool = True

    # Sharing
    share_mode: Literal["internet", "lan", "off"] = "internet"
    admin_port: int = 8765
    public_port: int = 8766

    @field_validator("spoken_language")
    @classmethod
    def _known_spoken(cls, v: str) -> str:
        return v if languages.get(v) else "ar"

    @field_validator("languages")
    @classmethod
    def _known_languages(cls, v: list[str]) -> list[str]:
        seen: list[str] = []
        for c in v:
            if c in languages.LANGUAGES and c not in seen:
                seen.append(c)
        return seen or ["en"]

    @field_validator("screen_languages")
    @classmethod
    def _screen_languages(cls, v: list[str]) -> list[str]:
        seen: list[str] = []
        for c in v:
            if c in languages.LANGUAGES and c not in seen:
                seen.append(c)
        return seen[:2]


_lock = threading.Lock()
_cached: Settings | None = None


def _package_defaults() -> Settings:
    """First start on a new computer: use the settings shipped with the
    package (defaults/settings.json), if any."""
    try:
        data = json.loads((paths.PROJECT_DIR / "defaults" / "settings.json").read_text(encoding="utf-8"))
        return Settings.model_validate(data)
    except Exception:
        return Settings()


def load() -> Settings:
    global _cached
    with _lock:
        if _cached is not None:
            return _cached.model_copy(deep=True)
        try:
            data = json.loads(paths.SETTINGS_FILE.read_text(encoding="utf-8"))
            _cached = Settings.model_validate(data)
        except FileNotFoundError:
            _cached = _package_defaults()
        except Exception:
            # A corrupt file must never stop the app before a khutbah.
            _cached = Settings()
        return _cached.model_copy(deep=True)


def save(s: Settings) -> Settings:
    global _cached
    s = Settings.model_validate(s.model_dump())
    # Projector languages must be among the offered languages.
    s.screen_languages = [c for c in s.screen_languages if c in s.languages][:2] or s.languages[:1]
    with _lock:
        paths.ensure_dirs()
        tmp = paths.SETTINGS_FILE.with_suffix(".tmp")
        tmp.write_text(s.model_dump_json(indent=2), encoding="utf-8")
        tmp.replace(paths.SETTINGS_FILE)
        _cached = s
    return s.model_copy(deep=True)


def update(patch: dict) -> Settings:
    current = load().model_dump()
    current.update({k: v for k, v in patch.items() if k in Settings.model_fields})
    return save(Settings.model_validate(current))
