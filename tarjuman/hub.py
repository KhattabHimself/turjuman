"""Fan-out of live subtitles to every connected browser.

Three kinds of client connect over WebSocket:
  admin  – everything, including levels, costs and errors (local only)
  screen – the projector page; the projector's languages
  live   – an attendee's phone; one language of their choosing

Each client has its own bounded send queue, so one slow phone on a bad
connection can never delay the others.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field

from fastapi import WebSocket

MAX_LINES = 300
QUEUE_SIZE = 200


@dataclass(eq=False)
class Client:
    ws: WebSocket
    role: str  # admin | screen | live
    lang: str | None = None
    show_ar: bool = True
    listen: bool = False  # wants the spoken translation
    queue: asyncio.Queue = field(default_factory=lambda: asyncio.Queue(QUEUE_SIZE))
    connected_at: float = field(default_factory=time.time)


class Hub:
    def __init__(self) -> None:
        self.clients: set[Client] = set()
        self.lines: OrderedDict[int, dict] = OrderedDict()
        self.config: dict = {}
        self.screen_langs: list[str] = []
        self.max_live_clients = 1000
        self.on_watch: Callable[[str], None] | None = None  # a phone started reading a language

    # ---------------------------------------------------------- clients
    def live_count(self) -> int:
        return sum(1 for c in self.clients if c.role == "live")

    def viewers(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for c in self.clients:
            if c.role == "live" and c.lang:
                out[c.lang] = out.get(c.lang, 0) + 1
        return out

    def listeners(self) -> dict[str, int]:
        """Phones with "Listen" switched on, per language."""
        out: dict[str, int] = {}
        for c in self.clients:
            if c.role == "live" and c.listen and c.lang:
                out[c.lang] = out.get(c.lang, 0) + 1
        return out

    def _viewers_changed(self) -> None:
        self.admin({"t": "viewers", "viewers": self.viewers(), "listeners": self.listeners()})

    async def serve(self, client: Client) -> None:
        """Run a connected client until it disconnects."""
        self.clients.add(client)
        self._send(client, self._snapshot(client))
        if client.role == "live":
            self._viewers_changed()
            self._watching(client.lang)
        sender = asyncio.create_task(self._sender(client))
        try:
            while True:
                raw = await client.ws.receive_text()
                if len(raw) > 2000:
                    continue
                try:
                    msg = json.loads(raw)
                except ValueError:
                    continue
                if not isinstance(msg, dict):
                    continue
                if msg.get("t") == "listen" and client.role == "live":
                    client.listen = bool(msg.get("on"))
                    self._viewers_changed()
                if msg.get("t") == "lang" and client.role == "live":
                    lang = str(msg.get("lang") or "")
                    if lang in self.config.get("language_codes", []):
                        client.lang = lang
                        self._send(client, self._snapshot(client))
                        self._viewers_changed()
                        self._watching(lang)
        except Exception:
            pass
        finally:
            sender.cancel()
            self.clients.discard(client)
            if client.role == "live":
                self._viewers_changed()

    def _watching(self, lang: str | None) -> None:
        if lang and self.on_watch:
            try:
                self.on_watch(lang)
            except Exception:
                pass

    async def _sender(self, client: Client) -> None:
        try:
            while True:
                msg = await client.queue.get()
                await asyncio.wait_for(client.ws.send_text(msg), timeout=10)
        except Exception:
            try:
                await client.ws.close()
            except Exception:
                pass

    def _send(self, client: Client, event: dict | str) -> None:
        msg = event if isinstance(event, str) else json.dumps(event, ensure_ascii=False)
        try:
            client.queue.put_nowait(msg)
        except asyncio.QueueFull:
            # Hopelessly behind: drop it; the browser reconnects and resyncs.
            self.clients.discard(client)
            asyncio.get_running_loop().create_task(client.ws.close())

    # --------------------------------------------------------- snapshots
    def _line_for(self, client: Client, line: dict) -> dict:
        out = {k: v for k, v in line.items() if k != "tr"}
        tr = line.get("tr", {})
        if client.role == "admin":
            out["tr"] = tr
        elif client.role == "screen":
            out["tr"] = {k: v for k, v in tr.items() if k in self.screen_langs}
        else:
            out["tr"] = {client.lang: tr[client.lang]} if client.lang in tr else {}
        return out

    def _snapshot(self, client: Client) -> dict:
        lines = list(self.lines.values())[-60:]
        return {
            "t": "snapshot",
            "lines": [self._line_for(client, ln) for ln in lines],
            "config": self.config,
            "lang": client.lang,
        }

    # ----------------------------------------------------------- publish
    def _broadcast(self, event: dict, roles: tuple[str, ...] = ("admin", "screen", "live"), lang: str | None = None) -> None:
        msg = json.dumps(event, ensure_ascii=False)
        for c in list(self.clients):
            if c.role not in roles:
                continue
            if lang is not None:
                if c.role == "live" and c.lang != lang:
                    continue
                if c.role == "screen" and lang not in self.screen_langs:
                    continue
            self._send(c, msg)

    def pending(self, line_id: int) -> None:
        self._broadcast({"t": "pending", "id": line_id})

    def line(self, line: dict) -> None:
        line.setdefault("tr", {})
        self.lines[line["id"]] = line
        while len(self.lines) > MAX_LINES:
            self.lines.popitem(last=False)
        self._broadcast({"t": "line", **{k: v for k, v in line.items() if k != "tr"}})

    def translation(self, line_id: int, lang: str, text: str, official: bool = False) -> None:
        ln = self.lines.get(line_id)
        if ln is not None:
            ln["tr"][lang] = {"text": text, "official": official}
        self._broadcast({"t": "tr", "id": line_id, "lang": lang, "text": text, "official": official}, lang=lang)

    def voice(self, line_id: int, lang: str, url: str, seconds: float) -> None:
        """A sentence can be heard: tell the phones listening in this language."""
        event = json.dumps({"t": "voice", "id": line_id, "lang": lang, "url": url, "seconds": seconds})
        for c in list(self.clients):
            if c.role == "live" and c.listen and c.lang == lang:
                self._send(c, event)

    def drop(self, line_id: int) -> None:
        self.lines.pop(line_id, None)
        self._broadcast({"t": "drop", "id": line_id})

    def clear(self) -> None:
        self.lines.clear()
        self._broadcast({"t": "clear"})

    def set_config(self, config: dict, screen_langs: list[str]) -> None:
        self.config = config
        self.screen_langs = screen_langs
        self._broadcast({"t": "config", "config": config})

    def announce(self, text: str, seconds: int) -> None:
        self._broadcast({"t": "announce", "text": text, "seconds": seconds}, roles=("screen", "live", "admin"))

    def admin(self, event: dict) -> None:
        self._broadcast(event, roles=("admin",))
