"""Two web servers in one process.

admin  (127.0.0.1:8765) – control panel and projector page. Bound to
         localhost only, never tunnelled; requests from other websites are
         refused (Host/Origin checks + a custom header on writes).
public (8766)           – the attendees' phone page, read-only. Bound to
         localhost when shared over the internet (the tunnel connects
         locally), or to all interfaces for mosque-Wi-Fi sharing.
"""

from __future__ import annotations

import asyncio
import io
import json
import shutil
import socket
import sys
import time
from pathlib import Path

import numpy as np
import segno
import uvicorn
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile, WebSocket
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, Response
from starlette.middleware.base import BaseHTTPMiddleware

from . import __version__, batch, catalog, corpus, demo, history, keystore, languages, paths, settings
from .audio import SAMPLE_RATE, devices
from .audio.wav import to_wav
from .hub import Client, Hub
from .openrouter import OpenRouter, OpenRouterError
from .pipeline import LivePipeline, MicTest, active_languages, main_languages, offered_languages, screen_languages
from .references import ReferenceMatcher
from .tunnel import Tunnel
from .voice import VOICE_MODELS, Speaker


# =================================================================== state
class App:
    def __init__(self) -> None:
        paths.ensure_dirs()
        self.s = settings.load()
        self.hub = Hub()
        self.hub.on_watch = self._on_watch
        self.matcher: ReferenceMatcher | None = None
        self.matcher_status = "loading"
        self.client: OpenRouter | None = None
        self.key_info: dict | None = None
        self.key_error: str | None = None
        self.pipeline: LivePipeline | None = None
        self.mic_test: MicTest | None = None
        self.state = "idle"  # idle | starting | running | stopping
        self.error: str | None = None
        self.tunnel = Tunnel(self.s.public_port, self.push_config)
        self.jobs: dict[str, batch.BatchJob] = {}
        self.public_server: uvicorn.Server | None = None
        self.public_task: asyncio.Task | None = None
        self.public_host: str | None = None
        self._last_costs: dict | None = None
        self.demo_task: asyncio.Task | None = None
        self.speaker = Speaker(
            self.hub, client=lambda: self.client, settings=lambda: self.s,
            on_cost=self._on_voice_cost, on_error=self._on_voice_error,
        )

    # ------------------------------------------------------------- setup
    async def startup(self) -> None:
        asyncio.create_task(self._load_matcher())
        key = keystore.get_key()
        if key:
            await self.set_client(key, validate=False)
            asyncio.create_task(self.refresh_key_info())
        await self.apply_share_mode()
        self.push_config()

    async def _load_matcher(self) -> None:
        try:
            if not corpus.is_built():
                self.matcher_status = "downloading"
                self.push_state()
                await asyncio.to_thread(corpus.main)
            self.matcher = await asyncio.to_thread(ReferenceMatcher)
            self.matcher_status = "ready"
        except Exception as e:
            self.matcher_status = f"unavailable: {e}"
        self.push_state()

    async def set_client(self, key: str, validate: bool = True) -> None:
        client = OpenRouter(key)
        if validate:
            try:
                self.key_info = await client.key_info()
            except OpenRouterError as e:
                await client.close()
                raise HTTPException(400, "OpenRouter did not accept this key." if e.is_auth else f"Could not check the key: {e.message}")
        if self.client:
            await self.client.close()
        self.client = client
        self.key_error = None

    async def refresh_key_info(self) -> None:
        if not self.client:
            return
        try:
            self.key_info = await self.client.key_info()
            self.key_error = None
        except OpenRouterError as e:
            self.key_error = "Key rejected by OpenRouter" if e.is_auth else f"Could not reach OpenRouter ({e.message})"
        self.push_state()

    # ----------------------------------------------------------- sharing
    def lan_url(self) -> str | None:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sk:
                sk.connect(("10.255.255.255", 1))  # no packet is sent; picks the LAN interface
                ip = sk.getsockname()[0]
            return f"http://{ip}:{self.s.public_port}"
        except OSError:
            return None

    def public_url(self) -> str | None:
        if self.s.share_mode == "internet":
            return self.tunnel.url
        if self.s.share_mode == "lan":
            return self.lan_url()
        return None

    async def apply_share_mode(self) -> None:
        host = "0.0.0.0" if self.s.share_mode == "lan" else "127.0.0.1"
        if self.s.share_mode == "off":
            await self.tunnel.stop()
            await self._stop_public()
        else:
            if self.public_host != host:
                await self._stop_public()
                await self._start_public(host)
            if self.s.share_mode == "internet":
                await self.tunnel.start()
            else:
                await self.tunnel.stop()
        self.push_config()

    async def _start_public(self, host: str) -> None:
        config = uvicorn.Config(public_app, host=host, port=self.s.public_port, log_level="warning", ws_ping_interval=20)
        server = uvicorn.Server(config)
        server.install_signal_handlers = lambda: None  # type: ignore[method-assign]
        self.public_server = server
        self.public_host = host
        self.public_task = asyncio.create_task(server.serve())

    async def _stop_public(self) -> None:
        if self.public_server:
            self.public_server.should_exit = True
            if self.public_task:
                try:
                    await asyncio.wait_for(self.public_task, 5)
                except (asyncio.TimeoutError, Exception):
                    pass
        self.public_server = self.public_task = self.public_host = None

    # ----------------------------------------------------------- pushing
    def _on_watch(self, lang: str) -> None:
        if self.pipeline and self.state == "running":
            self.pipeline.request_language(lang)

    def _on_voice_cost(self, usd: float) -> None:
        if self.pipeline and self.state in ("running", "stopping"):
            self.pipeline.costs.voice += usd
            self.hub.admin({"t": "costs", "costs": self.pipeline.costs.as_dict()})

    def _on_voice_error(self, e: Exception) -> None:
        if self.pipeline and self.state in ("running", "stopping"):
            self.pipeline.report_error(e, "Voice")
        else:
            self.hub.admin({"t": "error", "msg": f"Voice failed: {getattr(e, 'message', e)}", "ts": time.time()})

    def public_config(self) -> dict:
        s = self.s
        codes, main = offered_languages(s), main_languages(s)
        spoken = languages.get(s.spoken_language) or languages.ARABIC
        return {
            "spoken": {"code": spoken.code, "native": spoken.native, "rtl": spoken.rtl},
            "languages": [{**d, "main": d["code"] in main} for d in languages.public_list(codes)],
            "language_codes": codes,
            "screen": {
                "languages": screen_languages(s),
                "show_arabic": s.screen_show_arabic,
                "font_px": s.screen_font_px,
                "lines": s.screen_lines,
                "theme": s.screen_theme,
                "show_qr": s.screen_show_qr and bool(self.public_url()),
            },
            "public_url": self.public_url(),
            "running": self.state == "running",
            "voice": s.voice_enabled and self.client is not None,
        }

    def push_config(self) -> None:
        self.hub.set_config(self.public_config(), screen_languages(self.s))
        self.push_state()

    def snapshot(self) -> dict:
        key = keystore.get_key()
        p = self.pipeline
        return {
            "t": "state",
            "version": __version__,
            "state": self.state,
            "error": self.error,
            "started_at": p.started_at if p and self.state == "running" else None,
            "costs": p.costs.as_dict() if p else self._last_costs,
            "settings": self.s.model_dump(),
            "key": {"set": bool(key), "masked": keystore.masked(key), "info": self.key_info, "error": self.key_error},
            "share": {
                "mode": self.s.share_mode,
                "url": self.public_url(),
                "tunnel": self.tunnel.status,
                "tunnel_error": self.tunnel.error,
                "lan_url": self.lan_url(),
            },
            "viewers": self.hub.viewers(),
            "listeners": self.hub.listeners(),
            "main_languages": main_languages(self.s),
            "screen_languages": screen_languages(self.s),
            "active_languages": active_languages(self.s, self.hub),
            "references": self.matcher_status,
            "mic_test": self.mic_test is not None,
            "jobs": [j.as_dict() for j in sorted(self.jobs.values(), key=lambda j: -j.created)],
        }

    def push_state(self) -> None:
        self.hub.admin(self.snapshot())

    def on_pipeline_state(self, kind: str, msg: str | None) -> None:
        if kind == "error":
            self.error = msg
            self.hub.admin({"t": "error", "msg": msg, "ts": time.time()})
            asyncio.create_task(self.stop())

    # ----------------------------------------------------------- control
    def pick_device(self) -> str | None:
        """The saved input, if this computer has it; otherwise the default
        microphone (settings copied from another laptop name its mic)."""
        saved = self.s.input_device
        if saved:
            if saved.startswith("mic|") and devices.resolve_mic(saved) is not None:
                return saved
            if any(d.id == saved for d in devices.list_devices()):
                return saved
        return devices.default_device_id()

    @staticmethod
    def keep_awake(on: bool) -> None:
        """Stop Windows from sleeping or turning the screen off mid-khutbah."""
        if sys.platform != "win32":
            return
        try:
            import ctypes

            ES_CONTINUOUS, ES_SYSTEM_REQUIRED, ES_DISPLAY_REQUIRED = 0x80000000, 0x1, 0x2
            flags = ES_CONTINUOUS | (ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED if on else 0)
            ctypes.windll.kernel32.SetThreadExecutionState(flags)
        except Exception:
            pass

    async def start(self) -> None:
        if self.state in ("running", "starting"):
            return
        if not self.client:
            raise HTTPException(400, "Add your OpenRouter key first (Settings tab).")
        device = await asyncio.to_thread(self.pick_device)
        if not device:
            raise HTTPException(400, "No microphone found.")
        await self.stop_mic_test()
        if self.demo_task and not self.demo_task.done():
            self.demo_task.cancel()
        self.speaker.reset()
        self.hub.clear()
        self.state, self.error = "starting", None
        self.push_state()
        pipe = LivePipeline(
            hub=self.hub, settings=self.s, client=self.client, matcher=self.matcher,
            device_id=device, on_state=self.on_pipeline_state, speaker=self.speaker,
        )
        try:
            await pipe.start()
        except Exception as e:
            self.state, self.error = "idle", str(e)
            self.push_state()
            raise HTTPException(400, str(e))
        self.pipeline = pipe
        self.state = "running"
        self.keep_awake(True)
        self.push_config()

    async def stop(self) -> None:
        if self.state not in ("running", "starting") or not self.pipeline:
            return
        self.state = "stopping"
        self.push_state()
        try:
            await self.pipeline.stop()
        finally:
            self._last_costs = self.pipeline.costs.as_dict()
            self.state = "idle"
            self.keep_awake(False)
            self.push_config()

    async def start_mic_test(self) -> None:
        if self.state != "idle":
            return
        await self.stop_mic_test()
        device = await asyncio.to_thread(self.pick_device)
        if not device:
            raise HTTPException(400, "No microphone found.")
        t = MicTest(self.hub, device)
        try:
            await t.start()
        except Exception as e:
            raise HTTPException(400, str(e))
        self.mic_test = t
        self.push_state()

    async def stop_mic_test(self) -> None:
        if self.mic_test:
            t, self.mic_test = self.mic_test, None
            await t.stop()
            self.push_state()

    def update_settings(self, patch: dict) -> None:
        old = self.s
        try:
            new = settings.update(patch)
        except Exception as e:
            raise HTTPException(400, f"Invalid setting: {e}")
        self.s = new
        if self.pipeline and self.state == "running":
            # Live-changeable: languages, references, models apply to the next line.
            p = self.pipeline
            p.s = new
            p.setup_models()
        if new.share_mode != old.share_mode or new.public_port != old.public_port:
            asyncio.create_task(self.apply_share_mode())
        self.push_config()

    async def shutdown(self) -> None:
        await self.stop()
        await self.stop_mic_test()
        await self.tunnel.stop()
        await self._stop_public()
        if self.client:
            await self.client.close()


