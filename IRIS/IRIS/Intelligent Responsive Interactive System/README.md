# I.R.I.S (formerly J.A.R.V.I.S) — what changed

Renamed the file from `jarvis.py` to `iris.py`. Install dependencies with:

```
pip install -r requirements.txt
```

Run it with:

```
python iris.py
```

Your existing `.jarvis_memory.json` (conversation history) is picked up
automatically the first time you run IRIS — no manual migration needed.

## Your 8 requests, and what was done

1. **Voices segregated by gender** — the sidebar now has two separate
   dropdowns, "MALE VOICES" and "FEMALE VOICES", instead of one mixed list.
   Picking a voice in one clears the other.

2. **Voice kept talking after turning it off** — fixed. Playback now runs
   through `pygame.mixer`, which can be stopped instantly. Turning Voice OFF
   (or picking a new voice) now calls `stop_speaking()`, which kills the
   current line immediately and clears anything queued up behind it.

3. **Debugged / fixed bugs**, including:
   - File writes now use UTF-8 explicitly (previous version could mangle
     non-ASCII text written to files).
   - The offline TTS fallback used a blocking `subprocess.run` that couldn't
     be interrupted — switched to `Popen` + tracked handle so it can be
     killed the same way as the main voice path.
   - Memory file now migrates gracefully from the old JARVIS install instead
     of silently starting over.

4. **Multiple core-color options, applied together** — new "CORE COLOR"
   section in the sidebar. Pick from several two-color presets (Cyan/Purple,
   Emerald/Gold, Red/Blue, Pink/Teal, Sunset/Ice, Mono Silver), or choose
   "Custom…" to pick any two colors yourself via a color picker. Both
   colors apply live, everywhere — the orb, header, buttons, and log all
   update together.

5. **Light profanity filter** — a small built-in filter masks common curse
   words in IRIS's replies (e.g. `s**t`), and the system prompt tells the
   model to keep language clean. It's intentionally light-touch — it masks
   words rather than blocking or rewriting your conversation.

6. **YouTube playback made more reliable** — added a dependency-free
   fallback that finds a real video ID directly, so "play X on YouTube"
   still opens and plays an actual video even if the optional
   `youtube-search` package isn't installed or breaks. Also recognizes more
   phrasings ("watch X", "play X video").

7. **Generated code auto-saved + zipped** — any code block IRIS writes in
   any language is automatically saved into an `iris_outputs` folder
   (inside your project folder if one's loaded, otherwise
   `~/IRIS_outputs`), which is also zipped after each response — similar to
   how Claude.ai surfaces generated files for download. A new "📦 Code
   Outputs" sidebar button opens that folder directly.

8. **Renamed JARVIS → IRIS** — window title, on-screen labels, greetings,
   log tags, memory file name (`~/.iris_memory.json`), and the AI persona in
   the system prompt.

## Notes / things worth knowing

- **pygame** is now a primary dependency (for interruptible voice playback).
  If it's missing, IRIS still runs — voice falls back to the old
  non-interruptible playback, and toggling Voice OFF will only stop the
  *next* line rather than the current one, so it's worth installing it.
- **GROQ_MODEL** (`llama-3.3-70b-versatile`) was left as-is — I didn't touch
  the model ID or your Groq key, since that's account/API-side, not a bug in
  the app itself. If you get model-not-found errors, check your Groq
  console for the current supported model name.
- The profanity filter is intentionally minimal (a short common-word list)
  rather than an exhaustive blocklist, per your "little restrictions" ask.

---

## Smart-Home / IoT Integration (new)

**Architecture**

```
   You (voice/text)
        │
        ▼
   IRIS (iris.py)
        │
        ├─ obvious commands ("turn on the bedroom light")
        │  → matched instantly by regex, no LLM round-trip
        │
        └─ everything else → LLM, which can emit [DEVICE: id action]
                              tags for less literal phrasing
        │
        ▼
   iot/controller.py  (IoTController)
        │
   ┌────┼─────────────┬───────────────┐
   ▼    ▼             ▼               ▼
  MQTT  HTTP     WebSocket      devices.json
  (door (ESP32                  (device registry —
   lock, relay,                  add a device here,
   sensors) boards)              no code changes)
```

