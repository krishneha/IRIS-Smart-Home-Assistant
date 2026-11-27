"""
IRIS Web Server — FastAPI backend for the PWA (web/mobile) frontend.

Smoke sensor behavior:
- Smoke sensor is NOT a user-controlled device.
- The server continuously polls the ESP32 /status endpoint.
- A warning is created ONLY when smoke crosses from <= threshold to > threshold.
- The same high value does not generate repeated warnings.
- The alert is available to the phone through /api/smoke-alerts.
"""

import os
import sys
import json
import time
import secrets
import threading
import urllib.request
from collections import deque

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import Response, FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

import iris_core as core

app = FastAPI(title="IRIS API")

# One shared Brain instance — same iris_core used by desktop IRIS.
brain = core.Brain()


# ══════════════════════════════════════════════════════════════
# AUTH — shared PIN. The phone (or anyone) must POST the PIN to
# /api/login to get a token, then send that token as
# "Authorization: Bearer <token>" on every other /api/* call.
# This is the ONLY thing standing between "anyone on your WiFi"
# and full control of IRIS + your smart-home devices, so it's
# enforced globally via middleware rather than per-route (so a
# newly added endpoint can't accidentally ship unauthenticated).
# ══════════════════════════════════════════════════════════════

PIN_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "iris_pin.txt")


def _load_or_create_pin():
    """Priority: IRIS_PIN env var (if you want to set your own) ->
    a PIN already saved to iris_pin.txt from a previous run -> generate
    a fresh random 6-digit PIN and save it, so it stays the same across
    restarts instead of locking you out every time you relaunch."""
    env_pin = os.environ.get("IRIS_PIN", "").strip()
    if env_pin:
        return env_pin

    if os.path.isfile(PIN_FILE):
        try:
            with open(PIN_FILE, "r", encoding="utf-8") as f:
                existing = f.read().strip()
            if existing:
                return existing
        except Exception:
            pass

    new_pin = f"{secrets.randbelow(1000000):06d}"
    try:
        with open(PIN_FILE, "w", encoding="utf-8") as f:
            f.write(new_pin)
    except Exception as e:
        print(f"[AUTH] Couldn't save PIN to {PIN_FILE}: {e}")
    return new_pin


IRIS_PIN = _load_or_create_pin()

print("=" * 56)
print(f"  IRIS PIN (enter this once on your phone): {IRIS_PIN}")
print(f"  Saved to: {PIN_FILE}")
print("  Delete that file (or set IRIS_PIN env var) to change it.")
print("=" * 56)

# In-memory session tokens. Intentionally NOT persisted to disk —
# they reset on server restart, so everyone just re-enters the PIN
# (which they already know) rather than a stolen token surviving forever.
_valid_tokens = set()


class LoginRequest(BaseModel):
    pin: str


@app.post("/api/login")
def login(req: LoginRequest):
    if not secrets.compare_digest(req.pin.strip(), IRIS_PIN):
        raise HTTPException(401, "Incorrect PIN.")
    token = secrets.token_hex(24)
    _valid_tokens.add(token)
    return {"token": token}


@app.post("/api/logout")
def logout(request: Request):
    auth = request.headers.get("authorization", "")
    token = auth[7:] if auth.lower().startswith("bearer ") else ""
    _valid_tokens.discard(token)
    return {"ok": True}


@app.middleware("http")
async def require_auth(request: Request, call_next):
    path = request.url.path
    if path.startswith("/api/") and path not in ("/api/login",):
        auth = request.headers.get("authorization", "")
        token = auth[7:] if auth.lower().startswith("bearer ") else ""
        if token not in _valid_tokens:
            return Response(
                status_code=401,
                content='{"detail":"Not authenticated. Enter the IRIS PIN."}',
                media_type="application/json",
            )
    return await call_next(request)


# ══════════════════════════════════════════════════════════════
# REQUEST / RESPONSE MODELS
# ══════════════════════════════════════════════════════════════

class ChatRequest(BaseModel):
    message: str


class ChatResponse(BaseModel):
    reply: str
    ops: list[str] = []


class TTSRequest(BaseModel):
    text: str
    voice_label: str | None = None
    rate: str | None = None


class DeviceCommandRequest(BaseModel):
    action: str


class ApiKeyRequest(BaseModel):
    api_key: str


# ══════════════════════════════════════════════════════════════
# SMOKE MONITOR
# ══════════════════════════════════════════════════════════════

_smoke_lock = threading.Lock()
_smoke_alerts = deque(maxlen=50)
_smoke_alert_id = 0
_smoke_alarm_active = False
_smoke_last_value = None
_smoke_last_threshold = 1800.0
_smoke_last_error = None
_smoke_monitor_started = False


def _get_smoke_sensor():
    """Return the configured smoke_sensor device, if available."""
    if not brain.iot:
        return None

    try:
        return brain.iot.devices.get("smoke_sensor")
    except Exception:
        return None


