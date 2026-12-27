"""Filesystem locations.

Static reference data (Quran, hadith) lives next to the code in ``data/``;
everything per-user (settings, session history, downloaded tools) lives in
the user's application-data folder so the project folder stays clean.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
PACKAGE_DIR = Path(__file__).resolve().parent
STATIC_DIR = PACKAGE_DIR / "static"
DATA_DIR = PROJECT_DIR / "data"


def _user_dir() -> Path:
    override = os.environ.get("TARJUMAN_HOME")
    if override:
        return Path(override)
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / "Tarjuman"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Tarjuman"
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / "tarjuman"


USER_DIR = _user_dir()
SETTINGS_FILE = USER_DIR / "settings.json"
SESSIONS_DIR = USER_DIR / "sessions"
BATCH_DIR = USER_DIR / "batch"
BIN_DIR = USER_DIR / "bin"
LOG_DIR = USER_DIR / "logs"


def ensure_dirs() -> None:
    for d in (USER_DIR, SESSIONS_DIR, BATCH_DIR, BIN_DIR, LOG_DIR):
        d.mkdir(parents=True, exist_ok=True)