- **`devices.json`** — the device registry. Each device has an `id`,
  `name`, `room`, `type`, and `protocol` (mqtt / http / websocket) plus
  whatever that protocol needs (topics, base URL, endpoints). Adding a
  device is a JSON edit, not a code change — that's the "modular" piece.
- **`iot/controller.py`** — `IoTController` talks to devices over MQTT
  (`paho-mqtt`), HTTP (`requests`), or WebSocket, and always returns
  `(success, message)` with the device's resulting state, not just "sent".
  For MQTT it waits briefly on the device's state topic for a real
  confirmation before falling back to "sent, no confirmation received".
- **Two ways commands reach a device:**
  1. **Fast path** — plain phrasings ("turn on X", "open X", "lock X") are
     matched locally and dispatched immediately, without waiting on the LLM.
  2. **LLM path** — anything more natural ("it's getting warm in here") lets
     the model reason about which device and emits `[DEVICE: id action]`,
     which IRIS then executes the same way. The system prompt is given the
     live device list + current state every turn, so the model always knows
     what's actually connected — it can't invent a device.
- **New sidebar button**: "🏠 Devices" — lists every connected device and
  its last known state in the chat log.
- **`examples/esp32_relay/esp32_relay.ino`** — ESP32 sketch exposing
  `/relay/on`, `/relay/off`, `/status` over HTTP — matches an `"http"`
  device in `devices.json`.
- **`examples/raspberry_pi/rpi_gpio_mqtt.py`** — Raspberry Pi script that
  subscribes to an MQTT command topic and drives a GPIO relay (works for a
  light/fan/AC relay or a door lock), publishing confirmed state back —
  matches an `"mqtt"` device in `devices.json`.

