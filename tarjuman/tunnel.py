"""Public internet link for the phone page, via a Cloudflare quick tunnel.

`cloudflared tunnel --url http://127.0.0.1:<public port>` gives a random
https://<words>.trycloudflare.com address without any account. Only the
public (phone) server is exposed; the admin server is never tunnelled.

cloudflared.exe is downloaded once from Cloudflare's official GitHub release
and its SHA-256 is checked against the digest GitHub publishes for it.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import re
import sys
import time

import httpx

from . import paths

_URL = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")
RELEASE_API = "https://api.github.com/repos/cloudflare/cloudflared/releases/latest"


def _asset_name() -> str:
    if sys.platform == "win32":
        return "cloudflared-windows-amd64.exe"
    if sys.platform == "darwin":
        return "cloudflared-darwin-arm64.tgz"
    return "cloudflared-linux-amd64"


def binary_path() -> os.PathLike:
    return paths.BIN_DIR / ("cloudflared.exe" if sys.platform == "win32" else "cloudflared")


async def ensure_cloudflared(log=lambda m: None) -> str:
    bundled = paths.PROJECT_DIR / "bin" / ("cloudflared.exe" if sys.platform == "win32" else "cloudflared")
    if bundled.exists() and bundled.stat().st_size > 1_000_000:
        return str(bundled)
    exe = binary_path()
    if os.path.exists(exe) and os.path.getsize(exe) > 1_000_000:
        return str(exe)
    paths.ensure_dirs()
    name = _asset_name()
    async with httpx.AsyncClient(follow_redirects=True, timeout=120, headers={"User-Agent": "tarjuman"}) as c:
        rel = (await c.get(RELEASE_API)).json()
        asset = next((a for a in rel.get("assets", []) if a.get("name") == name), None)
        if asset is None:
            raise RuntimeError(f"cloudflared release has no {name}")
        expected = (asset.get("digest") or "").removeprefix("sha256:")
        log(f"Downloading cloudflared {rel.get('tag_name')} …")
        data = (await c.get(asset["browser_download_url"])).content
    got = hashlib.sha256(data).hexdigest()
    if expected and got != expected:
        raise RuntimeError("cloudflared download failed its checksum; not using it")
    tmp = str(exe) + ".part"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, exe)
    if sys.platform != "win32":
        os.chmod(exe, 0o755)
    return str(exe)


# ------------------------------------------------------------------ Windows
_JOB = None


def _kill_with_us(pid: int) -> None:
    """Put the child in a Windows job object that is closed (and its
    processes killed) when Tarjuman exits, however it exits, so no
    cloudflared is left running after the window is closed."""
    global _JOB
    if sys.platform != "win32":
        return
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateJobObjectW.restype = wintypes.HANDLE
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]

    class Basic(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD),
        ]

    class Extended(ctypes.Structure):
        _fields_ = [
            ("Basic", Basic), ("Io", ctypes.c_uint64 * 6), ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    if _JOB is None:
        job = k32.CreateJobObjectW(None, None)
        if not job:
            return
        info = Extended()
        info.Basic.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not k32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)):
            k32.CloseHandle(job)
            return
        _JOB = job
    h = k32.OpenProcess(0x0101, False, pid)  # PROCESS_SET_QUOTA | PROCESS_TERMINATE
    if h:
        k32.AssignProcessToJobObject(_JOB, h)
        k32.CloseHandle(h)


class Tunnel:
    def __init__(self, port: int, on_change):
        self.port = port
        self.url: str | None = None
        self.status = "off"  # off | starting | on | error
        self.error: str | None = None
        self._proc: asyncio.subprocess.Process | None = None
        self._task: asyncio.Task | None = None
        self._on_change = on_change
        self._want = False

    def _set(self, status: str, url: str | None = None, error: str | None = None) -> None:
        self.status, self.url, self.error = status, url, error
        self._on_change()

    async def start(self) -> None:
        if self._want:
            return
        self._want = True
        self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        self._want = False
        if self._proc and self._proc.returncode is None:
            self._proc.terminate()
            try:
                await asyncio.wait_for(self._proc.wait(), 5)
            except asyncio.TimeoutError:
                self._proc.kill()
        if self._task:
            self._task.cancel()
        self._set("off")

    async def _run(self) -> None:
        backoff = 3
        while self._want:
            self._set("starting")
            try:
                exe = await ensure_cloudflared()
                kwargs = {}
                if sys.platform == "win32":
                    kwargs["creationflags"] = 0x08000000  # CREATE_NO_WINDOW
                self._proc = await asyncio.create_subprocess_exec(
                    exe, "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{self.port}",
                    stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.PIPE,
                    **kwargs,
                )
                try:
                    _kill_with_us(self._proc.pid)
                except Exception:
                    pass
                started = time.time()
                assert self._proc.stderr is not None
                async for raw in self._proc.stderr:
                    line = raw.decode("utf-8", "replace")
                    m = _URL.search(line)
                    if m and self.url != m.group(0):
                        self._set("on", m.group(0))
                        backoff = 3
                    if self.status == "starting" and time.time() - started > 45:
                        self._proc.kill()  # no link after 45 s: start over
                        break
                await self._proc.wait()
            except asyncio.CancelledError:
                raise
            except Exception as e:
                self._set("error", None, str(e))
            if not self._want:
                break
            # cloudflared exited (network change, sleep, …): get a new link.
            self._set("error", None, "Internet link dropped; reconnecting…")
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 60)
