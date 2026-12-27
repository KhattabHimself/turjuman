"""Spoken translation: what is read, for whom, in which order, at what cost."""

import asyncio
import io

import httpx
import numpy as np
import pytest
from fastapi.testclient import TestClient

from tarjuman.hub import Hub
from tarjuman.openrouter import OpenRouter, OpenRouterError
from tarjuman.server import app_state, public_app
from tarjuman.settings import Settings
from tarjuman.voice import MAX_VOICE_LANGS, VOICE_MODELS, Speaker, speakable, to_mp3
from tests.test_pipeline import SPOKEN, FakeClient, seg

PCM = (np.sin(np.arange(24000) / 10) * 8000).astype(np.int16).tobytes()  # 1 s


class VoiceClient(FakeClient):
    def __init__(self, delays=None, fail=None):
        super().__init__()
        self.spoken, self.delays, self.fail = [], delays or {}, fail

    async def speech(self, text, *, model, voice, instructions=None, **kw):
        self.spoken.append((text, model, voice))
        await asyncio.sleep(self.delays.get(text, 0))
        if self.fail:
            raise self.fail
        return PCM, 24000


class VoiceHub(Hub):
    def __init__(self, listening):
        super().__init__()
        self.listening, self.said, self.events = listening, [], []

    def listeners(self):
        return dict(self.listening)

    def _broadcast(self, event, roles=(), lang=None):
        self.events.append(event)

    def voice(self, line_id, lang, url, seconds):
        self.said.append((line_id, lang, url, seconds))


def speaker(hub, client, **s):
    costs, errors = [], []
    sp = Speaker(hub, client=lambda: client, settings=lambda: Settings(**s), on_cost=costs.append, on_error=errors.append)
    return sp, costs, errors


def test_speakable_text():
    assert speakable('Say, "He is Allah, [who is] One (1) Allah, the Eternal Refuge (2)') == 'Say, "He is Allah, who is One, Allah, the Eternal Refuge'
    assert speakable("The Prophet (ﷺ) said:") == "The Prophet صلى الله عليه وسلم said:"
    assert speakable("আল্লাহ (১) এক") == "আল্লাহ, এক"
    assert speakable("One. (1) Two") == "One. Two"
    for nothing in (None, "", "⚠", "…", " (3) "):
        assert speakable(nothing) is None
    assert len(speakable("word " * 1000)) <= 1500


def test_mp3_is_small_and_complete():
    import av

    mp3, seconds = to_mp3(PCM * 5, 24000)
    assert seconds == 5 and len(mp3) < 24_000
    with av.open(io.BytesIO(mp3)) as f:
        assert sum(fr.samples for fr in f.decode(audio=0)) / 24000 == pytest.approx(5, abs=0.15)


def test_clips_come_in_spoken_order_and_only_for_listeners():
    async def go():
        hub, client = VoiceHub({"en": 2}), VoiceClient({"one": 0.1})
        sp, costs, _ = speaker(hub, client, voice_gender="female")
        a, b, c, d = sp.reserve("en", 1), sp.reserve("en", 2), sp.reserve("en", 3), sp.reserve("de", 1)
        c.set_result("three"), d.set_result("eins"), a.set_result("one"), b.set_result(None)
        await sp.drain(5)
        assert [(i, l) for i, l, _, _ in hub.said] == [(1, "en"), (3, "en")]
        assert {t for t, _, _ in client.spoken} == {"one", "three"}  # nobody listens in German
        assert client.spoken[0][1:] == (VOICE_MODELS[0].id, "sarah")
        assert sum(costs) == pytest.approx(8 * 0.00004)
        token = hub.said[0][2].split("/")[-1][:-4]
        assert len(sp.clip(token)) > 1000

    asyncio.run(go())


def test_switched_off_limited_and_failing():
    async def go():
        hub, client = VoiceHub({"en": 1}), VoiceClient()
        sp, _, _ = speaker(hub, client, voice_enabled=False)
        assert not sp.wanted("en")
        hub.listening = {f"l{i}": 20 - i for i in range(12)}
        sp, _, _ = speaker(hub, client)
        assert sum(sp.wanted(c) for c in hub.listening) == MAX_VOICE_LANGS and sp.wanted("l0")
        hub.listening = {"en": 1}
        sp, costs, errors = speaker(hub, VoiceClient(fail=OpenRouterError(500, "down")))
        sp.reserve("en", 1).set_result("hello")
        await sp.drain(5)
        assert len(errors) == 1 and not hub.said and not costs

    asyncio.run(go())


