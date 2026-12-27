"""OpenRouter's model list: turns a name typed on the Settings tab into a
model the app can use, and works out what it is for."""

from __future__ import annotations

import time

import httpx

from .openrouter import BASE_URL
from .settings import CustomModel

_KINDS = {"transcription": "stt", "text": "translation", "speech": "voice"}
KIND_NAMES = {"stt": "Speech recognition", "translation": "Translation", "voice": "Voice"}
_cache: tuple[float, list[CustomModel]] | None = None


class ModelNotFound(ValueError):
    pass


def _price(m: dict, key: str) -> float:
    try:
        return max(0.0, float((m.get("pricing") or {}).get(key) or 0))
    except (TypeError, ValueError):
        return 0.0


def parse(models: list[dict]) -> list[CustomModel]:
    """Models usable live: one known output type, and not a delayed batch variant."""
    out = []
    for m in models:
        mid = str(m.get("id") or "")
        arch = m.get("architecture") or {}
        kinds = arch.get("output_modalities") or []
        if len(kinds) != 1 or kinds[0] not in _KINDS or not mid or mid.endswith(":batch"):
            continue
        if kinds[0] == "text" and "text" not in (arch.get("input_modalities") or ["text"]):
            continue
        item = CustomModel(id=mid, label=str(m.get("name") or mid), kind=_KINDS[kinds[0]])
        if item.kind == "voice":
            item.voices = [str(v) for v in m.get("supported_voices") or []]
            if _price(m, "completion"):
                item.per_second = 25 * _price(m, "completion")  # audio tokens, about 25 per second
            else:
                item.per_char = _price(m, "prompt")
        out.append(item)
    return out


async def fetch() -> list[CustomModel]:
    """The catalogue (public, no key needed), cached for an hour."""
    global _cache
    if _cache and time.monotonic() - _cache[0] < 3600:
        return _cache[1]
    async with httpx.AsyncClient(timeout=20) as c:
        r = await c.get(f"{BASE_URL}/models", params={"output_modalities": "all"})
        r.raise_for_status()
        models = parse(r.json()["data"])
    _cache = (time.monotonic(), models)
    return models


def find(typed: str, models: list[CustomModel]) -> CustomModel:
    """Accepts an id, the display name, or a link to the model's page."""
    q = typed.strip().split("?")[0].rstrip("/")
    if "openrouter.ai/" in q:
        q = q.split("openrouter.ai/", 1)[1].removeprefix("models/")
    q = " ".join(q.lower().split())
    if not q:
        raise ModelNotFound("Type a model name first.")
    for m in models:
        if q in (m.id.lower(), m.label.lower()):
            return m
    words = q.replace(":", " ").replace("/", " ").replace("-", " ").split()
    close = [m for m in models if all(w in f"{m.id} {m.label}".lower() for w in words)]
    if len(close) == 1:
        return close[0]
    if close:
        close.sort(key=lambda m: len(m.id))
        more = f" (and {len(close) - 5} more)" if len(close) > 5 else ""
        raise ModelNotFound("Several models match. Use one of these: " + ", ".join(m.id for m in close[:5]) + more)
    raise ModelNotFound(f"OpenRouter has no speech recognition, translation or voice model called \u201c{typed.strip()[:80]}\u201d.")