app_state = App()


# ======================================================= security helpers
def _allowed_hosts() -> set[str]:
    p = app_state.s.admin_port
    return {f"127.0.0.1:{p}", f"localhost:{p}"}


class AdminGuard(BaseHTTPMiddleware):
    """Refuse DNS-rebinding and cross-site requests to the local admin API."""

    async def dispatch(self, request: Request, call_next):
        if request.headers.get("host", "") not in _allowed_hosts():
            return PlainTextResponse("Forbidden", status_code=403)
        if request.method not in ("GET", "HEAD", "OPTIONS") and request.headers.get("x-tarjuman") != "1":
            return PlainTextResponse("Forbidden", status_code=403)
        resp = await call_next(request)
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Cache-Control"] = "no-store"
        return resp


def _origin_ok(ws: WebSocket) -> bool:
    origin = ws.headers.get("origin", "")
    return origin.split("://", 1)[-1] in _allowed_hosts()


# The pages are read once at start, so that they always match the running
# program, also when the files on disk are updated meanwhile.
_PAGES = {p.name: p.read_bytes() for p in paths.STATIC_DIR.iterdir() if p.is_file()}


def _page_file(name: str, headers: dict[str, str] | None = None) -> Response:
    if name not in _PAGES:
        raise HTTPException(404)
    types = {".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml"}
    return Response(_PAGES[name], media_type=types.get(Path(name).suffix, "application/octet-stream"), headers=headers)