**To use it:** edit `devices.json` with your real device IPs/topics, flash
the matching sketch/script to your ESP32 or Pi, run an MQTT broker (e.g.
[Mosquitto](https://mosquitto.org/)) if you're using MQTT devices, then just
talk to IRIS: *"turn on the living room light"*, *"lock the front door"*.

## Fire / Smoke Detection & Emergency Alerts (new)

- **`fire_monitor.py`** — `FireMonitor` reads JSON sensor readings
  (`{"temp":..,"humidity":..,"smoke":..,"flame":..}`) from an ESP32 over
  Bluetooth/serial, checks them against thresholds, and on danger:
  logs it, speaks a warning aloud, shows it in IRIS's log, sends a Telegram
  and/or email alert, and runs emergency device actions (turns the fan off,
  can turn a buzzer/LED on) through the *same* `IoTController` used for
  normal commands. It keeps repeating the warning every `repeat_seconds`
  while the danger persists, and announces when things clear.
- **`examples/esp32_fire_sensor/esp32_fire_sensor.ino`** — ESP32 sketch
  reading a DHT11 + MQ2/MQ135 smoke sensor + flame sensor, streaming JSON
  over Bluetooth Serial for `fire_monitor.py` to read.
- **Opt-in, off by default**: copy `fire_config.example.json` to
  `fire_config.json` next to `iris.py` and fill in your COM/Bluetooth port
  to enable it. If that file doesn't exist, IRIS runs exactly as before —
  nothing extra starts.

## About the big multilingual / mobile-UI / "creative features" spec

That spec (multilingual voice, a full mobile-first glassmorphism web app,
cloud hosting, voice authentication, vision, predictive automation, etc.)
describes several genuinely separate subsystems — each one is realistically
its own project, not a quick add-on. Building all of it at once would mean
shallow, half-working versions of everything rather than anything you could
actually rely on.

What's built now (fire detection + IoT) was the most self-contained,
highest-value piece that plugs cleanly into the existing app. A sensible
next-phase order for the rest, if you want to keep going:

1. **Code quality pass** (Feature 3) — cheap, safe, improves everything else.
2. **Multilingual voice** (Feature 1) — biggest usability win, contained to
   the STT/TTS + system-prompt layer, doesn't require the web UI.
3. **Web UI + backend API split** (Features 4/5) — a real project on its
   own (frontend framework, auth, hosting). Best tackled after 1–2 are solid.
4. **Creative/automation features** (Feature 6) — routines, scheduling,
   personality modes, etc. — layer on naturally once the backend API from
   step 3 exists to hang them off of.

Tell me which one to start on and I'll build it the same way — real,
working code, not a stub.

## Multilingual Voice (Feature 1 — now built)

- **10 languages**: English, Hindi, Tamil, French, German, Spanish,
  Japanese, Korean, Chinese, Arabic. Adding another is one entry in the
  `LANGUAGES` dict — no other code changes.
- **New "LANGUAGE" sidebar picker** — switches both speech recognition
  (what you can *say*) and text-to-speech (what IRIS replies *in*) together.
  Picking one of the English MALE/FEMALE personality voices automatically
  switches the language back to English too, so voice and language never
  disagree.
- **"Auto-Detect"** option in that same picker — best-effort: since free
  Google STT has no real language-ID mode, it tries each supported
  language in turn and uses whichever one actually transcribes something.
  It's a genuine best-effort, not a guarantee — a dedicated language-ID
  step would be more reliable if this matters a lot to you.
- **Voice commands**: say/type "change language to Tamil", "switch language
  to French", etc. — switches instantly, no AI round-trip, and confirms
  back to you *in that language*.
- **Smart-home confirmations** ("Light is now on") are localized via a
  small phrase table for instant fast-path replies; free-form chat is
  localized by the model itself, since the system prompt tells it the
  user's preferred language every turn.
- **Caveat**: if a script (Hindi/Tamil/Japanese/Korean/Chinese/Arabic)
  doesn't render in the chat log, install a font with those glyphs on your
  OS — Tkinter uses your system font and won't substitute one on its own.

---

## Turning IRIS into an app

`iris.py` now imports its brain, voice engine, and smart-home logic from
**`iris_core.py`** — a headless module with no Tkinter dependency. That
split is what makes both of the paths below possible without maintaining
two separate copies of the assistant's logic.

### Windows — a real double-click `.exe`

```
pip install -r requirements.txt
build.bat
```
`build.bat` installs dependencies, verifies every one of them actually
imports (catching a broken environment *before* wasting time on a build
that would just crash on launch), then runs PyInstaller. The finished app
lands at `dist\IRIS\IRIS.exe`. Copy the **whole** `dist\IRIS` folder
if you move it to another PC — PyInstaller puts supporting files alongside
the exe that it needs at runtime.

Rebuilding after you change the code: just run `build.bat` again (or
`pyinstaller IRIS.spec --noconfirm` directly, once dependencies are already
installed).

### Android (or any phone/browser) — install as a PWA

```
pip install -r requirements.txt
run_server.bat
```
This starts `server.py`, a small FastAPI backend that wraps the exact same
`iris_core.py` the desktop app uses — same Groq brain, same memory file,
same voices, same smart-home devices. `run_server.bat` prints this PC's
local network address; on your phone (same WiFi), open
`http://<that-address>:8000` in the browser, then use the browser menu →
**"Add to Home Screen"**. It installs with its own icon and opens full-screen
like a native app.

The phone frontend (`web/` folder) supports Chat mode (always works) and
Voice mode (uses the phone browser's built-in speech recognition — falls
back to a clear message in Chat mode if the browser doesn't support it or
mic permission is denied). Smart-home devices and voice settings are all
controllable from the phone too.

**Note:** the desktop app and the phone PWA can both be used — they share
the same memory file, so a conversation started on one continues on the
other.

