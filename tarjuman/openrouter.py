"""Minimal async OpenRouter client: transcription, chat, key info.

Every call returns the provider-reported cost (``usage.cost``), so the app
shows real spending rather than an estimate. Live subtitles cannot wait, so
retries are few and short; the caller decides whether to fall back to
another model.
"""

from __future__ import annotations

import asyncio
import base64
import re
import time
from dataclasses import dataclass, field

import httpx

BASE_URL = "https://openrouter.ai/api/v1"
_RETRY_STATUS = {408, 409, 425, 429, 500, 502, 503, 504, 520, 522, 524, 529}


class OpenRouterError(Exception):
    def __init__(self, status: int | None, message: str, *, reason: str | None = None, retry_after: float | None = None):
        super().__init__(f"{status or 'network'}: {message}")
        self.status = status
        self.message = message
        self.reason = reason
        self.retry_after = retry_after

    @property
    def is_auth(self) -> bool:
        return self.status in (401, 403)

    @property
    def is_credit(self) -> bool:
        return self.status == 402 and not self.is_busy

    @property
    def is_busy(self) -> bool:
        """Low balance: OpenRouter refuses this many calls at once. There is
        still credit, and the same call works moments later."""
        return self.status == 402 and self.reason == "in_flight_budget_exhausted"


@dataclass
class STTResult:
    text: str
    cost: float
    latency: float
    model: str


@dataclass
class ChatResult:
    text: str
    cost: float
    latency: float
    model: str
    usage: dict = field(default_factory=dict)
    truncated: bool = False  # stopped at max_tokens: the text is cut off or empty


def _error_message(resp: httpx.Response) -> str:
    try:
        data = resp.json()
        err = data.get("error") if isinstance(data, dict) else None
        if isinstance(err, dict):
            msg = err.get("message") or str(err)
            meta = err.get("metadata") or {}
            raw = meta.get("raw") if isinstance(meta, dict) else None
            if raw and isinstance(raw, str) and raw not in msg:
                msg = f"{msg} ({raw[:200]})"
            return str(msg)[:400]
        return str(data)[:400]
    except Exception:
        return resp.text[:400]


def _http_error(resp: httpx.Response) -> OpenRouterError:
    reason = retry_after = None
    try:
        reason = resp.json()["error"]["metadata"]["reason"]
    except Exception:
        pass
    try:
        retry_after = float(resp.headers.get("retry-after", ""))
    except ValueError:
        pass
    return OpenRouterError(resp.status_code, _error_message(resp), reason=reason, retry_after=retry_after)


