"""Build a portable Windows package of Tarjuman: a folder (and .zip) that
runs on another Windows laptop with nothing to install.

    .venv\\Scripts\\python.exe tools\\build_portable.py

Result: dist\\Tarjuman\\ and dist\\Tarjuman-portable-<date>.zip, containing

    Tarjuman\\
        Start Tarjuman.bat          double-click to start
        How to use Tarjuman.html    guide for the person running it
        app\\                        code, Quran/hadith data, Python runtime

The Python runtime is the relocatable CPython build that uv manages; the
packages are installed into it from requirements.txt. Your OpenRouter key
is NOT included (it lives in Windows Credential Manager on this laptop).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "dist"
OUT = DIST / "Tarjuman"
APP = OUT / "app"
RUNTIME = APP / "runtime"

SKIP_RUNTIME_DIRS = {"include", "libs", "tcl", "Scripts"}
SKIP_LIB_DIRS = {"test", "idlelib", "tkinter", "turtledemo", "ensurepip", "site-packages", "lib2to3", "__pycache__"}
SKIP_DLL_PREFIXES = ("_tkinter", "tcl", "tk")

START_BAT = r"""@echo off
rem Tarjuman: double-click to start. Keep the black window open; closing it stops Tarjuman.
chcp 65001 >nul
title Tarjuman - keep this window open while you use it
cd /d "%~dp0app"
"%~dp0app\runtime\python.exe" -E -s -m tarjuman %*
if errorlevel 1 pause
"""


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def base_python() -> Path:
    cfg = (ROOT / ".venv" / "pyvenv.cfg").read_text(encoding="utf-8")
    home = next(l.split("=", 1)[1].strip() for l in cfg.splitlines() if l.lower().startswith("home"))
    return Path(home).resolve()


def copy_runtime() -> None:
    src = base_python()
    log(f"Python runtime from {src}")

    def ignore(directory: str, names: list[str]) -> set[str]:
        d = Path(directory).resolve()
        skip = set()
        if d == src:
            skip |= {n for n in names if n in SKIP_RUNTIME_DIRS}
        if d == src / "Lib":
            skip |= {n for n in names if n in SKIP_LIB_DIRS or n == "EXTERNALLY-MANAGED"}
        if d == src / "DLLs":
            skip |= {n for n in names if n.lower().startswith(SKIP_DLL_PREFIXES)}
        skip |= {n for n in names if n == "__pycache__"}
        return skip

    shutil.copytree(src, RUNTIME, ignore=ignore)
    (RUNTIME / "Lib" / "site-packages").mkdir(exist_ok=True)


def install_packages() -> None:
    reqs = [l for l in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines() if l.strip() and not l.startswith("pytest")]
    req_file = DIST / "requirements-runtime.txt"
    req_file.write_text("\n".join(reqs) + "\n", encoding="utf-8")
    log(f"Installing {len(reqs)} packages into the runtime")
    uv = shutil.which("uv") or str(Path.home() / ".local" / "bin" / "uv.exe")
    subprocess.run(
        [uv, "pip", "install", "--python", str(RUNTIME / "python.exe"), "--break-system-packages",
         "--link-mode=copy", "--compile-bytecode", "--quiet", "-r", str(req_file)],
        check=True,
    )
    req_file.unlink()


def copy_app() -> None:
    log("Copying the app and the Quran/hadith data")
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc", "*.part", "*.tmp")
    shutil.copytree(ROOT / "tarjuman", APP / "tarjuman", ignore=ignore)
    shutil.copytree(ROOT / "data", APP / "data", ignore=ignore)
    for name in ("README.md", "requirements.txt"):
        shutil.copy2(ROOT / name, APP / name)

    # The tunnel tool, so the mosque laptop does not have to download it.
    cf = Path(os.environ.get("APPDATA", "")) / "Tarjuman" / "bin" / "cloudflared.exe"
    if cf.exists() and cf.stat().st_size > 1_000_000:
        (APP / "bin").mkdir()
        shutil.copy2(cf, APP / "bin" / "cloudflared.exe")
    else:
        log("  (cloudflared not found locally; it will be downloaded on first use)")

    # Starting settings = this laptop's settings, minus the microphone.
    sys.path.insert(0, str(ROOT))
    from tarjuman import settings as settings_mod

    s = settings_mod.load().model_dump()
    s["input_device"] = None
    (APP / "defaults").mkdir()
    (APP / "defaults" / "settings.json").write_text(json.dumps(s, indent=2, ensure_ascii=False), encoding="utf-8")
    log(f"  starting settings: languages={s['languages']}, models={s['stt_model']} / {s['translation_model']}")

    (OUT / "Start Tarjuman.bat").write_bytes(START_BAT.replace("\n", "\r\n").encode("ascii"))
    shutil.copy2(ROOT / "tools" / "handover_guide.html", OUT / "How to use Tarjuman.html")


def smoke_test() -> None:
    log("Checking the packaged Python")
    code = (
        "import sys, tarjuman.server, tarjuman.batch, sounddevice, soundcard, av, webrtcvad, keyring, scipy, rapidfuzz;"
        "from tarjuman import corpus; assert corpus.is_built();"
        "bad=[p for p in sys.path if p and 'tarjuman' not in p.lower() and 'runtime' not in p.lower()];"
        "assert not bad, bad; print('  ok', sys.version.split()[0], sys.prefix)"
    )
    env = {"SYSTEMROOT": os.environ.get("SYSTEMROOT", r"C:\Windows"), "PATH": r"C:\Windows\System32",
           "APPDATA": os.environ.get("APPDATA", ""), "TEMP": os.environ.get("TEMP", "")}
    subprocess.run([str(RUNTIME / "python.exe"), "-E", "-s", "-c", code], cwd=APP, env=env, check=True)


def make_zip() -> Path:
    zpath = DIST / f"Tarjuman-portable-{time.strftime('%Y%m%d')}.zip"
    log(f"Writing {zpath.name}")
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for f in sorted(OUT.rglob("*")):
            if f.is_file():
                z.write(f, Path("Tarjuman") / f.relative_to(OUT))
    return zpath


def size_mb(path: Path) -> float:
    if path.is_file():
        return path.stat().st_size / 1e6
    return sum(f.stat().st_size for f in path.rglob("*") if f.is_file()) / 1e6


def main() -> int:
    t0 = time.time()
    if OUT.exists():
        shutil.rmtree(OUT)
    DIST.mkdir(exist_ok=True)
    copy_runtime()
    install_packages()
    copy_app()
    smoke_test()
    z = make_zip()
    log(f"Done in {time.time() - t0:.0f}s: folder {size_mb(OUT):.0f} MB, zip {size_mb(z):.0f} MB: {z}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