# ============================================================ admin app
admin_app = FastAPI(title="Tarjuman admin", docs_url=None, redoc_url=None, openapi_url=None)
admin_app.add_middleware(AdminGuard)


@admin_app.get("/static/{name}")
def admin_static(name: str):
    return _page_file(name)


@admin_app.get("/")
def admin_page():
    return _page_file("admin.html")


@admin_app.get("/screen")
def screen_page():
    return _page_file("screen.html")


@admin_app.get("/preview")
def phone_preview():
    return _page_file("live.html")


@admin_app.get("/api/state")
def get_state():
    return app_state.snapshot()


@admin_app.get("/api/options")
def get_options():
    def added(kind: str) -> list[dict]:
        return [{"id": m.id, "label": m.label, "custom": True, "voices": m.voices} for m in app_state.s.custom_models if m.kind == kind]

    return {
        "stt_models": [{"id": i, "label": l} for i, l in settings.STT_MODELS] + added("stt"),
        "translation_models": [{"id": i, "label": l} for i, l in settings.TRANSLATION_MODELS] + added("translation"),
        "voice_models": [{"id": m.id, "label": m.label} for m in VOICE_MODELS] + added("voice"),
        "languages": [
            {"code": l.code, "name": l.name, "native": l.native, "quran": bool(l.quran)}
            for l in languages.LANGUAGES.values()
        ],
    }