class OpenRouter:
    def __init__(self, api_key: str, *, timeout: float = 30.0, title: str = "Tarjuman"):
        self._must_reason: set[str] = set()  # models that refuse to switch thinking off
        self._client = httpx.AsyncClient(
            base_url=BASE_URL,
            timeout=httpx.Timeout(timeout, connect=10.0),
            headers={
                "Authorization": f"Bearer {api_key}",
                "X-Title": title,
                "HTTP-Referer": "https://localhost/tarjuman",
            },
            limits=httpx.Limits(max_connections=32, max_keepalive_connections=16),
        )

    async def close(self) -> None:
        await self._client.aclose()

    async def _post(self, path: str, payload: dict, *, retries: int, timeout: float | None, raw: bool = False):
        """POST with short retries. Returns the JSON body, or the response itself if `raw`."""
        delay = 0.4
        last: OpenRouterError | None = None
        attempt = busy = 0
        while True:
            try:
                resp = await self._client.post(path, json=payload, timeout=timeout)
            except (httpx.TimeoutException, httpx.TransportError) as e:
                last = OpenRouterError(None, f"{type(e).__name__}: {e}")
            else:
                if resp.status_code == 200:
                    if raw:
                        return resp
                    data = resp.json()
                    # OpenRouter can return 200 with an error body (mid-stream provider failure).
                    if isinstance(data, dict) and data.get("error") and not data.get("choices") and "text" not in data:
                        err = data["error"]
                        code = err.get("code") if isinstance(err, dict) else None
                        last = OpenRouterError(code if isinstance(code, int) else 502, str(err)[:400])
                        if not (isinstance(code, int) and code in _RETRY_STATUS):
                            raise last
                    else:
                        return data
                else:
                    last = _http_error(resp)
                    if last.is_busy and busy < 3:
                        busy += 1  # does not use up a normal retry
                        await asyncio.sleep(min(max(last.retry_after or 1.0, 0.5), 3.0))
                        continue
                    if resp.status_code not in _RETRY_STATUS:
                        raise last
            if attempt >= retries:
                raise last
            attempt += 1
            await asyncio.sleep(delay)
            delay *= 2.5

    async def transcribe(
        self,
        wav: bytes,
        *,
        model: str,
        language: str | None = "ar",
        prompt: str | None = None,
        keyterms: list[str] | None = None,
        retries: int = 1,
        timeout: float = 20.0,
    ) -> STTResult:
        payload: dict = {
            "model": model,
            "input_audio": {"data": base64.b64encode(wav).decode("ascii"), "format": "wav"},
            "response_format": "json",
        }
        if language:
            payload["language"] = language
        if prompt:
            payload["prompt"] = prompt[-800:]
        if keyterms:
            payload["keyterms"] = keyterms[:100]
        t0 = time.perf_counter()
        data = await self._post("/audio/transcriptions", payload, retries=retries, timeout=timeout)
        usage = data.get("usage") or {}
        return STTResult(
            text=(data.get("text") or "").strip(),
            cost=float(usage.get("cost") or 0.0),
            latency=time.perf_counter() - t0,
            model=model,
        )

    async def chat(
        self,
        messages: list[dict],
        *,
        model: str,
        max_tokens: int = 500,
        temperature: float = 0.2,
        retries: int = 1,
        timeout: float = 20.0,
        reasoning_off: bool = True,
    ) -> ChatResult:
        payload: dict = {
            "model": model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "usage": {"include": True},
            # Live subtitles: route to the fastest provider serving this model.
            "provider": {"sort": "latency"},
        }

        def think_minimally() -> None:
            # Thinking counts towards max_tokens: without extra room it can
            # use up the whole answer.
            payload["reasoning"] = {"effort": "minimal", "exclude": True}
            payload["max_tokens"] = max_tokens + 1500

        if reasoning_off:
            # Thinking adds seconds of latency for no benefit in translation.
            # (Asking for "minimal" effort is not enough: some models think anyway.)
            payload["reasoning"] = {"enabled": False}
            if model in self._must_reason:
                think_minimally()
        t0 = time.perf_counter()
        try:
            data = await self._post("/chat/completions", payload, retries=retries, timeout=timeout)
        except OpenRouterError as e:
            if reasoning_off and model not in self._must_reason and e.status == 400 and "reason" in e.message.lower():
                self._must_reason.add(model)
                think_minimally()
                data = await self._post("/chat/completions", payload, retries=retries, timeout=timeout)
            else:
                raise
        choices = data.get("choices") or []
        text = ""
        if choices:
            msg = choices[0].get("message") or {}
            text = msg.get("content") or ""
            if isinstance(text, list):  # some providers return content parts
                text = "".join(p.get("text", "") for p in text if isinstance(p, dict))
        usage = data.get("usage") or {}
        return ChatResult(
            text=str(text).strip(),
            cost=float(usage.get("cost") or 0.0),
            latency=time.perf_counter() - t0,
            model=str(data.get("model") or model),
            usage=usage,
            truncated=bool(choices) and choices[0].get("finish_reason") == "length",
        )

    async def speech(
        self, text: str, *, model: str, voice: str | None, instructions: str | None = None, retries: int = 1, timeout: float = 15.0
    ) -> tuple[bytes, int]:
        """Text → (mono 16-bit PCM, sample rate)."""
        payload: dict = {"model": model, "input": text, "response_format": "pcm"}
        if voice:
            payload["voice"] = voice
        if instructions:
            payload["instructions"] = instructions
        resp = await self._post("/audio/speech", payload, retries=retries, timeout=timeout, raw=True)
        ctype = resp.headers.get("content-type", "")
        if not ctype.startswith("audio/") or len(resp.content) < 1000:
            raise OpenRouterError(502, f"no audio returned ({ctype or 'unknown type'})")
        rate = re.search(r"rate=(\d+)", ctype)
        return resp.content, int(rate.group(1)) if rate else 24000

    async def key_info(self) -> dict:
        resp = await self._client.get("/key", timeout=10.0)
        if resp.status_code != 200:
            raise OpenRouterError(resp.status_code, _error_message(resp))
        return (resp.json() or {}).get("data") or {}

    async def credits(self) -> dict | None:
        """Account credit balance (total_credits, total_usage), if the key may read it."""
        try:
            resp = await self._client.get("/credits", timeout=10.0)
            if resp.status_code == 200:
                return (resp.json() or {}).get("data")
        except httpx.HTTPError:
            pass
        return None