def _cut_power_for_smoke():
    """Emergency response when smoke crosses the threshold: turn OFF every
    light/fan device (don't feed a fire with airflow, and lights aren't
    worth the risk) and turn ON any buzzer, using the same IoTController
    normal 'turn on the light' commands go through. Runs once per rising
    edge, from the same place the alert itself is created."""
    if not brain.iot:
        return

    for device in list(brain.iot.devices.values()):
        dtype = (device.type or "").lower()

        if dtype in ("light", "fan"):
            ok, msg = brain.iot.send_command(device.id, "off")
            print(f"[SMOKE] Cutoff -> {device.name}: {'OK' if ok else 'FAILED'} — {msg}")

        elif dtype == "buzzer":
            ok, msg = brain.iot.send_command(device.id, "on")
            print(f"[SMOKE] Buzzer -> {device.name}: {'OK' if ok else 'FAILED'} — {msg}")


def _create_smoke_alert(value: float, threshold: float):
    """Create one alert on the rising edge only."""
    global _smoke_alert_id

    with _smoke_lock:
        _smoke_alert_id += 1

        alert = {
            "id": _smoke_alert_id,
            "type": "smoke_warning",
            "value": round(value),
            "threshold": round(threshold),
            "message": (
                f"🚨 WARNING: Smoke detected! "
                f"Smoke value is {value:.0f}, "
                f"above the threshold of {threshold:.0f}."
            ),
            "timestamp": time.time(),
        }

        _smoke_alerts.append(alert)

    print("[SMOKE]", alert["message"])


def _smoke_monitor_loop():
    """
    Poll ESP32 continuously.

    IMPORTANT:
    The ESP32 must expose /status containing:
        {"smoke": 1234, "smoke_threshold": 1800}

    Alert rule:
        normal <= threshold
                    ↓
        value > threshold
                    ↓
              ONE WARNING

    While the value stays above the threshold, no more alerts are made.
    A new warning is possible only after the value first returns to/below
    the threshold and then crosses above it again.
    """
    global _smoke_alarm_active
    global _smoke_last_value
    global _smoke_last_threshold
    global _smoke_last_error

    time.sleep(2)

    while True:
        try:
            device = _get_smoke_sensor()

            if not device:
                _smoke_last_error = "smoke_sensor_not_configured"
                time.sleep(3)
                continue

            cfg = getattr(device, "cfg", {}) or {}
            base = str(cfg.get("base_url", "")).rstrip("/")
            endpoints = cfg.get("endpoints", {}) or {}
            path = endpoints.get("status", "/status")

            if not base or "XXX" in base:
                _smoke_last_error = "missing_smoke_sensor_ip"
                time.sleep(5)
                continue

            url = base + path

            with urllib.request.urlopen(url, timeout=3) as response:
                data = json.loads(response.read().decode("utf-8"))

            value = data.get("smoke")
            threshold = data.get("smoke_threshold", 1800)

            if not isinstance(value, (int, float)):
                _smoke_last_error = "invalid_smoke_value"
                time.sleep(2)
                continue

            if not isinstance(threshold, (int, float)):
                threshold = 1800

            value = float(value)
            threshold = float(threshold)

            _smoke_last_value = value
            _smoke_last_threshold = threshold
            _smoke_last_error = None

            above = value > threshold

            # ──────────────────────────────────────────────
            # RISING EDGE ONLY
            # ──────────────────────────────────────────────
            if above and not _smoke_alarm_active:
                _smoke_alarm_active = True
                core.set_smoke_lockout(True, value, threshold)
                _cut_power_for_smoke()
                _create_smoke_alert(value, threshold)

            # Reset alarm state when smoke returns to normal.
            # This allows a NEW warning if it crosses the threshold again.
            elif not above and _smoke_alarm_active:
                _smoke_alarm_active = False
                core.set_smoke_lockout(False, value, threshold)

        except Exception as e:
            # Keep the monitor alive. Do not create user-facing alerts
            # for ESP32 connection failures.
            _smoke_last_error = str(e)

        time.sleep(2)


def _start_smoke_monitor():
    global _smoke_monitor_started

    if _smoke_monitor_started:
        return

    _smoke_monitor_started = True

    threading.Thread(
        target=_smoke_monitor_loop,
        daemon=True,
        name="IRIS-Mobile-Smoke-Monitor",
    ).start()

    print("[IRIS] Mobile smoke monitor started.")


@app.on_event("startup")
def startup_event():
    _start_smoke_monitor()


@app.get("/api/smoke-alerts")
def smoke_alerts(since: int = 0):
    """
    Return smoke warnings that happened after the supplied alert ID.

    The phone polls this endpoint every 2 seconds.
    """
    with _smoke_lock:
        alerts = [
            alert for alert in _smoke_alerts
            if alert["id"] > since
        ]

        return {
            "alerts": alerts,
            "latest_id": _smoke_alert_id,
            "smoke": _smoke_last_value,
            "threshold": _smoke_last_threshold,
            "alarm_active": _smoke_alarm_active,
            "monitor_error": _smoke_last_error,
        }