async def _try_model(m: settings.CustomModel) -> None:
    """One tiny real call, so a model that cannot do the job is refused now
    and not during the khutbah."""
    client = app_state.client
    if client is None:
        return
    try:
        if m.kind == "stt":
            silence = to_wav(np.zeros(SAMPLE_RATE, np.int16))
            await client.transcribe(silence, model=m.id, language=app_state.s.spoken_language, retries=0)
        elif m.kind == "translation":
            r = await client.chat([{"role": "user", "content": "Translate into English, output only the translation: السلام عليكم"}], model=m.id, max_tokens=200, retries=0)
            if not r.text:
                raise OpenRouterError(None, "it returned no text")
        else:
            await client.speech("Peace be upon you.", model=m.id, voice=m.voices[0] if m.voices else None, retries=0)
    except OpenRouterError as e:
        raise HTTPException(400, f"{m.label} was not added: a test call failed ({e.message[:200]})")


@admin_app.get("/api/models/catalog")
async def models_catalog():
    try:
        return {"models": [{"id": m.id, "label": m.label, "kind": catalog.KIND_NAMES[m.kind]} for m in await catalog.fetch()]}
    except Exception:
        return {"models": []}  # only used for suggestions while typing


@admin_app.post("/api/models")
async def add_model(request: Request):
    typed = str((await request.json()).get("name", ""))[:300]
    try:
        m = catalog.find(typed, await catalog.fetch())
    except catalog.ModelNotFound as e:
        raise HTTPException(400, str(e))
    except Exception:
        raise HTTPException(400, "Could not load OpenRouter's model list. Is the internet working?")
    where = catalog.KIND_NAMES[m.kind]
    opts = get_options()
    if any(o["id"] == m.id for o in opts["stt_models"] + opts["translation_models"] + opts["voice_models"]):
        return {"message": f"{m.label} is already in the {where} list.", "options": opts}
    await _try_model(m)
    app_state.update_settings({"custom_models": [*[c.model_dump() for c in app_state.s.custom_models], m.model_dump()]})
    return {"message": f"Added {m.label}. Choose it in the {where} list to use it.", "options": get_options()}


