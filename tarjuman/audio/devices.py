"""Input devices: microphones (sounddevice) and, on Windows, loopback of
output devices (soundcard), i.e. "whatever this PC is playing".

Device ids are stable strings (kind + host API + name) rather than indices,
because PortAudio indices change when USB devices come and go.
"""

from __future__ import annotations

import sys
from dataclasses import asdict, dataclass

import sounddevice as sd


@dataclass
class Device:
    id: str
    name: str
    kind: str  # "mic" | "loopback"
    default: bool = False

    def as_dict(self) -> dict:
        return asdict(self)


def _preferred_hostapi() -> str | None:
    if sys.platform == "win32":
        return "Windows WASAPI"
    return None


def _mic_devices() -> list[Device]:
    out: list[Device] = []
    try:
        devices = sd.query_devices()
        hostapis = sd.query_hostapis()
    except Exception:
        return out
    try:
        default_in = sd.default.device[0]
    except Exception:
        default_in = -1
    pref = _preferred_hostapi()
    pref_idx = next((i for i, h in enumerate(hostapis) if h["name"] == pref), None)
    default_name = None
    if isinstance(default_in, int) and default_in >= 0:
        try:
            default_name = devices[default_in]["name"]
        except Exception:
            pass
    seen: set[str] = set()
    for idx, d in enumerate(devices):
        if d.get("max_input_channels", 0) < 1:
            continue
        api = hostapis[d["hostapi"]]["name"]
        if pref_idx is not None and d["hostapi"] != pref_idx:
            continue  # on Windows list each device once, via WASAPI
        if "WDM-KS" in api:
            continue
        name = d["name"].strip()
        if name in seen:
            continue
        seen.add(name)
        is_default = idx == default_in or (default_name is not None and default_name.startswith(name[:20]))
        out.append(Device(id=f"mic|{api}|{name}", name=name, kind="mic", default=is_default))
    if out and not any(d.default for d in out):
        out[0].default = True
    return out


def _loopback_devices() -> list[Device]:
    if sys.platform != "win32":
        return []
    try:
        import soundcard as sc
    except Exception:
        return []
    out: list[Device] = []
    try:
        for m in sc.all_microphones(include_loopback=True):
            if getattr(m, "isloopback", False):
                out.append(Device(id=f"loop|{m.id}", name=f"{m.name} (PC sound)", kind="loopback"))
    except Exception:
        pass
    return out


def list_devices() -> list[Device]:
    return _mic_devices() + _loopback_devices()


def resolve_mic(device_id: str) -> int | None:
    """Device id → current PortAudio index."""
    try:
        _, api, name = device_id.split("|", 2)
    except ValueError:
        return None
    devices = sd.query_devices()
    hostapis = sd.query_hostapis()
    for idx, d in enumerate(devices):
        if d.get("max_input_channels", 0) < 1:
            continue
        if d["name"].strip() == name and hostapis[d["hostapi"]]["name"] == api:
            return idx
    for idx, d in enumerate(devices):  # host API changed: match by name only
        if d.get("max_input_channels", 0) >= 1 and d["name"].strip() == name:
            return idx
    return None


def default_device_id() -> str | None:
    for d in list_devices():
        if d.default:
            return d.id
    devs = list_devices()
    return devs[0].id if devs else None
