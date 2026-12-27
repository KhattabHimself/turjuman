"""Session history: one JSON-lines file per live session, plus exports."""

from __future__ import annotations

import json
import re
import time
from datetime import datetime
from pathlib import Path

from . import paths
from .languages import get

_ID = re.compile(r"^[0-9]{8}-[0-9]{6}$")


class SessionLog:
    def __init__(self, meta: dict):
        paths.ensure_dirs()
        self.started = time.time()
        self.id = datetime.fromtimestamp(self.started).strftime("%Y%m%d-%H%M%S")
        self.path = paths.SESSIONS_DIR / f"{self.id}.jsonl"
        self._write({"type": "meta", "started": self.started, **meta})

    def _write(self, record: dict) -> None:
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")

    def line(self, record: dict) -> None:
        self._write({"type": "line", **record})

    def close(self, summary: dict) -> None:
        self._write({"type": "end", "ended": time.time(), **summary})


def _read(path: Path) -> tuple[dict, list[dict], dict]:
    meta, lines, end = {}, [], {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        try:
            rec = json.loads(raw)
        except ValueError:
            continue
        kind = rec.pop("type", "")
        if kind == "meta":
            meta = rec
        elif kind == "line":
            lines.append(rec)
        elif kind == "end":
            end = rec
    return meta, lines, end


def list_sessions() -> list[dict]:
    paths.ensure_dirs()
    out = []
    for p in sorted(paths.SESSIONS_DIR.glob("*.jsonl"), reverse=True):
        try:
            meta, lines, end = _read(p)
        except OSError:
            continue
        if not lines:
            continue
        started = meta.get("started", p.stat().st_mtime)
        dur = (end.get("ended") or (started + (lines[-1].get("end_s") or 0))) - started
        out.append(
            {
                "id": p.stem,
                "started": started,
                "duration_s": max(0, round(dur)),
                "lines": len(lines),
                "languages": sorted(
                    {c for ln in lines for c in (ln.get("tr") or {})},
                    key=lambda c: (c not in meta.get("languages", []), c),
                ),
                "spoken": meta.get("spoken", "ar"),
                "cost": round(sum(ln.get("cost", 0) for ln in lines), 4),
            }
        )
    return out


def load(session_id: str) -> tuple[dict, list[dict]]:
    if not _ID.match(session_id):
        raise FileNotFoundError(session_id)
    meta, lines, _ = _read(paths.SESSIONS_DIR / f"{session_id}.jsonl")
    return meta, lines


def _tr_text(line: dict, lang: str) -> str:
    """The line in `lang`. "ar" in old files, and `spoken` in new ones, is what was said."""
    v = (line.get("tr") or {}).get(lang)
    if v is None and lang == line.get("spoken", "ar"):
        return line.get("ar", "")
    if isinstance(v, dict):
        return v.get("text", "")
    return v or ""


def export_text(lines: list[dict], lang: str) -> str:
    """Plain transcript: Arabic and translation per line."""
    out = []
    known = get(lang)
    lang_name = known.name if known else lang
    for ln in lines:
        t = int(ln.get("start_s", 0))
        stamp = f"[{t // 3600:02d}:{t % 3600 // 60:02d}:{t % 60:02d}]"
        refs = " · ".join(r.get("label", "") for r in ln.get("refs", []))
        out.append(f"{stamp} {str(ln.get('spoken', 'ar')).upper()}: {ln.get('ar', '')}")
        if lang != ln.get("spoken", "ar"):
            out.append(f"{stamp} {lang_name}: {_tr_text(ln, lang)}")
        if refs:
            out.append(f"{stamp} Ref: {refs}")
        out.append("")
    return "\n".join(out)


def export_srt(lines: list[dict], lang: str) -> str:
    from .srt import to_srt

    entries = []
    for ln in lines:
        text = _tr_text(ln, lang)
        if text:
            entries.append((float(ln.get("start_s", 0)), float(ln.get("end_s", 0)), text))
    return to_srt(entries)