@admin_app.post("/api/models/remove")
async def remove_model(request: Request):
    mid = str((await request.json()).get("id", ""))
    s = app_state.s
    patch: dict = {"custom_models": [c.model_dump() for c in s.custom_models if c.id != mid]}
    if len(patch["custom_models"]) == len(s.custom_models):
        raise HTTPException(404, "That model is not in your list.")
    for field in ("stt_model", "translation_model", "voice_model"):  # in use: back to the default
        if getattr(s, field) == mid:
            patch[field] = settings.Settings.model_fields[field].default
    app_state.update_settings(patch)
    return {"message": "Removed.", "options": get_options()}


@admin_app.get("/api/devices")
async def get_devices():
    devs = await asyncio.to_thread(devices.list_devices)
    return {"devices": [d.as_dict() for d in devs], "selected": app_state.s.input_device}


@admin_app.post("/api/settings")
async def post_settings(request: Request):
    patch = await request.json()
    if not isinstance(patch, dict):
        raise HTTPException(400, "Expected an object")
    app_state.update_settings(patch)
    return app_state.snapshot()


@admin_app.post("/api/key")
async def post_key(request: Request):
    body = await request.json()
    key = str(body.get("key", "")).strip()
    if not key.startswith("sk-or-") or len(key) < 20:
        raise HTTPException(400, "That does not look like an OpenRouter key (it starts with sk-or-).")
    await app_state.set_client(key, validate=True)
    keystore.set_key(key)
    app_state.push_config()  # phones may now offer "Listen"
    return app_state.snapshot()


@admin_app.delete("/api/key")
async def delete_key():
    if app_state.state != "idle":
        raise HTTPException(400, "Stop the session first.")
    keystore.delete_key()
    if app_state.client:
        await app_state.client.close()
    app_state.client, app_state.key_info = None, None
    app_state.push_config()
    return app_state.snapshot()


@admin_app.post("/api/key/refresh")
async def refresh_key():
    await app_state.refresh_key_info()
    return app_state.snapshot()


@admin_app.post("/api/start")
async def post_start():
    await app_state.start()
    return app_state.snapshot()


@admin_app.post("/api/stop")
async def post_stop():
    await app_state.stop()
    return app_state.snapshot()


@admin_app.post("/api/mictest/start")
async def mictest_start():
    await app_state.start_mic_test()
    return app_state.snapshot()


@admin_app.post("/api/mictest/stop")
async def mictest_stop():
    await app_state.stop_mic_test()
    return app_state.snapshot()


@admin_app.post("/api/clear")
async def post_clear():
    app_state.speaker.reset()
    app_state.hub.clear()
    return {"ok": True}


@admin_app.post("/api/demo")
async def post_demo():
    if app_state.state != "idle":
        raise HTTPException(400, "Stop the live session first.")
    if app_state.demo_task and not app_state.demo_task.done():
        return {"ok": True}
    app_state.speaker.reset()
    app_state.demo_task = asyncio.create_task(demo.play(app_state.hub, app_state.matcher, lambda: active_languages(app_state.s, app_state.hub), app_state.speaker))
    return {"ok": True}


@admin_app.post("/api/announce")
async def post_announce(request: Request):
    body = await request.json()
    text = str(body.get("text", ""))[:300]
    seconds = int(body.get("seconds", 30))
    app_state.hub.announce(text, max(0, min(seconds, 3600)))
    return {"ok": True}


@admin_app.get("/api/qr.svg")
def qr_svg():
    url = app_state.public_url()
    if not url:
        raise HTTPException(404, "Sharing is off")
    buf = io.BytesIO()
    segno.make(url, error="m").save(buf, kind="svg", scale=8, border=2, dark="#000", light="#fff", xmldecl=False)
    return Response(buf.getvalue(), media_type="image/svg+xml")


@admin_app.get("/api/sessions")
def get_sessions():
    return {"sessions": history.list_sessions()}


@admin_app.get("/api/sessions/{sid}/export")
def export_session(sid: str, lang: str = "en", fmt: str = "txt"):
    try:
        meta, lines = history.load(sid)
    except (FileNotFoundError, OSError):
        raise HTTPException(404, "No such session")
    if lang != "ar" and lang not in languages.LANGUAGES:
        raise HTTPException(400, "Unknown language")
    if fmt == "srt":
        body, ext = history.export_srt(lines, lang), "srt"
    else:
        body, ext = history.export_text(lines, lang), "txt"
    return Response(
        body.encode("utf-8"),
        media_type="text/plain; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="tarjuman-{sid}.{lang}.{ext}"'},
    )


