"""Speaker talking in another language than Arabic, and cut-off translations."""

import asyncio

import httpx
import pytest

from tarjuman import corpus, languages
from tarjuman.hub import Hub
from tarjuman.openrouter import ChatResult
from tarjuman.pipeline import LivePipeline, active_languages, main_languages, offered_languages, screen_languages
from tarjuman.settings import Settings
from tarjuman.translator import Translator, system_prompt
from tests.test_pipeline import SPOKEN, FakeClient, seg
from tests.test_voice import VoiceClient, VoiceHub, _client, speaker

EN = languages.LANGUAGES["en"]


def test_arabic_replaces_the_spoken_language():
    s = Settings(spoken_language="en", languages=["en", "de"], screen_languages=["en"])
    assert main_languages(s) == ["ar", "de"] and screen_languages(s) == ["ar"]
    assert offered_languages(s)[:2] == ["ar", "de"] and "en" in offered_languages(s)
    assert active_languages(s, Hub()) == ["ar", "de"]
    s = Settings(languages=["en"])
    assert main_languages(s) == ["en"] and "ar" not in offered_languages(s)
    assert Settings(spoken_language="xx").spoken_language == "ar"


def test_english_speech_is_translated_to_arabic_and_shown_as_is_to_english_readers():
    async def go():
        hub, client = VoiceHub({"ar": 1, "en": 1}), VoiceClient()
        hub.viewers = lambda: {"ar": 1, "en": 1}
        heard = []
        orig = client.transcribe

        async def transcribe(wav, *, model, language="ar", prompt=None, **kw):
            heard.append(language)
            return await orig(wav, model=model)

        client.transcribe = transcribe
        sp, _, _ = speaker(hub, client)
        s = Settings(spoken_language="en", languages=["en"], screen_languages=["en"])
        p = LivePipeline(hub=hub, settings=s, client=client, matcher=None, device_id="x", on_state=lambda *a: None, speaker=sp)
        p._running = True
        p._dispatch(seg(0))
        while p._tasks:
            await asyncio.wait(list(p._tasks))
        await sp.drain(5)
        assert heard == ["en"]
        tr = {e["lang"]: e["text"] for e in hub.events if e["t"] == "tr"}
        assert tr["en"] == SPOKEN[0] and tr["ar"] != SPOKEN[0]
        assert "from English into Arabic" in client.chats[0][0]["content"] and len(client.chats) == 1
        assert [l for _, l, _, _ in hub.said] == ["ar"]  # the original is not read back

    asyncio.run(go())


@pytest.mark.skipif(not corpus.is_built(), reason="corpus not downloaded")
def test_arabic_quran_is_never_synthesised():
    from tarjuman.references import ReferenceMatcher

    s = Settings(spoken_language="en")
    p = LivePipeline(hub=VoiceHub({}), settings=s, client=FakeClient(), matcher=ReferenceMatcher(hadith=False), device_id="x", on_state=lambda *a: None)
    assert not p._may_speak("ar", SPOKEN[1]) and not p._may_speak("en", "hello")
    assert p._may_speak("ar", "الأمانة مسؤولية كبيرة على كل واحد منا في عمله وبيته")


def test_arabic_source_prompt_is_unchanged():
    assert "from Arabic" in system_prompt(languages.ARABIC, EN)


def test_cut_off_translation_falls_back_to_another_model():
    class C:
        def __init__(self, *cut):
            self.cut, self.used = list(cut), []

        async def chat(self, messages, *, model, **kw):
            self.used.append(model)
            cut = self.cut.pop(0) if self.cut else False
            return ChatResult(text="half" if cut else "whole sentence", cost=1.0, latency=0, model=model, truncated=cut)

    c = C(True)
    r = asyncio.run(Translator(c, "deepseek/x").translate("نص", EN))
    assert r.text == "whole sentence" and r.cost == 2 and len(c.used) == 2
    r = asyncio.run(Translator(C(*[True] * 9), "deepseek/x").translate("نص", EN))
    assert r.text == "half"


def test_thinking_is_off_or_gets_extra_room():
    import json

    seen = []

    def handler(req):
        b = json.loads(req.content)
        seen.append((b["reasoning"], b["max_tokens"]))
        if b["reasoning"] == {"enabled": False} and b["model"] == "must":
            return httpx.Response(400, json={"error": {"message": "Reasoning is mandatory for this endpoint", "code": 400}})
        return httpx.Response(200, json={"choices": [{"finish_reason": "length", "message": {"content": ""}}]})

    async def go():
        c = _client(handler)
        assert (await c.chat([], model="ok", max_tokens=100)).truncated
        await c.chat([], model="must", max_tokens=100)
        await c.chat([], model="must", max_tokens=100)

    asyncio.run(go())
    assert [m for _, m in seen] == [100, 100, 1600, 1600]