def test_pipeline_speaks_each_translation_in_order():
    from tarjuman.pipeline import LivePipeline

    async def go():
        hub, client = VoiceHub({"en": 1}), VoiceClient()
        sp, _, _ = speaker(hub, client)
        s = Settings(languages=["en", "de"], screen_languages=["en"])
        p = LivePipeline(hub=hub, settings=s, client=client, matcher=None, device_id="x", on_state=lambda *a: None, speaker=sp)
        p._running = True
        for i in range(len(SPOKEN)):
            p._dispatch(seg(i))
        while p._tasks:
            await asyncio.wait(list(p._tasks))
        await sp.drain(5)
        assert [(i, l) for i, l, _, _ in hub.said] == [(1, "en"), (2, "en"), (4, "en")]

    asyncio.run(go())


def test_only_phones_that_tap_listen_get_clips_over_the_public_link():
    public = TestClient(public_app, base_url="https://abc.trycloudflare.com")
    app_state.hub.clear()
    app_state.push_config()
    app_state.speaker._clips["tok"] = b"mp3"
    # `with public` puts everything on one event loop; the hub is called on that loop.
    with public, public.websocket_connect("/ws/live?lang=en") as a, public.websocket_connect("/ws/live?lang=en") as b:
        a.receive_json(), b.receive_json()
        a.send_json({"t": "listen", "on": True})
        a.send_json([1])  # nonsense is ignored
        a.send_json({"t": "lang", "lang": "en"})  # its reply proves "listen" was handled
        assert a.receive_json()["t"] == "snapshot"
        assert app_state.hub.listeners() == {"en": 1}
        public.portal.call(app_state.hub.voice, 7, "en", "/voice/tok.mp3", 1.0)
        public.portal.call(app_state.hub.translation, 7, "en", "hi")
        assert a.receive_json() == {"t": "voice", "id": 7, "lang": "en", "url": "/voice/tok.mp3", "seconds": 1.0}
        assert b.receive_json()["t"] == "tr"
    r = public.get("/voice/tok.mp3")
    assert r.content == b"mp3" and r.headers["content-type"] == "audio/mpeg"
    assert "media-src 'self' blob:" in r.headers["content-security-policy"]
    assert public.get("/voice/other.mp3").status_code == 404
    assert public.get("/static/voice.js").status_code == 200


# ------------------------------------------------------ low balance
def _client(handler):
    c = OpenRouter("sk-or-test")
    c._client = httpx.AsyncClient(base_url="https://x/api/v1", transport=httpx.MockTransport(handler))
    return c


def _busy(reason):
    return httpx.Response(402, json={"error": {"message": "m", "code": 402, "metadata": {"reason": reason}}}, headers={"Retry-After": "0"})


def test_busy_balance_is_retried_but_empty_balance_is_not():
    calls = []

    def handler(req):
        calls.append(1)
        return _busy("in_flight_budget_exhausted") if len(calls) < 3 else httpx.Response(200, json={"text": "ok"})

    assert asyncio.run(_client(handler).transcribe(b"x", model="m")).text == "ok" and len(calls) == 3
    calls.clear()

    def empty(req):
        calls.append(1)
        return _busy("weight_exceeds_budget")

    with pytest.raises(OpenRouterError) as e:
        asyncio.run(_client(empty).transcribe(b"x", model="m"))
    assert e.value.is_credit and len(calls) == 1


def test_speech_returns_pcm_and_rate():
    ok = lambda req: httpx.Response(200, content=PCM, headers={"content-type": "audio/pcm;rate=44100;channels=1"})
    assert asyncio.run(_client(ok).speech("hi", model="m", voice="v")) == (PCM, 44100)
    bad = lambda req: httpx.Response(200, json={"oops": 1})
    with pytest.raises(OpenRouterError):
        asyncio.run(_client(bad).speech("hi", model="m", voice="v"))