@admin_app.post("/api/batch")
async def post_batch(file: UploadFile = File(...), langs: str = Form("")):
    if not app_state.client:
        raise HTTPException(400, "Add your OpenRouter key first.")
    codes = [c for c in langs.split(",") if c in languages.LANGUAGES] or app_state.s.languages
    job = batch.new_job(file.filename or "recording", codes)
    suffix = Path(file.filename or "").suffix[:10] or ".bin"
    src = job.dir / f"upload{suffix}"
    with src.open("wb") as f:
        await asyncio.to_thread(shutil.copyfileobj, file.file, f, 1024 * 1024)
    app_state.jobs[job.id] = job

    def notify(j: batch.BatchJob) -> None:
        app_state.hub.admin({"t": "job", "job": j.as_dict()})

    asyncio.create_task(
        batch.run(job, src, client=app_state.client, settings=app_state.s, matcher=app_state.matcher, notify=notify)
    )
    notify(job)
    return job.as_dict()


@admin_app.get("/api/batch/{job_id}/{name}")
def get_batch_file(job_id: str, name: str):
    job = app_state.jobs.get(job_id)
    if not job or name not in job.outputs:
        raise HTTPException(404, "Not found")
    return FileResponse(job.dir / name, filename=name, media_type="text/plain; charset=utf-8")


def _voice_clip(token: str) -> Response:
    mp3 = app_state.speaker.clip(token)
    if mp3 is None:
        raise HTTPException(404)
    return Response(mp3, media_type="audio/mpeg", headers={"Cache-Control": "public, max-age=3600"})


@admin_app.get("/voice/{token}.mp3")
def admin_voice(token: str):  # for the phone preview
    return _voice_clip(token)


async def _ws(ws: WebSocket, role: str) -> None:
    if not _origin_ok(ws):
        await ws.close(code=4403)
        return
    await ws.accept()
    client = Client(ws=ws, role=role)
    if role == "admin":
        client.queue.put_nowait(json.dumps(app_state.snapshot(), ensure_ascii=False))
    await app_state.hub.serve(client)


@admin_app.websocket("/ws/admin")
async def ws_admin(ws: WebSocket):
    await _ws(ws, "admin")


@admin_app.websocket("/ws/screen")
async def ws_screen(ws: WebSocket):
    await _ws(ws, "screen")


@admin_app.websocket("/ws/preview")
async def ws_preview(ws: WebSocket):
    if not _origin_ok(ws):
        await ws.close(code=4403)
        return
    await ws.accept()
    lang = ws.query_params.get("lang") or ""
    if lang not in offered_languages(app_state.s):
        lang = main_languages(app_state.s)[0]
    await app_state.hub.serve(Client(ws=ws, role="live", lang=lang))


@admin_app.exception_handler(HTTPException)
async def http_error(request: Request, exc: HTTPException):
    return JSONResponse({"error": exc.detail}, status_code=exc.status_code)


# =========================================================== public app
public_app = FastAPI(title="Tarjuman", docs_url=None, redoc_url=None, openapi_url=None)


@public_app.middleware("http")
async def public_headers(request: Request, call_next):
    resp = await call_next(request)
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.headers["Content-Security-Policy"] = (
        "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self'; connect-src 'self' wss: ws:; img-src 'self' data:; media-src 'self' blob:"
    )
    return resp


_PUBLIC_FILES = {"live.js", "voice.js", "style.css", "common.js", "icon.svg"}


@public_app.get("/")
def public_index():
    return _page_file("live.html", headers={"Cache-Control": "no-cache"})


@public_app.get("/static/{name}")
def public_static(name: str):
    if name not in _PUBLIC_FILES:
        raise HTTPException(404)
    return _page_file(name, headers={"Cache-Control": "public, max-age=300"})


@public_app.get("/voice/{token}.mp3")
def public_voice(token: str):
    return _voice_clip(token)


@public_app.get("/health")
def health():
    return {"ok": True}


@public_app.websocket("/ws/live")
async def ws_live(ws: WebSocket):
    if app_state.hub.live_count() >= app_state.hub.max_live_clients:
        await ws.close(code=4429)
        return
    await ws.accept()
    lang = ws.query_params.get("lang") or ""
    if lang not in offered_languages(app_state.s):
        lang = main_languages(app_state.s)[0]
    await app_state.hub.serve(Client(ws=ws, role="live", lang=lang))
