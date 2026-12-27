"""Behaviour that matters when the app is copied to another laptop."""

import json

from tarjuman import paths, settings
from tarjuman.audio.devices import Device
from tarjuman.server import App, app_state


def test_first_start_uses_settings_shipped_with_the_package(tmp_path, monkeypatch):
    (tmp_path / "defaults").mkdir()
    (tmp_path / "defaults" / "settings.json").write_text(
        json.dumps({"languages": ["de", "tr"], "translation_model": "x/y", "input_device": None}), encoding="utf-8"
    )
    monkeypatch.setattr(paths, "PROJECT_DIR", tmp_path)
    monkeypatch.setattr(paths, "SETTINGS_FILE", tmp_path / "user" / "settings.json")
    monkeypatch.setattr(settings, "_cached", None)
    s = settings.load()
    assert s.languages == ["de", "tr"] and s.translation_model == "x/y"
    monkeypatch.setattr(settings, "_cached", None)


def test_missing_saved_microphone_falls_back_to_default(monkeypatch):
    from tarjuman.audio import devices

    here = [Device("mic|Windows WASAPI|USB Mic", "USB Mic", "mic", True)]
    monkeypatch.setattr(devices, "list_devices", lambda: here)
    monkeypatch.setattr(devices, "resolve_mic", lambda d: 0 if d == here[0].id else None)
    monkeypatch.setattr(devices, "default_device_id", lambda: here[0].id)
    monkeypatch.setattr(app_state.s, "input_device", "mic|Windows WASAPI|Microphone Array (AMD Audio Device)")
    assert app_state.pick_device() == "mic|Windows WASAPI|USB Mic"
    monkeypatch.setattr(app_state.s, "input_device", here[0].id)
    assert app_state.pick_device() == here[0].id


def test_keep_awake_never_raises():
    App.keep_awake(True)
    App.keep_awake(False)
