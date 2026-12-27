@echo off
rem Tarjuman: double-click to start. Close this window to quit.
cd /d "%~dp0"
title Tarjuman
if not exist ".venv\Scripts\python.exe" (
  echo First start: installing Tarjuman, this takes a minute...
  where uv >nul 2>nul || (
    echo uv is not installed. Install it from https://docs.astral.sh/uv/ and run this again.
    pause
    exit /b 1
  )
  uv venv .venv --python 3.12 --python-preference only-managed || (pause & exit /b 1)
  uv pip install --python .venv\Scripts\python.exe -r requirements.txt || (pause & exit /b 1)
)
".venv\Scripts\python.exe" -m tarjuman
if errorlevel 1 pause