# ══════════════════════════════════════════════════════════════
# CHAT — same Brain.chat() the desktop app calls
# ══════════════════════════════════════════════════════════════

@app.post("/api/chat", response_model=ChatResponse)
def chat(req: ChatRequest):
    if not req.message.strip():
        raise HTTPException(400, "Empty message.")

    handled, msg = core.handle_system_command(req.message.lower().strip())

    if handled:
        return ChatResponse(reply=msg or "Done.", ops=[])

    reply, ops = brain.chat(req.message)
    return ChatResponse(reply=reply, ops=ops)


# ══════════════════════════════════════════════════════════════
# VOICE — list voices, generate speech audio
# ══════════════════════════════════════════════════════════════

@app.get("/api/voices")
def list_voices():
    return {
        "male": list(core.voices_by_gender("male").keys()),
        "female": list(core.voices_by_gender("female").keys()),
        "current": core._tts_voice_label[0],
    }


@app.post("/api/voice/select")
def select_voice(label: str):
    core.set_voice(label)
    return {"ok": True, "current": core._tts_voice_label[0]}


@app.post("/api/tts")
def tts(req: TTSRequest):
    """Return raw MP3 bytes for browser playback."""
    try:
        voice_id = None

        if req.voice_label and req.voice_label in core.VOICE_LIBRARY:
            voice_id = core.VOICE_LIBRARY[req.voice_label][0]

        audio = core.generate_tts_audio(
            req.text,
            voice_id=voice_id,
            rate=req.rate,
        )

        return Response(content=audio, media_type="audio/mpeg")

    except Exception as e:
        raise HTTPException(500, f"TTS generation failed: {e}")


# ══════════════════════════════════════════════════════════════
# SMART HOME — same IoTController the desktop app uses
# ══════════════════════════════════════════════════════════════

@app.get("/api/devices")
def list_devices():
    if not brain.iot:
        return {
            "devices": [],
            "note": (
                "IoT controller not available "
                "(paho-mqtt/requests missing, or devices.json not found)."
            ),
        }

    return {"devices": brain.iot.list_devices()}


# Actions that would restore power to a light/fan — blocked while the
# smoke alarm is active. Anything that keeps/turns it off is always
# allowed (off / stop), and the buzzer is exempt since turning it off
# manually is a legitimate "ok I heard it" action.
# Actions that would restore power to a light/fan — blocked while the
# smoke alarm is active. Anything that keeps/turns it off is always
# allowed (off / stop), and the buzzer is exempt since turning it off
# manually is a legitimate "ok I heard it" action.
@app.post("/api/devices/{device_id}/command")
def device_command(device_id: str, req: DeviceCommandRequest):
    if not brain.iot:
        raise HTTPException(503, "IoT controller not available.")

    # Smoke sensor is automatic and cannot be manually switched.
    if device_id.lower() == "smoke_sensor":
        raise HTTPException(
            400,
            "Smoke sensor is automatic. It does not have an ON/OFF command.",
        )

    device = brain.iot.devices.get(device_id)

    # Safety lockout: while smoke is above threshold, refuse to turn a
    # light/fan back on from the app — it would immediately undo the
    # automatic cutoff. Shared with chat/voice via iris_core, so the
    # lockout can't be bypassed by using a different IRIS entry point.
    if core._blocked_by_smoke_lockout(device, req.action):
        raise HTTPException(400, core.smoke_lockout_message(device))

    ok, message = brain.iot.send_command(device_id, req.action)

    if not ok:
        raise HTTPException(400, message)

    return {"ok": True, "message": message}


# ══════════════════════════════════════════════════════════════
# SETTINGS
# ══════════════════════════════════════════════════════════════

@app.post("/api/settings/api-key")
def set_api_key(req: ApiKeyRequest):
    brain.set_api_key(req.api_key)
    return {"ok": True}


@app.get("/api/status")
def status():
    return {
        "build": core.IRIS_BUILD,
        "groq_connected": brain.client is not None,
        "iot_available": brain.iot is not None,
        "current_voice": core._tts_voice_label[0],
        "current_language": core.current_language(),
        "smoke_monitor": True,
        "smoke_value": _smoke_last_value,
        "smoke_threshold": _smoke_last_threshold,
        "smoke_alarm_active": _smoke_alarm_active,
    }


# ══════════════════════════════════════════════════════════════
# STATIC FRONTEND
# ══════════════════════════════════════════════════════════════

WEB_DIR = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "web",
)


@app.get("/")
def index():
    return FileResponse(os.path.join(WEB_DIR, "index.html"))


app.mount("/", StaticFiles(directory=WEB_DIR), name="web")


if __name__ == "__main__":
    import uvicorn

    print(
        f"IRIS server (build {core.IRIS_BUILD}) "
        "starting on http://0.0.0.0:8000"
    )
    print(
        "On your phone (same WiFi): "
        "http://<this-PC-LAN-IP>:8000"
    )

    uvicorn.run(
        app,
        host="0.0.0.0",
        port=8000,
    )