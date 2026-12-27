"""Security boundaries and live fan-out."""

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from tarjuman.server import admin_app, app_state, public_app

ADMIN = "http://127.0.0.1:8765"
H = {"X-Tarjuman": "1"}


@pytest.fixture()
def admin():
    return TestClient(admin_app, base_url=ADMIN)


@pytest.fixture()
def public():
    return TestClient(public_app, base_url="https://abc.trycloudflare.com")


# ------------------------------------------------------- public server
@pytest.mark.parametrize("path", ["/api/state", "/api/settings", "/screen", "/preview", "/static/admin.js", "/static/admin.html", "/api/qr.svg", "/docs", "/openapi.json"])
def test_public_server_exposes_no_admin_surface(public, path):
    assert public.get(path).status_code == 404


def test_public_server_serves_phone_page(public):
    r = public.get("/")
    assert r.status_code == 200 and "live.js" in r.text
    assert public.get("/static/live.js").status_code == 200
    assert "default-src 'self'" in r.headers["content-security-policy"]


def test_public_server_has_no_admin_websocket(public):
    with pytest.raises(Exception):
        with public.websocket_connect("/ws/admin"):
            pass


# -------------------------------------------------------- admin server
def test_admin_rejects_foreign_host():
    c = TestClient(admin_app, base_url="http://evil.example:8765")
    assert c.get("/api/state").status_code == 403


def test_admin_writes_need_custom_header(admin):
    assert admin.post("/api/settings", json={"screen_lines": 4}).status_code == 403
    r = admin.post("/api/settings", json={"screen_lines": 4}, headers=H)
    assert r.status_code == 200 and r.json()["settings"]["screen_lines"] == 4


def test_admin_validates_settings(admin):
    r = admin.post("/api/settings", json={"screen_lines": 99}, headers=H)
    assert r.status_code == 400
    r = admin.post("/api/settings", json={"languages": ["en", "xx", "de"]}, headers=H)
    assert r.json()["settings"]["languages"] == ["en", "de"]


def test_admin_websocket_rejects_other_origins(admin):
    with pytest.raises(WebSocketDisconnect):
        with admin.websocket_connect("/ws/admin", headers={"origin": "https://evil.example"}) as ws:
            ws.receive_json()


def test_start_without_key_explains(admin, monkeypatch):
    monkeypatch.setattr(app_state, "client", None)
    r = admin.post("/api/start", headers=H)
    assert r.status_code == 400 and "OpenRouter key" in r.json()["error"]


def test_key_format_checked(admin):
    r = admin.post("/api/key", json={"key": "hello"}, headers=H)
    assert r.status_code == 400


def test_options_and_export_validation(admin):
    o = admin.get("/api/options").json()
    assert o["stt_models"][0]["id"] and o["translation_models"][0]["label"]
    assert admin.get("/api/sessions/../../etc/export").status_code == 404
    assert admin.get("/api/sessions/20260101-000000/export?lang=en").status_code == 404


# -------------------------------------------------------------- fan-out
def test_each_phone_gets_only_its_language(admin, public):
    admin.post("/api/settings", json={"languages": ["en", "de", "tr"], "screen_languages": ["de"]}, headers=H)
    hub = app_state.hub
    with public.websocket_connect("/ws/live?lang=en") as en, public.websocket_connect("/ws/live?lang=tr") as tr, \
            admin.websocket_connect("/ws/screen", headers={"origin": ADMIN}) as screen:
        for ws in (en, tr, screen):
            assert ws.receive_json()["t"] == "snapshot"
        assert hub.viewers() == {"en": 1, "tr": 1}
        hub.line({"id": 1, "ar": "السلام عليكم", "refs": []})
        hub.translation(1, "de", "Friede sei mit euch")
        hub.translation(1, "en", "Peace be upon you")
        for ws in (en, tr, screen):
            assert ws.receive_json()["t"] == "line"
        assert en.receive_json() == {"t": "tr", "id": 1, "lang": "en", "text": "Peace be upon you", "official": False}
        assert screen.receive_json()["lang"] == "de"
        hub.translation(1, "tr", "Selam")
        assert tr.receive_json()["text"] == "Selam"  # tr never received de/en
        # switching language resends the history in the new language
        en.send_json({"t": "lang", "lang": "de"})
        snap = en.receive_json()
        assert snap["t"] == "snapshot" and snap["lines"][-1]["tr"] == {"de": {"text": "Friede sei mit euch", "official": False}}
        # unknown languages are ignored
        en.send_json({"t": "lang", "lang": "xx"})
        hub.translation(1, "de", "Friede!")
        assert en.receive_json()["text"] == "Friede!"
    hub.clear()


# ---------------------------------------------------- language choice
def test_phones_can_pick_any_language_in_all_mode(admin, public):
    admin.post("/api/settings", json={"languages": ["en", "de"], "language_mode": "all"}, headers=H)
    cfg = app_state.public_config()
    assert len(cfg["language_codes"]) == 35 and cfg["language_codes"][:2] == ["en", "de"]
    assert [l["main"] for l in cfg["languages"][:3]] == [True, True, False]
    watched = []
    app_state.hub.on_watch = watched.append
    try:
        with public.websocket_connect("/ws/live?lang=so") as ws:
            assert ws.receive_json()["lang"] == "so"
            assert "so" in admin.get("/api/state").json()["active_languages"]
            ws.send_json({"t": "lang", "lang": "ja"})
            assert ws.receive_json()["lang"] == "ja"
        assert watched == ["so", "ja"]
    finally:
        app_state.hub.on_watch = app_state._on_watch


def test_fixed_mode_limits_phones_to_ticked_languages(admin, public):
    admin.post("/api/settings", json={"languages": ["en", "de"], "language_mode": "fixed"}, headers=H)
    try:
        assert app_state.public_config()["language_codes"] == ["en", "de"]
        with public.websocket_connect("/ws/live?lang=so") as ws:
            assert ws.receive_json()["lang"] == "en"  # not offered: falls back to the first language
            ws.send_json({"t": "lang", "lang": "ja"})  # ignored
            ws.send_json({"t": "lang", "lang": "de"})
            assert ws.receive_json()["lang"] == "de"
    finally:
        admin.post("/api/settings", json={"language_mode": "all"}, headers=H)


def test_pages_stay_the_same_while_running_even_if_files_change(admin, public, monkeypatch, tmp_path):
    from tarjuman import paths

    monkeypatch.setattr(paths, "STATIC_DIR", tmp_path)  # as if an update replaced the files
    for c, path, kind in [(admin, "/", "text/html"), (admin, "/screen", "text/html"), (admin, "/preview", "text/html"),
                          (admin, "/static/admin.js", "text/javascript"), (admin, "/static/style.css", "text/css"),
                          (public, "/", "text/html"), (public, "/static/voice.js", "text/javascript"), (public, "/static/icon.svg", "image/svg+xml")]:
        r = c.get(path)
        assert r.status_code == 200 and r.headers["content-type"].startswith(kind) and len(r.content) > 50, path
    assert admin.get("/static/nope.js").status_code == 404
