"""Start Tarjuman:  python -m tarjuman   (or double-click start.bat)."""

from __future__ import annotations

import asyncio
import logging
import logging.handlers
import socket
import sys
import webbrowser

import uvicorn

from . import paths, settings


def _port_in_use(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        return s.connect_ex(("127.0.0.1", port)) == 0


def _setup_logging() -> None:
    paths.ensure_dirs()
    handler = logging.handlers.RotatingFileHandler(paths.LOG_DIR / "tarjuman.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(handler)


def main() -> int:
    _setup_logging()
    s = settings.load()
    url = f"http://127.0.0.1:{s.admin_port}/"
    if _port_in_use(s.admin_port):
        print(f"Tarjuman is already running: {url}")
        if "--no-browser" not in sys.argv:
            webbrowser.open(url)
        return 0

    from .server import admin_app, app_state

    async def run() -> None:
        config = uvicorn.Config(admin_app, host="127.0.0.1", port=s.admin_port, log_level="warning", ws_ping_interval=20)
        server = uvicorn.Server(config)
        await app_state.startup()

        async def open_browser() -> None:
            for _ in range(50):
                if server.started:
                    break
                await asyncio.sleep(0.1)
            if "--no-browser" not in sys.argv:
                webbrowser.open(url)
            print(f"\n  Tarjuman is running: {url}\n  (close this window to quit)\n")

        asyncio.create_task(open_browser())
        try:
            await server.serve()
        finally:
            await app_state.shutdown()

    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
