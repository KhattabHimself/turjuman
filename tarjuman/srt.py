"""SubRip (.srt) writer with readable line breaks."""

from __future__ import annotations

import textwrap

MAX_CHARS = 42  # per subtitle line (broadcast convention)
MAX_LINES = 2


def _ts(seconds: float) -> str:
    ms = int(round(max(0.0, seconds) * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _split(start: float, end: float, text: str) -> list[tuple[float, float, str]]:
    """Long text → several cues sharing the time span proportionally."""
    lines = textwrap.wrap(text, MAX_CHARS) or [text]
    chunks = ["\n".join(lines[i : i + MAX_LINES]) for i in range(0, len(lines), MAX_LINES)]
    if len(chunks) == 1:
        return [(start, end, chunks[0])]
    total = sum(len(c) for c in chunks)
    out, t = [], start
    for c in chunks:
        d = (end - start) * len(c) / total
        out.append((t, t + d, c))
        t += d
    return out


def to_srt(entries: list[tuple[float, float, str]]) -> str:
    cues: list[tuple[float, float, str]] = []
    for start, end, text in entries:
        if end <= start:
            end = start + max(1.5, len(text) / 15)
        cues.extend(_split(start, end, text.strip()))
    out = []
    for i, (s, e, t) in enumerate(cues, 1):
        out.append(f"{i}\n{_ts(s)} --> {_ts(e)}\n{t}\n")
    return "\n".join(out)
