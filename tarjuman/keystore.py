"""The OpenRouter API key, kept in the OS keychain (Windows Credential Manager).

The key is never written to settings.json or any log. The environment
variable OPENROUTER_API_KEY is honoured as a fallback (e.g. for tests).
"""

from __future__ import annotations

import os

_SERVICE = "Tarjuman"
_USER = "openrouter_api_key"


def get_key() -> str | None:
    try:
        import keyring

        key = keyring.get_password(_SERVICE, _USER)
        if key:
            return key.strip()
    except Exception:
        pass
    env = os.environ.get("OPENROUTER_API_KEY", "").strip()
    return env or None


def set_key(key: str) -> None:
    import keyring

    keyring.set_password(_SERVICE, _USER, key.strip())


def delete_key() -> None:
    try:
        import keyring

        keyring.delete_password(_SERVICE, _USER)
    except Exception:
        pass


def masked(key: str | None) -> str:
    if not key:
        return ""
    return f"{key[:6]}…{key[-4:]}" if len(key) > 12 else "…"
