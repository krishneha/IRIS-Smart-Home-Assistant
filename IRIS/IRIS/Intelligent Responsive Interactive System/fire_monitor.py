"""
Fire / Smoke Emergency Monitor for IRIS
────────────────────────────────────────
Reads sensor data from an ESP32 (Bluetooth serial, or any source that
emits JSON lines like {"temp": 32.5, "humidity": 55, "smoke": 120,
"flame": false}), evaluates danger thresholds, and drives IRIS's
emergency response:

  • Desktop alert + spoken warning (via IRIS's own log/TTS)
  • Telegram and/or email notification
  • Emergency device actions (fan off, buzzer on, LED flash) via the
    same IoTController used for normal smart-home commands
  • Repeats the warning every `repeat_seconds` while danger persists
  • Logs every alert/clear event to ~/.iris_fire_log.jsonl

This module has no IRIS-specific imports — it takes callables for
speaking/logging and an optional IoTController, so it can be tested and
reused independently of the UI.
"""
import json
import os
import time
import threading
import datetime
import smtplib
from email.mime.text import MIMEText

try:
    import serial  # pyserial — works for ESP32 classic-Bluetooth SPP (rfcomm) or USB
    _SERIAL_OK = True
except ImportError:
    _SERIAL_OK = False

try:
    import requests
    _HTTP_OK = True
except ImportError:
    _HTTP_OK = False


DEFAULT_THRESHOLDS = {
    "temp_c": 60.0,        # °C
    "smoke_raw": 300,      # MQ2/MQ135 analog reading — calibrate per sensor/room
    "flame_detected": True,
}

LOG_FILE = os.path.join(os.path.expanduser("~"), ".iris_fire_log.jsonl")


