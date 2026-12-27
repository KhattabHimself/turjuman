"""Adding OpenRouter models by name."""

import asyncio

import pytest
from fastapi.testclient import TestClient

from tarjuman import catalog, settings
from tarjuman.openrouter import OpenRouterError
from tarjuman.server import admin_app, app_state
from tarjuman.settings import CustomModel, Settings
from tarjuman.voice import VOICE_MODELS, choose


def m(mid, name, out, inp=("text",), **kw):
    return {"id": mid, "name": name, "architecture": {"output_modalities": [out], "input_modalities": list(inp)}, **kw}


RAW = [
    m("cohere/transcribe-9", "Cohere: Transcribe 9", "transcription", ("audio",)),
    m("cohere/transcribe-9-nano", "Cohere: Transcribe 9 Nano", "transcription", ("audio",)),
    m("cohere/transcribe-9:batch", "Cohere: Transcribe 9 (batch)", "transcription", ("audio",)),
    m("acme/chat-1", "Acme: Chat 1", "text"),
    m("acme/say", "Acme: Say", "speech", supported_voices=["Zed", "Amy"], pricing={"prompt": "0.00001", "completion": "0"}),
    m("acme/say-tok", "Acme: Say Tok", "speech", pricing={"prompt": "0.0000005", "completion": "0.00001"}),
    m("acme/paint", "Acme: Paint", "image"),
]
MODELS = catalog.parse(RAW)
H = {"X-Tarjuman": "1"}


def test_catalogue_keeps_only_usable_models():
    assert [x.id for x in MODELS] == ["cohere/transcribe-9", "cohere/transcribe-9-nano", "acme/chat-1", "acme/say", "acme/say-tok"]
    assert [x.kind for x in MODELS] == ["stt", "stt", "translation", "voice", "voice"]
    assert MODELS[3].per_char == 0.00001 and MODELS[4].per_second == pytest.approx(0.00025)


@pytest.mark.parametrize("typed", ["Cohere: Transcribe 9 Nano", " cohere/transcribe-9-nano ", "https://openrouter.ai/cohere/transcribe-9-nano?x=1", "transcribe nano"])
def test_names_ids_links_and_parts_are_found(typed):
    assert catalog.find(typed, MODELS).id == "cohere/transcribe-9-nano"


def test_unclear_or_unknown_names_are_explained():
    assert catalog.find("cohere: transcribe 9", MODELS).id == "cohere/transcribe-9"  # exact wins
    with pytest.raises(catalog.ModelNotFound, match="Several.*cohere/transcribe-9, cohere/transcribe-9-nano"):
        catalog.find("cohere", MODELS)
    for bad in ("nonsense", "acme/paint", "  "):
        with pytest.raises(catalog.ModelNotFound):
            catalog.find(bad, MODELS)


def test_add_select_and_remove(monkeypatch):
    async def fetch():
        return MODELS

    calls = []

    class C:
        async def transcribe(self, wav, *, model, **kw):
            calls.append(model)
            if model.endswith("-nano"):
                raise OpenRouterError(400, "language not supported")

    monkeypatch.setattr(catalog, "fetch", fetch)
    monkeypatch.setattr(app_state, "client", C())
    admin = TestClient(admin_app, base_url="http://127.0.0.1:8765")
    add = lambda name: admin.post("/api/models", json={"name": name}, headers=H)
    assert add("nonsense").status_code == 400
    r = add("Cohere: Transcribe 9 Nano")  # fails its test call: not added
    assert r.status_code == 400 and "language not supported" in r.json()["error"] and not app_state.s.custom_models
    r = add("Cohere: Transcribe 9")
    assert r.status_code == 200 and "Speech recognition" in r.json()["message"]
    assert r.json()["options"]["stt_models"][-1]["id"] == "cohere/transcribe-9"
    assert "already" in add("cohere/transcribe-9").json()["message"] and len(calls) == 2
    admin.post("/api/settings", json={"stt_model": "cohere/transcribe-9"}, headers=H)
    assert settings.load().custom_models[0].id == "cohere/transcribe-9"
    assert admin.post("/api/models/remove", json={"id": "cohere/transcribe-9"}, headers=H).status_code == 200
    assert app_state.s.stt_model == settings.STT_MODELS[0][0] and not app_state.s.custom_models
    assert admin.post("/api/models/remove", json={"id": "x"}, headers=H).status_code == 404


def test_added_voice_models_use_their_own_voices():
    mine = [CustomModel(**x.model_dump()) for x in MODELS if x.kind == "voice"]
    model, voice = choose(Settings(custom_models=mine, voice_model="acme/say", voice_name="Amy"))
    assert (model.id, voice) == ("acme/say", "Amy") and model.cost(100, 9) == pytest.approx(0.001)
    assert choose(Settings(custom_models=mine, voice_model="acme/say", voice_name="gone"))[1] == "Zed"
    assert choose(Settings(custom_models=mine, voice_model="acme/say-tok"))[1] is None
    assert choose(Settings(voice_model="removed/model"))[0] is VOICE_MODELS[0]
