"""The live pipeline end to end with a fake OpenRouter (no network, no cost)."""

import asyncio
import random

import numpy as np
import pytest

from tarjuman import corpus
from tarjuman.audio.segmenter import Segment
from tarjuman.hub import Hub
from tarjuman.openrouter import ChatResult, OpenRouterError, STTResult
from tarjuman.pipeline import LivePipeline
from tarjuman.settings import Settings

SPOKEN = [
    "أيها الإخوة المؤمنون اتقوا الله",
    "قل هو الله احد الله الصمد لم يلد ولم يولد ولم يكن له كفوا احد",
    "",  # noise: the model returns nothing
    "واعلموا أن الصبر مفتاح الفرج",
]


class FakeClient:
    def __init__(self, fail_chat=None):
        self.fail_chat = fail_chat
        self.chats = []

    async def transcribe(self, wav, *, model, **kw):
        # The WAV carries the sentence index in its first sample; finish out of order.
        idx = int(np.frombuffer(wav[44:46], np.int16)[0])
        await asyncio.sleep(random.uniform(0.0, 0.05) + (0.08 if idx == 0 else 0))
        return STTResult(text=SPOKEN[idx], cost=0.001, latency=0.01, model=model)

    async def chat(self, messages, *, model, **kw):
        if self.fail_chat:
            raise self.fail_chat
        self.chats.append(messages)
        seg = messages[-1]["content"].split("CURRENT SEGMENT:\n")[-1]
        return ChatResult(text=f"<{model.split('/')[0]}> {len(seg)}", cost=0.0001, latency=0.01, model=model)


class Recorder(Hub):
    def __init__(self):
        super().__init__()
        self.events = []

    def _broadcast(self, event, roles=("admin", "screen", "live"), lang=None):
        self.events.append(event)


def seg(i):
    samples = np.zeros(16000, np.int16)
    samples[0] = i
    return Segment(samples=samples, start_s=i * 2.0, end_s=i * 2.0 + 1.5, speech_s=1.4, forced=False)


async def run_pipeline(client, matcher=None, langs=("en", "de")):
    hub = Recorder()
    s = Settings(languages=list(langs), screen_languages=[langs[0]])
    p = LivePipeline(hub=hub, settings=s, client=client, matcher=matcher, device_id="x", on_state=lambda *a: None)
    p._running = True
    for i in range(len(SPOKEN)):
        p._dispatch(seg(i))
    while p._tasks:
        await asyncio.wait(list(p._tasks))
    return hub, p


def test_lines_publish_in_spoken_order_despite_out_of_order_results():
    hub, p = asyncio.run(run_pipeline(FakeClient()))
    lines = [e for e in hub.events if e["t"] == "line"]
    assert [l["id"] for l in lines] == [1, 2, 4]
    assert [e["id"] for e in hub.events if e["t"] == "drop"] == [3]
    trs = [e for e in hub.events if e["t"] == "tr"]
    assert len(trs) == 3 * 2
    assert p.costs.stt == pytest.approx(0.004)
    assert p.lines_done == 3


def test_context_is_passed_to_translation():
    client = FakeClient()
    asyncio.run(run_pipeline(client, langs=("en",)))
    last = client.chats[-1][-1]["content"]
    assert "Previous segments" in last and SPOKEN[0] in last


@pytest.mark.skipif(not corpus.is_built(), reason="corpus not downloaded")
def test_recited_surah_uses_published_translation_without_ai():
    from tarjuman.references import ReferenceMatcher

    client = FakeClient()
    hub, _ = asyncio.run(run_pipeline(client, matcher=ReferenceMatcher(hadith=False)))
    line2 = next(e for e in hub.events if e["t"] == "line" and e["id"] == 2)
    assert line2["quran_full"] and line2["refs"][0]["label"].startswith("Al-Ikhlaas 112:1")
    tr2 = [e for e in hub.events if e["t"] == "tr" and e["id"] == 2]
    assert all(e["official"] for e in tr2) and len(tr2) == 2
    assert not any(SPOKEN[1] in c[-1]["content"].split("CURRENT SEGMENT:")[-1] for c in client.chats)


def test_credit_error_is_reported_once_per_failure_and_lines_survive():
    hub, _ = asyncio.run(run_pipeline(FakeClient(fail_chat=OpenRouterError(402, "no credit")), langs=("en",)))
    errors = [e for e in hub.events if e["t"] == "error"]
    assert errors and "credit" in errors[0]["msg"]
    assert len([e for e in hub.events if e["t"] == "line"]) == 3  # Arabic still shown


# ------------------------------------------------- languages on demand
def tr_langs(hub, line_id=None):
    return {e["lang"] for e in hub.events if e["t"] == "tr" and (line_id is None or e["id"] == line_id)}


async def run_with_viewers(mode, viewers):
    hub = Recorder()
    hub.viewers = lambda: dict(viewers)
    s = Settings(languages=["en"], screen_languages=["en"], language_mode=mode)
    client = FakeClient()
    p = LivePipeline(hub=hub, settings=s, client=client, matcher=None, device_id="x", on_state=lambda *a: None)
    p._running = True
    for i in range(len(SPOKEN)):
        p._dispatch(seg(i))
    while p._tasks:
        await asyncio.wait(list(p._tasks))
    return hub, p, client


def test_all_mode_translates_always_languages_plus_watched_ones():
    hub, _, _ = asyncio.run(run_with_viewers("all", {"tr": 2, "fr": 0}))
    assert tr_langs(hub) == {"en", "tr"}  # fr has no readers left


def test_fixed_mode_ignores_phones_languages():
    hub, _, _ = asyncio.run(run_with_viewers("fixed", {"tr": 2}))
    assert tr_langs(hub) == {"en"}


def test_newly_picked_language_gets_recent_lines():
    async def go():
        viewers = {}
        hub, p, client = await run_with_viewers("all", viewers)
        assert tr_langs(hub) == {"en"}
        hub.viewers = lambda: {"de": 1}
        p.request_language("de")
        p.request_language("de")  # repeated picks within the cooldown add nothing
        while p._tasks:
            await asyncio.wait(list(p._tasks))
        de = [e for e in hub.events if e["t"] == "tr" and e["lang"] == "de"]
        assert sorted(e["id"] for e in de) == [1, 2, 4]  # the 3 most recent spoken lines (3 was noise)
        # a language that is already being translated is not translated twice
        n = len(client.chats)
        p._backfilled.clear()
        p.request_language("en")
        while p._tasks:
            await asyncio.wait(list(p._tasks))
        assert len(client.chats) == n
        # backfill uses the earlier Arabic as context
        assert any(SPOKEN[0] in c[-1]["content"] for c in client.chats[-3:])

    asyncio.run(go())


def test_backfill_only_while_running():
    async def go():
        hub, p, client = await run_with_viewers("all", {})
        p._running = False
        n = len(client.chats)
        p.request_language("de")
        assert not p._tasks and len(client.chats) == n

    asyncio.run(go())