class FireMonitor:
    def __init__(self, iot_controller=None, speak_fn=None, log_fn=None,
                 port=None, baud=115200, thresholds=None,
                 telegram_token=None, telegram_chat_id=None,
                 email_cfg=None, repeat_seconds=15,
                 emergency_devices=None):
        """
        iot_controller     : shared IoTController (see iot/controller.py) —
                              used to turn the fan off / buzzer on / flash an LED.
        speak_fn            : callable(text) -> speak it aloud. Pass IRIS's say().
        log_fn              : callable(tag, text) -> write to IRIS's on-screen log.
        port                : serial/Bluetooth port for the ESP32
                              (e.g. 'COM5' on Windows, '/dev/rfcomm0' on Linux).
        thresholds          : override any of DEFAULT_THRESHOLDS.
        telegram_token/chat : for Telegram bot alerts (create a bot via @BotFather).
        email_cfg           : {"smtp_host","smtp_port","user","password","to"}.
        repeat_seconds      : how often to repeat the warning while danger persists.
        emergency_devices   : {"fan": "<device id>", "buzzer": "<device id>",
                               "led": "<device id>"} — any of these can be omitted.
        """
        self.iot               = iot_controller
        self.speak              = speak_fn or (lambda t: None)
        self.log                = log_fn or (lambda tag, t: print(f"[{tag}] {t}"))
        self.port                = port
        self.baud                = baud
        self.thresholds          = {**DEFAULT_THRESHOLDS, **(thresholds or {})}
        self.telegram_token      = telegram_token
        self.telegram_chat_id    = telegram_chat_id
        self.email_cfg           = email_cfg
        self.repeat_seconds      = repeat_seconds
        self.emergency_devices   = emergency_devices or {}

        self._ser           = None
        self._running       = False
        self._in_emergency  = False
        self._last_warning  = 0
        self.last_reading   = {}

    # ── LIFECYCLE ────────────────────────────────────────────────────
    def start(self):
        if self._running:
            return
        if not _SERIAL_OK:
            self.log("system", "Fire monitor: pyserial not installed — pip install pyserial")
            return
        if not self.port:
            self.log("system", "Fire monitor: no serial/Bluetooth port configured — skipping.")
            return
        self._running = True
        threading.Thread(target=self._run_loop, daemon=True).start()
        self.log("system", f"Fire monitor started on {self.port}.")

    def stop(self):
        self._running = False
        if self._ser:
            try: self._ser.close()
            except Exception: pass

    def _connect(self):
        try:
            self._ser = serial.Serial(self.port, self.baud, timeout=2)
            return True
        except Exception as e:
            self.log("system", f"Fire monitor: couldn't open {self.port} ({e}). Retrying in 10s.")
            return False

    def _run_loop(self):
        while self._running:
            if not self._ser and not self._connect():
                time.sleep(10)
                continue
            try:
                line = self._ser.readline().decode(errors="ignore").strip()
                if not line:
                    continue
                reading = json.loads(line)
                self.last_reading = reading
                self._evaluate(reading)
            except json.JSONDecodeError:
                continue   # a partial/garbled line — just wait for the next one
            except Exception as e:
                self.log("system", f"Fire monitor read error: {e}. Reconnecting.")
                try: self._ser.close()
                except Exception: pass
                self._ser = None
                time.sleep(5)

    # ── DANGER LOGIC ─────────────────────────────────────────────────
    def _evaluate(self, reading):
        temp  = reading.get("temp")
        smoke = reading.get("smoke")
        flame = reading.get("flame")
        danger = (
            (temp  is not None and temp  > self.thresholds["temp_c"]) or
            (smoke is not None and smoke > self.thresholds["smoke_raw"]) or
            (flame is not None and bool(flame) == self.thresholds["flame_detected"])
        )
        if danger:
            self._handle_emergency(reading)
        elif self._in_emergency:
            self._clear_emergency()

    def _handle_emergency(self, reading):
        now = time.time()
        first_time = not self._in_emergency
        self._in_emergency = True
        if first_time or (now - self._last_warning) >= self.repeat_seconds:
            self._last_warning = now
            self._fire_alert(reading, first_time)

    def _clear_emergency(self):
        self._in_emergency = False
        self.log("system", "✓ Fire monitor: conditions back to normal.")
        self.speak("The danger has passed. Conditions are back to normal.")
        self._append_log({"event": "cleared", "time": datetime.datetime.now().isoformat()})

    # ── RESPONSE ─────────────────────────────────────────────────────
    def _fire_alert(self, reading, first_time):
        ts   = datetime.datetime.now().strftime("%I:%M %p")
        temp = reading.get("temp", "unknown")
        msg = (f"🚨 Emergency Alert\nPossible fire detected.\n"
               f"Temperature: {temp}°C\nTime: {ts}\nPlease check immediately.")

        self.log("system", "🚨 FIRE DETECTED — " + msg.replace("\n", "  "))
        self.speak("Warning. Possible fire detected. Please check immediately.")

        if first_time:
            self._run_emergency_actions()
        self._notify_telegram(msg)
        self._notify_email(msg)
        self._append_log({"event": "alert", "reading": reading,
                           "time": datetime.datetime.now().isoformat()})

    def _run_emergency_actions(self):
        """Turn off the fan (don't feed a fire with airflow), and trigger a
        buzzer/LED if you've wired one up as a smart-plug device — reuses
        the exact same IoTController as normal 'turn on the light' commands."""
        if not self.iot:
            return
        fan    = self.emergency_devices.get("fan")
        buzzer = self.emergency_devices.get("buzzer")
        led    = self.emergency_devices.get("led")
        if fan:
            self.iot.send_command(fan, "off")
        if buzzer:
            self.iot.send_command(buzzer, "on")
        if led:
            self.iot.send_command(led, "toggle")

    def _notify_telegram(self, text):
        if not (_HTTP_OK and self.telegram_token and self.telegram_chat_id):
            return
        try:
            url = f"https://api.telegram.org/bot{self.telegram_token}/sendMessage"
            requests.post(url, json={"chat_id": self.telegram_chat_id, "text": text}, timeout=5)
        except Exception as e:
            self.log("system", f"Telegram alert failed: {e}")

    def _notify_email(self, text):
        cfg = self.email_cfg
        if not cfg:
            return
        try:
            msg = MIMEText(text)
            msg["Subject"] = "IRIS Emergency Alert — Possible Fire Detected"
            msg["From"]    = cfg["user"]
            msg["To"]      = cfg["to"]
            with smtplib.SMTP(cfg["smtp_host"], cfg.get("smtp_port", 587)) as s:
                s.starttls()
                s.login(cfg["user"], cfg["password"])
                s.sendmail(cfg["user"], [cfg["to"]], msg.as_string())
        except Exception as e:
            self.log("system", f"Email alert failed: {e}")

    def _append_log(self, entry):
        try:
            with open(LOG_FILE, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry) + "\n")
        except Exception:
            pass
