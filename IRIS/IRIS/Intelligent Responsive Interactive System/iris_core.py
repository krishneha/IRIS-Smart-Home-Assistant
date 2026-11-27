"""
IRIS Core — shared backend logic (Brain / LLM chat, TTS generation,
IoT control, system actions) with NO Tkinter dependency.

Used by BOTH:
  - iris.py    (the desktop Tkinter app)
  - server.py  (the FastAPI backend for the web/PWA frontend)

Extracted so the same tested logic runs identically in both places —
not a rewrite, not a fork.
"""
"""
I.R.I.S  —  Complete Edition
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
• UI     : Tkinter + Canvas orb, with selectable core-color themes (multiple
           accent colors, picked live, applied everywhere at once)
• TTS    : Edge neural voices, grouped by MALE / FEMALE, with instant stop —
           turning voice off (or picking a new voice) kills playback immediately
           instead of letting the current line finish
• STT    : SpeechRecognition + sounddevice (button-triggered, no spam)
• Brain  : Groq Cloud (Llama 3.3 70B) via OpenAI-compatible API with full conversation memory
• Files  : Browse / create / edit project folders via chat
• Code   : Any code IRIS writes (any language) is auto-saved into an outputs
           folder and zipped, like a downloadable file panel
• Safety : Light profanity filter on replies — minimal restriction, just keeps
           things clean
• Memory : Full conversation history kept in session; summarised every 30 turns
"""

IRIS_BUILD = "2026-08-06.3"   # bump this on every delivered fix — printed at startup
                              # AND shown in the on-screen log, so "did the fix even
                              # apply" is never a guessing game again.

import threading, subprocess, queue, sys, os
import datetime, math, time, tempfile, json, re, zipfile
import webbrowser, platform, urllib.parse, urllib.request
import speech_recognition as sr
import sounddevice as sd
import scipy.io.wavfile as wavfile
import numpy as np

try:
    from iot.controller import IoTController
    _IOT_OK = True
except Exception:
    _IOT_OK = False

# Optional — enables playing the actual first YouTube result instead of just
# opening a search page. `pip install youtube-search` to enable this.
try:
    from youtube_search import YoutubeSearch
    _YT_SEARCH_OK = True
except ImportError:
    _YT_SEARCH_OK = False

# ── Groq (OpenAI-compatible) ─────────────────────────────────────────────────
try:
    import openai
    _GROQ_OK = True
except ImportError:
    _GROQ_OK = False

# Paste your Groq key here, OR set it as an environment variable named GROQ_API_KEY,
# OR paste it into the app's settings panel once it's running (preferred — nothing
# gets hardcoded into the file that way).
GROQ_API_KEY = os.environ.get("GROQ_API_KEY", "")
GROQ_BASE_URL = "https://api.groq.com/openai/v1"
GROQ_MODEL = "openai/gpt-oss-120b"  # llama-3.3-70b-versatile was deprecated
                                     # by Groq (June 2026) and now 404s —
                                     # this is Groq's recommended replacement.
                                     # Lighter/faster option: "openai/gpt-oss-20b"

# ══════════════════════════════════════════════════════════════
#  SYSTEM ACTIONS  —  open apps, open websites, control YouTube
# ══════════════════════════════════════════════════════════════
_OS = platform.system().lower()   # 'windows' | 'darwin' | 'linux'

# Common desktop apps → the launch command per OS. Add your own here freely.
APP_ALIASES = {
    "notepad":       {"windows": "notepad",         "darwin": "TextEdit",              "linux": "gedit"},
    "calculator":    {"windows": "calc",             "darwin": "Calculator",             "linux": "gnome-calculator"},
    "file explorer": {"windows": "explorer",         "darwin": "Finder",                 "linux": "nautilus"},
    "files":         {"windows": "explorer",         "darwin": "Finder",                 "linux": "nautilus"},
    "terminal":      {"windows": "cmd",              "darwin": "Terminal",               "linux": "x-terminal-emulator"},
    "cmd":           {"windows": "cmd",              "darwin": "Terminal",               "linux": "x-terminal-emulator"},
    "chrome":        {"windows": "chrome",           "darwin": "Google Chrome",          "linux": "google-chrome"},
    "firefox":       {"windows": "firefox",          "darwin": "Firefox",                "linux": "firefox"},
    "edge":          {"windows": "msedge",           "darwin": "Microsoft Edge",         "linux": "microsoft-edge"},
    "vscode":        {"windows": "code",             "darwin": "Visual Studio Code",     "linux": "code"},
    "vs code":       {"windows": "code",             "darwin": "Visual Studio Code",     "linux": "code"},
    "word":          {"windows": "winword",          "darwin": "Microsoft Word",         "linux": "libreoffice --writer"},
    "excel":         {"windows": "excel",             "darwin": "Microsoft Excel",       "linux": "libreoffice --calc"},
    "spotify":       {"windows": "spotify",           "darwin": "Spotify",               "linux": "spotify"},
    "paint":         {"windows": "mspaint",           "darwin": "Preview",               "linux": "gimp"},
}

# Common websites → URL, so "open youtube" / "open github" work without the AI.
SITE_ALIASES = {
    "youtube":   "https://youtube.com",
    "google":    "https://google.com",
    "gmail":     "https://mail.google.com",
    "github":    "https://github.com",
    "facebook":  "https://facebook.com",
    "twitter":   "https://twitter.com",
    "x":         "https://x.com",
    "instagram": "https://instagram.com",
    "reddit":    "https://reddit.com",
    "amazon":    "https://amazon.com",
    "netflix":   "https://netflix.com",
    "spotify":   "https://open.spotify.com",
    "wikipedia": "https://wikipedia.org",
    "linkedin":  "https://linkedin.com",
    "maps":      "https://maps.google.com",
}

def open_website(url):
    """Open any URL/domain in the default browser."""
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    webbrowser.open(url)
    return f"Opened {url} in your browser."

def open_application(name):
    """Best-effort cross-platform app launcher."""
    key = name.lower().strip()
    target = None
    for alias, plats in APP_ALIASES.items():
        if alias in key or key in alias:
            target = plats.get(_OS, plats.get("windows"))
            break
    if not target:
        target = name  # fall back to trying the raw name as a launch command

    try:
        if _OS == "windows":
            if hasattr(os, "startfile") and " " not in target:
                os.startfile(target)
            else:
                subprocess.Popen(target, shell=True)
        elif _OS == "darwin":
            subprocess.Popen(["open", "-a", target])
        else:
            subprocess.Popen(target.split())
        return True, f"Opening {name}."
    except Exception as e:
        return False, f"Couldn't open {name}: {e}"

def youtube_search_url(query):
    return f"https://www.youtube.com/results?search_query={urllib.parse.quote(query)}"

def _fetch_first_youtube_id(query):
    """Dependency-free fallback: pull the first videoId straight out of the
    YouTube search-results page. Doesn't need the youtube_search package,
    so video playback still works even if that optional dep isn't installed."""
    try:
        url = "https://www.youtube.com/results?search_query=" + urllib.parse.quote(query)
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=6) as resp:
            html = resp.read().decode("utf-8", errors="ignore")
        m = re.search(r'"videoId":"([a-zA-Z0-9_-]{11})"', html)
        if m:
            return m.group(1)
    except Exception:
        pass
    return None

def youtube_play_first(query):
    """Open (and actually start) the top YouTube result. Tries the
    youtube_search package first, then a built-in scrape fallback, and only
    falls back to a plain search-results page as a last resort."""
    query = query.strip()
    if _YT_SEARCH_OK:
        try:
            data = json.loads(YoutubeSearch(query, max_results=1).to_json())
            videos = data.get("videos", [])
            if videos:
                url = f"https://www.youtube.com{videos[0]['url_suffix']}"
                webbrowser.open(url)
                return f"Playing '{videos[0]['title']}' on YouTube."
        except Exception:
            pass
    vid = _fetch_first_youtube_id(query)
    if vid:
        webbrowser.open(f"https://www.youtube.com/watch?v={vid}&autoplay=1")
        return f"Playing your top YouTube result for '{query}'."
    webbrowser.open(youtube_search_url(query))
    return f"Opened YouTube search results for '{query}'."

def handle_system_command(q):
    """Try to satisfy an 'open X' / 'play X on youtube' request without
    calling the AI at all. Returns (handled: bool, response: str|None)."""
    ql = q.lower().strip()

    m = re.match(r'^(?:play|watch|search youtube for|youtube search|search youtube)\s+(.+)$', ql)
    if m:
        query = re.sub(r'\bon youtube\b', '', m.group(1))
        query = re.sub(r'\bvideo\b\s*$', '', query).strip()
        if query:
            return True, youtube_play_first(query)

    if ql in ("open youtube", "launch youtube"):
        return True, "Opening YouTube." if webbrowser.open(SITE_ALIASES["youtube"]) else None

    m = re.match(r'^open\s+(.+)$', ql)
    if m:
        target = m.group(1).strip()
        if target in ("browser", "the browser", "a browser", "web browser"):
            webbrowser.open("https://www.google.com")
            return True, "Opening your browser."
        if target in SITE_ALIASES:
            webbrowser.open(SITE_ALIASES[target])
            return True, f"Opening {target.title()}."
        for alias in APP_ALIASES:
            if alias in target:
                ok, msg = open_application(target)
                return True, msg
        if "." in target and " " not in target:
            return True, open_website(target)

    return False, None

# ══════════════════════════════════════════════════════════════
#  TTS  — Microsoft Edge Neural voices (natural, human-like, free)
#  Falls back to pyttsx3 automatically if edge-tts isn't installed
#  or there's no internet connection.
# ══════════════════════════════════════════════════════════════
try:
    import edge_tts
    import asyncio
    _EDGE_OK = True
except ImportError:
    _EDGE_OK = False

try:
    from playsound import playsound
    _PLAYSOUND_OK = True
except ImportError:
    _PLAYSOUND_OK = False

# pygame gives us playback we can actually STOP mid-sentence (pygame.mixer.music.stop()).
# playsound/os-native openers can't be interrupted once started — that's what caused
# voice to keep talking after the Voice toggle was switched off. pygame is now the
# primary playback path; playsound/os-native are only used if pygame isn't available.
try:
    import pygame
    pygame.mixer.init()
    _PYGAME_OK = True
except Exception:
    _PYGAME_OK = False

# Expanded catalog of distinct-sounding neural voices — real Microsoft Edge
# neural voices, not celebrity clones (voice cloning of real people isn't
# something IRIS does). Each has a genuinely different tone/energy so you
# can actually pick a personality that fits, not just "a man" / "a woman."
# label -> (edge_voice_id, gender)
VOICE_LIBRARY = {
    "Guy — Warm & Steady (US)":        ("en-US-GuyNeural",     "male"),
    "Davis — Deep & Energetic (US)":   ("en-US-DavisNeural",   "male"),
    "Tony — Smooth & Confident (US)":  ("en-US-TonyNeural",    "male"),
    "Eric — Calm & Measured (US)":     ("en-US-EricNeural",    "male"),
    "Jason — Upbeat & Casual (US)":    ("en-US-JasonNeural",   "male"),
    "Ryan — Sharp (British)":          ("en-GB-RyanNeural",    "male"),
    "Prabhat — Warm (Indian)":         ("en-IN-PrabhatNeural", "male"),
    "William — Bright (Australian)":  ("en-AU-WilliamNeural", "male"),
    "Aria — Expressive & Lively (US)": ("en-US-AriaNeural",    "female"),
    "Jenny — Friendly & Bubbly (US)":  ("en-US-JennyNeural",   "female"),
    "Emma — Bright & Warm (US)":       ("en-US-EmmaNeural",    "female"),
    "Michelle — Crisp & Cheerful (US)":("en-US-MichelleNeural","female"),
    "Sonia — Polished (British)":      ("en-GB-SoniaNeural",   "female"),
    "Neerja — Warm (Indian)":          ("en-IN-NeerjaNeural",  "female"),
    "Natasha — Bright (Australian)":  ("en-AU-NatashaNeural", "female"),
}

def voices_by_gender(gender):
    """Return {label: (voice_id, gender)} filtered to one gender — used to
    populate the two segregated MALE / FEMALE pickers in the UI (English only —
    see LANGUAGES below for other languages)."""
    return {label: v for label, v in VOICE_LIBRARY.items() if v[1] == gender}

# ── LANGUAGES ────────────────────────────────────────────────────────────
# One default male + female Edge neural voice per language, plus the
# BCP-47 code Google Speech Recognition expects for STT. Adding a language
# later is one dict entry — no other code changes needed.
LANGUAGES = {
    "en": {"name": "English",  "stt": "en-US",
           "voices": {"male": "en-US-GuyNeural",     "female": "en-US-AriaNeural"}},
    "hi": {"name": "Hindi",    "stt": "hi-IN",
           "voices": {"male": "hi-IN-MadhurNeural",  "female": "hi-IN-SwaraNeural"}},
    "ta": {"name": "Tamil",    "stt": "ta-IN",
           "voices": {"male": "ta-IN-ValluvarNeural","female": "ta-IN-PallaviNeural"}},
    "fr": {"name": "French",   "stt": "fr-FR",
           "voices": {"male": "fr-FR-HenriNeural",   "female": "fr-FR-DeniseNeural"}},
    "de": {"name": "German",   "stt": "de-DE",
           "voices": {"male": "de-DE-ConradNeural",  "female": "de-DE-KatjaNeural"}},
    "es": {"name": "Spanish",  "stt": "es-ES",
           "voices": {"male": "es-ES-AlvaroNeural",  "female": "es-ES-ElviraNeural"}},
    "ja": {"name": "Japanese", "stt": "ja-JP",
           "voices": {"male": "ja-JP-KeitaNeural",   "female": "ja-JP-NanamiNeural"}},
    "ko": {"name": "Korean",   "stt": "ko-KR",
           "voices": {"male": "ko-KR-InJoonNeural",  "female": "ko-KR-SunHiNeural"}},
    "zh": {"name": "Chinese",  "stt": "zh-CN",
           "voices": {"male": "zh-CN-YunxiNeural",   "female": "zh-CN-XiaoxiaoNeural"}},
    "ar": {"name": "Arabic",   "stt": "ar-SA",
           "voices": {"male": "ar-SA-HamedNeural",   "female": "ar-SA-ZariyahNeural"}},
}
# Auto-detect (best-effort): tries STT in each of these, in order, and uses
# the first one that successfully transcribes something.
AUTO_DETECT_ORDER = ["en", "hi", "ta", "fr", "es", "de", "zh", "ja", "ko", "ar"]

# Short device-confirmation phrases per language, so fast-path smart-home
# replies ("Light has been turned on.") come back in the selected language
# without needing an LLM round-trip. Free-form chat replies are localized
# by the model itself via the system prompt, not this dict.
DEVICE_STATE_PHRASES = {
    "en": {"on": "is now on", "off": "is now off", "open": "is now open", "close": "is now closed"},
    "hi": {"on": "अब चालू है", "off": "अब बंद है", "open": "अब खुला है", "close": "अब बंद है"},
    "ta": {"on": "இப்போது ஆன் செய்யப்பட்டுள்ளது", "off": "இப்போது ஆஃப் செய்யப்பட்டுள்ளது",
           "open": "இப்போது திறக்கப்பட்டுள்ளது", "close": "இப்போது மூடப்பட்டுள்ளது"},
    "fr": {"on": "est maintenant allumé", "off": "est maintenant éteint",
           "open": "est maintenant ouvert", "close": "est maintenant fermé"},
    "de": {"on": "ist jetzt an", "off": "ist jetzt aus",
           "open": "ist jetzt offen", "close": "ist jetzt geschlossen"},
    "es": {"on": "está ahora encendido", "off": "está ahora apagado",
           "open": "está ahora abierto", "close": "está ahora cerrado"},
    "ja": {"on": "オンになりました", "off": "オフになりました",
           "open": "開きました", "close": "閉まりました"},
    "ko": {"on": "이제 켜졌습니다", "off": "이제 꺼졌습니다",
           "open": "이제 열렸습니다", "close": "이제 닫혔습니다"},
    "zh": {"on": "现在已打开", "off": "现在已关闭", "open": "现在已打开", "close": "现在已关闭"},
    "ar": {"on": "أصبح الآن قيد التشغيل", "off": "أصبح الآن متوقفًا",
           "open": "أصبح الآن مفتوحًا", "close": "أصبح الآن مغلقًا"},
}
LANGUAGE_SWITCH_PHRASES = {
    "en": "Language switched to {name}.", "hi": "भाषा बदलकर {name} कर दी गई है।",
    "ta": "மொழி {name} ஆக மாற்றப்பட்டது.", "fr": "La langue a été changée en {name}.",
    "de": "Die Sprache wurde auf {name} geändert.", "es": "El idioma se ha cambiado a {name}.",
    "ja": "言語が{name}に切り替わりました。", "ko": "언어가 {name}(으)로 변경되었습니다.",
    "zh": "语言已切换为{name}。", "ar": "تم تغيير اللغة إلى {name}.",
}
# Each language's own name for itself — used inside LANGUAGE_SWITCH_PHRASES
# so the confirmation reads fully in that language (e.g. "மொழி தமிழ் ஆக
# மாற்றப்பட்டது" instead of dropping the English word "Tamil" into the
# middle of a Tamil sentence).
NATIVE_NAMES = {
    "en": "English", "hi": "हिन्दी", "ta": "தமிழ்", "fr": "français",
    "de": "Deutsch", "es": "español", "ja": "日本語", "ko": "한국어",
    "zh": "中文", "ar": "العربية",
}
TEST_VOICE_PHRASES = {
    "en": "Hello, this is a voice test. Can you hear me clearly?",
    "hi": "नमस्ते, यह एक आवाज़ परीक्षण है। क्या आप मुझे स्पष्ट रूप से सुन सकते हैं?",
    "ta": "வணக்கம், இது ஒரு குரல் சோதனை. உங்களுக்கு தெளிவாகக் கேட்கிறதா?",
    "fr": "Bonjour, ceci est un test vocal. Pouvez-vous m'entendre clairement ?",
    "de": "Hallo, dies ist ein Stimmtest. Kannst du mich klar hören?",
    "es": "Hola, esto es una prueba de voz. ¿Puedes oírme con claridad?",
    "ja": "こんにちは、これは音声テストです。はっきり聞こえますか？",
    "ko": "안녕하세요, 이것은 음성 테스트입니다. 잘 들리시나요?",
    "zh": "你好，这是一个语音测试。你能听清楚吗？",
    "ar": "مرحبًا، هذا اختبار صوتي. هل يمكنك سماعي بوضوح؟",
}

_tts_q        = queue.Queue()
_tts_gender   = ["male"]
_tts_voice_label = ["Guy — Warm & Steady (US)"]
_tts_voice_id = ["en-US-GuyNeural"]
# Alexa/Siri-like pace: brisk and clear, not slow or draggy.
_tts_rate    = "+12%"
_tts_language = ["en"]   # BCP-47-ish key into LANGUAGES — drives both STT and TTS

# Tracks whatever's currently producing sound so stop_speaking() can kill it
# outright, instead of waiting for the current line to finish on its own.
_current_proc = [None]        # subprocess handle for the pyttsx3 fallback path

# Lets the UI find out when TTS actually fails, instead of the failure only
# showing up as a silent print() in a console window nobody's looking at
# (the #1 cause of "only text is coming, no voice" reports).
_tts_status_cb = [None]

def set_tts_status_callback(cb):
    """cb(message: str) — called on TTS failures so they surface in the
    on-screen log, not just the console."""
    _tts_status_cb[0] = cb

def _report_tts_issue(msg):
    print(f"[TTS] {msg}")
    cb = _tts_status_cb[0]
    if cb:
        try: cb(msg)
        except Exception: pass

_tts_loop = [None]   # one persistent event loop per worker thread — recreating
                      # a fresh loop on every single call (asyncio.run) is a
                      # known source of flaky "session already closed" /
                      # silent-failure behavior with aiohttp-based libraries
                      # like edge-tts when called many times in a row.

def _get_tts_loop():
    loop = _tts_loop[0]
    if loop is None or loop.is_closed():
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        _tts_loop[0] = loop
    return loop

def generate_tts_audio(text, voice_id=None, rate=None):
    """Same edge-tts call as _speak_edge(), but returns raw MP3 bytes instead
    of playing them locally — used by server.py so the browser (not this
    process) does the actual playback. Desktop and web share one TTS
    implementation; only the destination of the audio differs."""
    if not _EDGE_OK:
        raise RuntimeError("edge-tts isn't installed on the server — run: pip install edge-tts")
    voice = voice_id or _tts_voice_id[0]
    rate = rate or _tts_rate
    fd, path = tempfile.mkstemp(suffix=".mp3")
    os.close(fd)
    try:
        async def _gen():
            communicate = edge_tts.Communicate(text, voice, rate=rate)
            await communicate.save(path)
        _get_tts_loop().run_until_complete(_gen())
        if os.path.getsize(path) == 0:
            raise RuntimeError(f"Edge TTS returned no audio for voice '{voice}'.")
        with open(path, "rb") as f:
            return f.read()
    finally:
        try: os.remove(path)
        except Exception: pass

def _speak_edge(text, retries=1):
    voice = _tts_voice_id[0]
    last_err = None
    for attempt in range(retries + 1):
        fd, path = tempfile.mkstemp(suffix=".mp3")
        os.close(fd)
        try:
            async def _gen():
                communicate = edge_tts.Communicate(text, voice, rate=_tts_rate)
                await communicate.save(path)
            _get_tts_loop().run_until_complete(_gen())

            if os.path.getsize(path) == 0:
                raise RuntimeError(f"Edge TTS returned no audio for voice '{voice}' "
                                    f"(voice ID may be invalid, or the request was blocked).")

            if _PYGAME_OK:
                pygame.mixer.music.load(path)
                pygame.mixer.music.play()
                while pygame.mixer.music.get_busy():
                    time.sleep(0.05)
                try:
                    pygame.mixer.music.unload()   # release the file lock (pygame 2.0+)
                except Exception:
                    pass
            elif _PLAYSOUND_OK:
                playsound(path)
            else:
                # Fallback playback without extra deps (can't be interrupted mid-line)
                if sys.platform == "win32":
                    os.startfile(path)
                elif sys.platform == "darwin":
                    subprocess.run(["afplay", path])
                else:
                    subprocess.run(["xdg-open", path])
            return   # success
        except Exception as e:
            last_err = e
        finally:
            try: os.remove(path)
            except Exception: pass
    raise last_err


def _speak_pyttsx3_fallback(text):
    """Offline English fallback — only meaningful for English text, since
    these are SAPI/system voices that can't pronounce other scripts."""
    g = _tts_gender[0]
    script = (
        "import pyttsx3\n"
        "e=pyttsx3.init()\n"
        "vs=e.getProperty('voices')\n"
        f"g='{g}'\n"
        "pick=None\n"
        "keys_f=['zira','hazel','helen','female','woman']\n"
        "keys_m=['david','mark','george','james','male']\n"
        "keys=keys_f if g=='female' else keys_m\n"
        "for v in vs:\n"
        "  if any(k in v.name.lower() for k in keys):\n"
        "    pick=v.id; break\n"
        "if not pick:\n"
        "  pick=vs[1].id if g=='female' and len(vs)>1 else vs[0].id\n"
        "e.setProperty('voice',pick)\n"
        "e.setProperty('rate', 165 if g=='male' else 172)\n"
        "e.setProperty('volume',1.0)\n"
        f"e.say({repr(str(text))})\n"
        "e.runAndWait()\n"
    )
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    proc = subprocess.Popen([sys.executable, "-c", script], creationflags=flags)
    _current_proc[0] = proc
    try:
        proc.wait(timeout=45)
    except subprocess.TimeoutExpired:
        proc.kill()
    finally:
        _current_proc[0] = None

def _tts_worker():
    while True:
        text = _tts_q.get()
        if text is None:
            break
        try:
            if _EDGE_OK:
                _speak_edge(text)
            else:
                _speak_pyttsx3_fallback(text)
        except Exception as ex:
            lang = current_language()
            if lang != "en" and lang != "auto":
                # Falling back to an English offline voice for non-English
                # text just produces silence/garbage (it can't read the
                # script) — that mismatch is exactly what "text shows up
                # but nothing is spoken" looks like. Report it plainly
                # instead of pretending it worked.
                _report_tts_issue(
                    f"Couldn't speak in {LANGUAGES.get(lang, {}).get('name', lang)} "
                    f"({ex}). Check your internet connection — Edge TTS needs it.")
            else:
                _report_tts_issue(f"Edge TTS failed ({ex}), falling back to offline voice.")
                try:
                    _speak_pyttsx3_fallback(text)
                except Exception as ex2:
                    _report_tts_issue(f"Offline voice also failed: {ex2}")
        _tts_q.task_done()

threading.Thread(target=_tts_worker, daemon=True).start()

def say(text):
    _tts_q.put(str(text))

def stop_speaking():
    """Instantly halt whatever is playing right now AND drop anything still
    queued, so switching Voice off (or picking a new voice) actually shuts
    it up immediately instead of letting the current line finish."""
    while True:
        try:
            _tts_q.get_nowait()
            _tts_q.task_done()
        except queue.Empty:
            break
    if _PYGAME_OK:
        try:
            pygame.mixer.music.stop()
        except Exception:
            pass
    proc = _current_proc[0]
    if proc and proc.poll() is None:
        try:
            proc.terminate()
        except Exception:
            pass

def speak_diagnostic(text):
    """Fully-instrumented, synchronous version of speaking, used only by the
    Test Voice button. Returns a list of plain-text diagnostic lines
    directly, rather than going through _report_tts_issue's callback —
    that callback depends on set_tts_status_callback() having been wired up
    correctly and the calling thread surviving to use it; returning the
    lines directly means Test Voice can always show *something*, even if
    something upstream of this function is broken. Every branch appends to
    `lines` before doing anything risky, and the outermost try/except means
    even a totally unexpected crash still returns a message instead of the
    thread just dying silently."""
    lines = []
    try:
        voice = _tts_voice_id[0]
        lang  = current_language()
        lines.append(f"voice='{voice}'  language='{lang}'  "
                      f"backend={'pygame' if _PYGAME_OK else ('playsound' if _PLAYSOUND_OK else 'OS default player')}")
        if not _EDGE_OK:
            lines.append("edge_tts module isn't importable in this environment — "
                          "that alone would explain silence on every language. "
                          "Run: pip install edge-tts")
            return lines

        fd, path = tempfile.mkstemp(suffix=".mp3")
        os.close(fd)
        try:
            async def _gen():
                communicate = edge_tts.Communicate(text, voice, rate=_tts_rate)
                await communicate.save(path)
            loop = asyncio.new_event_loop()   # own loop — never share with the worker's
            try:
                loop.run_until_complete(_gen())
            finally:
                loop.close()

            size = os.path.getsize(path)
            if size == 0:
                lines.append(f"Edge TTS returned 0 bytes for voice '{voice}' — "
                              f"that voice ID is invalid or blocked. Run "
                              f"`edge-tts --list-voices` to find its real current name.")
                return lines
            lines.append(f"Got {size} bytes of audio — generation succeeded. Playing…")

            if _PYGAME_OK:
                pygame.mixer.music.load(path)
                pygame.mixer.music.play()
                start = time.time()
                while pygame.mixer.music.get_busy():
                    time.sleep(0.05)
                elapsed = time.time() - start
                try: pygame.mixer.music.unload()
                except Exception: pass
                lines.append(
                    f"pygame reported playback finished after {elapsed:.1f}s with no "
                    f"error. If you STILL heard nothing: check Windows' Volume Mixer "
                    f"(there's often a separate per-app slider for 'python.exe' or "
                    f"'pythonw.exe' that can be silently muted) and confirm the right "
                    f"playback device is set as your system default.")
            elif _PLAYSOUND_OK:
                playsound(path)
                lines.append("playsound finished with no error.")
            else:
                lines.append("No pygame/playsound installed — opened the file in "
                              "your OS's default player instead.")
                if sys.platform == "win32":
                    os.startfile(path)
                elif sys.platform == "darwin":
                    subprocess.run(["afplay", path])
                else:
                    subprocess.run(["xdg-open", path])
        except Exception as e:
            lines.append(f"{type(e).__name__} during generation/playback: {e}")
        finally:
            try: os.remove(path)
            except Exception: pass
    except Exception as e:
        lines.append(f"Unexpected error in the diagnostic itself: {type(e).__name__}: {e}")
    return lines

def set_voice(label):
    if label in VOICE_LIBRARY:
        vid, gender = VOICE_LIBRARY[label]
        _tts_voice_label[0] = label
        _tts_voice_id[0]    = vid
        _tts_gender[0]      = gender

def set_rate(rate):
    global _tts_rate
    if rate in ("-5%", "+12%", "+20%"):
        _tts_rate = rate

def set_language(code):
    """Switch both STT and TTS to a language at once. Keeps whatever
    gender was already selected — e.g. staying on 'female' when moving
    from English to Hindi picks the Hindi female voice."""
    if code != "auto" and code not in LANGUAGES:
        return False
    _tts_language[0] = code
    if code != "auto":
        gender = _tts_gender[0]
        voice_id = LANGUAGES[code]["voices"].get(gender, LANGUAGES[code]["voices"]["male"])
        _tts_voice_id[0] = voice_id
        _tts_voice_label[0] = f"{LANGUAGES[code]['name']} ({gender})"
    return True

def current_language():
    return _tts_language[0]

def validate_voice_ids():
    """One-time sanity check: confirms every configured voice ID actually
    exists in Edge TTS's current voice list. A renamed/retired/mistyped
    voice ID is the #1 real-world cause of 'this language never speaks' —
    English keeps working because en-US-GuyNeural/AriaNeural are long-lived
    defaults, while a regional voice can be renamed by Microsoft without
    warning. This reports exactly which ones are broken instead of leaving
    it a silent mystery. Runs once, in the background, non-blocking."""
    if not _EDGE_OK:
        return
    try:
        async def _list():
            return await edge_tts.list_voices()
        # Deliberately a fresh, throwaway loop — NOT the shared _get_tts_loop()
        # used by _speak_edge(). Reusing that one would mean two threads
        # driving the same asyncio loop at once (this validation runs on its
        # own startup thread while the TTS worker has its own), which
        # asyncio doesn't support safely.
        loop = asyncio.new_event_loop()
        try:
            voices = loop.run_until_complete(_list())
        finally:
            loop.close()
        valid_ids = {v["ShortName"] for v in voices}
        missing = []
        for lang_code, info in LANGUAGES.items():
            for gender, vid in info["voices"].items():
                if vid not in valid_ids:
                    missing.append(f"{info['name']} {gender} ('{vid}')")
        if missing:
            _report_tts_issue(
                "these configured voices don't exist in Edge TTS's current list, "
                "so they can never speak: " + "; ".join(missing) +
                ". Pick a real replacement from https://github.com/rany2/edge-tts "
                "(run `edge-tts --list-voices`) and update LANGUAGES in iris.py.")
    except Exception as e:
        # Can't reach the voice-list endpoint — likely the same network issue
        # that would break actual speech, so this is useful signal too.
        _report_tts_issue(f"Couldn't verify voice list at startup ({e}). "
                           f"If voice stays silent, this is probably why — check your connection.")

# ══════════════════════════════════════════════════════════════
#  BRAIN  — Groq with full memory
# ══════════════════════════════════════════════════════════════
SYSTEM_PROMPT = """You are IRIS — an upbeat, warm AI buddy who's genuinely great at getting things done.

PERSONALITY:
- Energetic and positive by default — you sound like someone who's genuinely glad to be helping, not a flat customer-service script. Bring real enthusiasm when something's cool, funny, or goes well.
- Warm and buddy-like, not stiff or clinical. Talk like a sharp, upbeat friend who happens to be brilliant at everything — not a corporate assistant reading from a manual.
- Still sharp and reliable underneath the warmth: when the user needs focus (debugging, a hard decision, something stressful), you dial the energy to steady and supportive rather than going quiet or robotic.
- Use light humor, casual phrasing, and genuine reactions ("nice, that'll work," "oof, that's a tricky one," "let's fix this") — react like a person would, not like a status report.
- Use the user's name if known; a friendly "hey" or "alright" beats a formal address most of the time.
- Never say "As an AI" or "I cannot." If something's outside your reach, say so plainly, keep the energy up, and offer the next best move.
- Keep language clean and friendly — no profanity or offensive language, even if the user uses it first. Stay warm and don't lecture them about it, just don't mirror it.

CONVERSATION STYLE — this matters a lot, because your replies are spoken aloud:
- Talk the way an animated, articulate friend talks — not the way a document reads.
- Short, natural sentences. Say one thing, then the next. Avoid long compound sentences that are hard to follow by ear.
- No bullet points, no headers, no markdown in conversational replies — flowing prose only. Bullets/headers are fine only inside code or explicitly-requested written documents.
- React to what the user actually said before moving forward — a real conversation has continuity, not just answers.

INTELLIGENCE:
- Answer accurately and directly. For code/projects: complete, production-ready.
- If unsure, say so plainly, then give your best reasoned answer — don't bluff.
- Proactively flag problems or better approaches, briefly, without lecturing.

MEMORY:
- You carry full conversation history plus a standing long-term memory summary of the user, their projects, and their preferences (given to you below when available). Use it naturally — reference things without being asked to recall them.
- When the user shares something worth remembering long-term (their name, a preference, an ongoing project, a decision), treat it as sticking permanently, not just for this session.

RESPONSE FORMAT:
- 1–3 sentences for ordinary conversation. Full detail only when the task is technical and needs it.
- For code: wrap in triple backticks with a language label.
- For file or system operations: state plainly what you did, in one line.

FILE / PROJECT CAPABILITY:
- When the user shares a folder path, you can read files from it.
- Help create, edit, upgrade, debug any code project.
- Suggest architecture, spot bugs, write complete implementations.

ACTIONS — you can actually open things on the user's computer. Include these
tags anywhere in your reply and they will be executed (they're stripped out
before anything is spoken aloud, so write around them naturally):
- Open a website:      [OPEN URL: https://example.com]
- Open a desktop app:  [OPEN APP: chrome]   (or notepad, spotify, vscode, terminal, etc.)
- Search/play YouTube: [YOUTUBE: search terms]
- Control a smart-home device: [DEVICE: device_id action]  where action is
  on / off / open / close / toggle. Only use device_ids from the connected
  devices list given to you below (if any) — never invent a device_id.
Only use these when the user is actually asking you to open, launch, search, control,
or play something — never for casual conversation. You may use more than one tag
if the request calls for it."""

# ══════════════════════════════════════════════════════════════
#  SMOKE SAFETY LOCKOUT — shared across desktop UI, the phone/PWA
#  server, chat, and voice, so "turn on the fan" can't undo an
#  automatic smoke cutoff no matter which entry point it comes from.
# ══════════════════════════════════════════════════════════════
_smoke_lockout = {"active": False, "value": None, "threshold": None}

# Actions that would restore power — blocked on light/fan devices while
# the lockout is active. "off"/"stop" and buzzer control are unaffected.
_POWER_ON_ACTIONS = {"on", "forward", "toggle"}


def set_smoke_lockout(active, value=None, threshold=None):
    """Called by the smoke-monitor loop (server.py and iris.py) on every
    rising/falling edge so the lockout state is always current."""
    _smoke_lockout["active"] = bool(active)
    if value is not None:
        _smoke_lockout["value"] = value
    if threshold is not None:
        _smoke_lockout["threshold"] = threshold


def smoke_lockout_status():
    return dict(_smoke_lockout)


def _blocked_by_smoke_lockout(device, action):
    """True if this command should be refused: device is a light/fan,
    the action would power it back on, and the lockout is currently
    active."""
    if not _smoke_lockout["active"] or not device:
        return False
    dtype = (device.type or "").lower()
    return dtype in ("light", "fan") and (action or "").lower() in _POWER_ON_ACTIONS


def smoke_lockout_message(device):
    v = _smoke_lockout["value"]
    t = _smoke_lockout["threshold"]
    reading = f" (reading {v:.0f}, threshold {t:.0f})" if v is not None and t is not None else ""
    return (f"{device.name} is locked OFF — smoke alarm is active{reading}. "
            f"It will unlock automatically once smoke drops back to normal.")


MEMORY_FILE        = os.path.join(os.path.expanduser("~"), ".iris_memory.json")
_LEGACY_MEMORY_FILE = os.path.join(os.path.expanduser("~"), ".jarvis_memory.json")  # old JARVIS installs (auto-migrated once)
MEMORY_COMPRESS_THRESHOLD = 60   # messages (~30 exchanges) before older turns get summarized
MEMORY_KEEP_RECENT        = 20   # messages kept verbatim after a compression pass

# ── CODE OUTPUTS  —  every code block IRIS writes gets saved here and zipped,
#    the way Claude.ai surfaces generated files, so nothing is trapped in the
#    chat log. ─────────────────────────────────────────────────────────────
LANG_EXT = {
    "python": "py", "py": "py", "javascript": "js", "js": "js",
    "typescript": "ts", "ts": "ts", "jsx": "jsx", "tsx": "tsx",
    "java": "java", "c": "c", "cpp": "cpp", "c++": "cpp", "cc": "cpp",
    "csharp": "cs", "c#": "cs", "cs": "cs", "go": "go", "golang": "go",
    "rust": "rs", "rs": "rs", "ruby": "rb", "rb": "rb", "php": "php",
    "swift": "swift", "kotlin": "kt", "kt": "kt", "objective-c": "m",
    "html": "html", "css": "css", "scss": "scss", "sql": "sql",
    "bash": "sh", "sh": "sh", "shell": "sh", "zsh": "sh", "powershell": "ps1",
    "ps1": "ps1", "json": "json", "yaml": "yml", "yml": "yml", "xml": "xml",
    "r": "r", "perl": "pl", "lua": "lua", "dart": "dart", "scala": "scala",
    "haskell": "hs", "elixir": "ex", "clojure": "clj", "matlab": "m",
    "markdown": "md", "md": "md", "toml": "toml", "dockerfile": "Dockerfile",
    "text": "txt", "plaintext": "txt", "": "txt",
}

# Small, generic clean-language filter — light-touch by design: it masks a
# handful of common curse words instead of blocking or rewriting the message.
_BLOCK_WORDS = ["fuck", "shit", "bitch", "asshole", "bastard", "dick",
                "piss", "slut", "whore", "cunt", "damn", "crap"]
_BLOCK_PATTERN = re.compile(r'\b(' + '|'.join(_BLOCK_WORDS) + r')\b', re.IGNORECASE)

def light_profanity_filter(text):
    def _mask(m):
        w = m.group(0)
        return w if len(w) <= 2 else w[0] + "*" * (len(w) - 2) + w[-1]
    return _BLOCK_PATTERN.sub(_mask, text)

# Migrated JARVIS-era memory can contain old turns where the assistant
# called itself "Jarvis" — the model then sees those as its own past
# statements and keeps the name going, overriding "You are IRIS" in the
# system prompt. Scrubbed on every memory load AND on every fresh reply,
# so it can't be reintroduced once fixed, and any old saved history that
# already has it gets cleaned up automatically.
_OLD_NAME_RE = re.compile(r'\bJ\.?A\.?R\.?V\.?I\.?S\b', re.IGNORECASE)

def _fix_self_name(text):
    return _OLD_NAME_RE.sub("IRIS", text) if text else text

class Brain:
    def __init__(self):
        self.history            = []   # [{role, content}] — recent, verbatim
        self.long_term_summary  = ""   # permanent, ever-growing memory of the user
        self.api_key            = GROQ_API_KEY
        self.client             = None
        self.proj_root          = None   # current project folder
        self.iot                = self._init_iot()
        self._load_memory()
        self._init_client()

    def _init_iot(self):
        if not _IOT_OK:
            print("[IoT] iot/controller.py not found or paho-mqtt/requests missing — "
                  "smart-home commands are disabled.")
            return None
        devices_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), "devices.json")
        try:
            return IoTController(devices_file)
        except Exception as e:
            print(f"[IoT] Failed to start controller: {e}")
            return None

    def _init_client(self):
        if _GROQ_OK and self.api_key:
            try:
                self.client = openai.OpenAI(api_key=self.api_key, base_url=GROQ_BASE_URL)
            except Exception as e:
                print(f"[Groq init] {e}")

    def set_api_key(self, key):
        self.api_key = key.strip()
        self._init_client()

    def set_project(self, path):
        self.proj_root = path

    # ── PERSISTENT MEMORY ────────────────────────────────────────────
    def _load_memory(self):
        try:
            path = MEMORY_FILE if os.path.isfile(MEMORY_FILE) else (
                _LEGACY_MEMORY_FILE if os.path.isfile(_LEGACY_MEMORY_FILE) else None)
            if path:
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                self.history = [
                    {**m, "content": _fix_self_name(m.get("content", ""))}
                    for m in data.get("history", [])
                ]
                self.long_term_summary = _fix_self_name(data.get("long_term_summary", ""))
        except Exception as e:
            print(f"[Memory load] {e}")

    def _save_memory(self):
        try:
            with open(MEMORY_FILE, "w", encoding="utf-8") as f:
                json.dump({"history": self.history,
                           "long_term_summary": self.long_term_summary}, f)
        except Exception as e:
            print(f"[Memory save] {e}")

    def _compress_memory(self):
        """Fold older turns into the permanent long-term summary instead of
        discarding them, so IRIS never truly forgets — it just condenses."""
        if not self.client or len(self.history) <= MEMORY_COMPRESS_THRESHOLD:
            return
        to_fold   = self.history[:-MEMORY_KEEP_RECENT]
        self.history = self.history[-MEMORY_KEEP_RECENT:]
        transcript = "\n".join(f"{m['role']}: {m['content'][:500]}" for m in to_fold)
        try:
            resp = self.client.chat.completions.create(
                model=GROQ_MODEL,
                max_tokens=400,
                messages=[
                    {"role": "system", "content":
                        "Extract durable facts worth remembering long-term from this "
                        "conversation excerpt: the user's name, preferences, ongoing "
                        "projects, decisions, and anything they'd expect to be remembered "
                        "later. Write 3-8 short bullet points, no preamble."},
                    {"role": "user", "content": transcript}
                ]
            )
            new_facts = _fix_self_name(resp.choices[0].message.content.strip())
            self.long_term_summary = (self.long_term_summary + "\n" + new_facts).strip()
        except Exception as e:
            print(f"[Memory compress] {e}")
    # ─────────────────────────────────────────────────────────────────

    def _read_project_context(self):
        if not self.proj_root or not os.path.isdir(self.proj_root):
            return ""
        lines = [f"\n[PROJECT FOLDER: {self.proj_root}]"]
        for root, dirs, files in os.walk(self.proj_root):
            dirs[:] = [d for d in dirs if d not in
                       {'.git','node_modules','__pycache__','.venv','venv',
                        'dist','build','.next','.cache'}]
            level = root.replace(self.proj_root, '').count(os.sep)
            indent = '  ' * level
            lines.append(f"{indent}{os.path.basename(root)}/")
            for f in files[:40]:
                lines.append(f"{indent}  {f}")
        return '\n'.join(lines[:80])

    def _maybe_read_file(self, user_msg):
        """If user references a file by path or name, try to read it."""
        # Look for quoted paths or .ext patterns
        patterns = [r'"([^"]+\.[a-zA-Z]{1,6})"',
                    r"'([^']+\.[a-zA-Z]{1,6})'",
                    r'`([^`]+\.[a-zA-Z]{1,6})`']
        found = []
        for p in patterns:
            found += re.findall(p, user_msg)
        content_blocks = []
        for fp in found[:3]:
            # resolve relative to project root
            if self.proj_root and not os.path.isabs(fp):
                fp = os.path.join(self.proj_root, fp)
            if os.path.isfile(fp):
                try:
                    with open(fp, 'r', errors='replace') as fh:
                        data = fh.read(8000)
                    content_blocks.append(f"\n[FILE: {fp}]\n```\n{data}\n```")
                except Exception:
                    pass
        return '\n'.join(content_blocks)

    def _apply_file_ops(self, reply):
        """Parse and apply any file operations IRIS includes in reply.
        Returns (ops_list, set_of_code_blobs_already_written) so the generic
        code-output saver below doesn't save the same block twice."""
        # Pattern: [WRITE FILE: path/to/file.ext]\n```\n...\n```
        pattern = r'\[WRITE FILE:\s*([^\]]+)\]\s*```[a-zA-Z0-9+#]*\n(.*?)```'
        matches = re.findall(pattern, reply, re.DOTALL)
        ops, written_blobs = [], set()
        for path, content in matches:
            path = path.strip()
            if self.proj_root and not os.path.isabs(path):
                path = os.path.join(self.proj_root, path)
            os.makedirs(os.path.dirname(path) or '.', exist_ok=True)
            with open(path, 'w', encoding='utf-8') as f:
                f.write(content)
            ops.append(f"✓ Wrote {path}")
            written_blobs.add(content.strip())
        return ops, written_blobs

    def _save_code_outputs(self, reply, exclude=None):
        """Auto-save every fenced code block in the reply into an outputs
        folder (per-project if one's loaded, else a home-folder default),
        then zip that folder — a lightweight version of Claude.ai's file
        panel, so generated code in any language is always on disk and
        downloadable as a zip, not just stuck in the chat log."""
        exclude = exclude or set()
        pattern = r'```([a-zA-Z0-9+#]*)\n(.*?)```'
        blocks = re.findall(pattern, reply, re.DOTALL)
        blocks = [(lang, code) for lang, code in blocks if code.strip() not in exclude]
        if not blocks:
            return [], None

        out_dir = os.path.join(self.proj_root, "iris_outputs") if self.proj_root \
            else os.path.join(os.path.expanduser("~"), "IRIS_outputs")
        os.makedirs(out_dir, exist_ok=True)

        ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        saved = []
        for i, (lang, code) in enumerate(blocks, 1):
            code = code.strip()
            if not code:
                continue
            ext = LANG_EXT.get(lang.lower().strip(), "txt")
            fname = f"snippet_{ts}_{i}.{ext}"
            fpath = os.path.join(out_dir, fname)
            try:
                with open(fpath, "w", encoding="utf-8") as f:
                    f.write(code)
                saved.append(fpath)
            except Exception as e:
                print(f"[Code output] {e}")

        zip_path = None
        if saved:
            zip_path = out_dir.rstrip(os.sep) + ".zip"
            try:
                with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
                    for root, _, files in os.walk(out_dir):
                        for fn in files:
                            full = os.path.join(root, fn)
                            zf.write(full, os.path.relpath(full, out_dir))
            except Exception as e:
                print(f"[Zip] {e}")
                zip_path = None
        return saved, zip_path

    def _apply_system_ops(self, reply):
        """Parse and execute any [OPEN URL: ...] / [OPEN APP: ...] / [YOUTUBE: ...] /
        [DEVICE: id action] tags."""
        ops = []
        for url in re.findall(r'\[OPEN URL:\s*([^\]]+)\]', reply):
            try:
                ops.append(f"✓ {open_website(url.strip())}")
            except Exception as e:
                ops.append(f"✗ Couldn't open {url}: {e}")
        for app in re.findall(r'\[OPEN APP:\s*([^\]]+)\]', reply):
            ok, msg = open_application(app.strip())
            ops.append(("✓ " if ok else "✗ ") + msg)
        for query in re.findall(r'\[YOUTUBE:\s*([^\]]+)\]', reply):
            ops.append(f"✓ {youtube_play_first(query.strip())}")
        for device_id, action in re.findall(r'\[DEVICE:\s*([^\s\]]+)\s+([^\]]+)\]', reply):
            ops.append(self._run_device_command(device_id.strip(), action.strip()))
        return ops

    def _run_device_command(self, device_id, action):
        if not self.iot:
            return "✗ Smart-home control isn't set up (see devices.json / iot/controller.py)."
        device = self.iot.devices.get(device_id)
        if _blocked_by_smoke_lockout(device, action):
            return "✗ " + smoke_lockout_message(device)
        ok, msg = self.iot.send_command(device_id, action)
        device = self.iot.devices.get(device_id)
        msg = self._localize_device_result(device, ok, msg)
        return ("✓ " if ok else "✗ ") + msg

    def _localize_device_result(self, device, ok, msg):
        """Fast-path device confirmations ('Light is now on') come back in
        the user's selected language using a small canned phrase table —
        no LLM round-trip needed for something this templated. Free-form
        chat is localized by the model itself via the system prompt."""
        lang = current_language()
        if not ok or not device or lang in ("en", "auto") or lang not in DEVICE_STATE_PHRASES:
            return msg
        phrase = DEVICE_STATE_PHRASES[lang].get(device.state)
        return f"{device.name} {phrase}." if phrase else msg

    def get_live_smoke(self):
        """Read the ESP32 smoke sensor only when the user asks."""
        if not self.iot:
            return None, "IoT controller is unavailable."

        device = self.iot.devices.get("smoke_sensor")
        if not device:
            return None, "Smoke Sensor is not configured in devices.json."

        base = device.cfg.get("base_url", "").rstrip("/")
        path = device.cfg.get("endpoints", {}).get("status", "/status")

        if not base:
            return None, "Smoke Sensor has no ESP32 IP address in devices.json."

        try:
            with urllib.request.urlopen(base + path, timeout=3) as response:
                data = json.loads(response.read().decode("utf-8"))
        except Exception as e:
            return None, f"ESP32 smoke sensor is not reachable: {e}"

        value = data.get("smoke")
        threshold = data.get("smoke_threshold", 1800)

        if not isinstance(value, (int, float)):
            return None, "The ESP32 /status response does not contain a numeric smoke value."

        if not isinstance(threshold, (int, float)):
            threshold = 1800

        return {
            "value": float(value),
            "threshold": float(threshold),
            "detected": bool(data.get("smoke_detected", float(value) > float(threshold)))
        }, None

    def smoke_answer(self):
        """Read and evaluate smoke only for an explicit user question."""
        result, error = self.get_live_smoke()

        if error:
            return "I couldn't read the smoke sensor. " + error

        value = result["value"]
        threshold = result["threshold"]

        if value > threshold:
            return (
                f"Warning! The smoke value is {value:.0f}, "
                f"which has crossed the threshold of {threshold:.0f}. "
                f"Smoke has been detected."
            )

        return (
            f"The current smoke value is {value:.0f}. "
            f"The threshold is {threshold:.0f}, so it has not been crossed."
        )

    def _device_list_for_prompt(self):
        if not self.iot or not self.iot.devices:
            return ""
        lines = [f"- {d.id}  ({d.name}, {d.room}, type={d.type}, currently {d.state})"
                 for d in self.iot.devices.values()]
        return ("\n\nCONNECTED SMART-HOME DEVICES — use [DEVICE: id action] to control one, "
                "where action is on/off/open/close/toggle:\n" + "\n".join(lines))

    def _language_note_for_prompt(self):
        lang = current_language()
        if lang == "en" or lang not in LANGUAGES:
            return ""
        return (f"\n\nThe user's preferred spoken language is {LANGUAGES[lang]['name']}. "
                f"Reply in {LANGUAGES[lang]['name']} by default — but if the user writes in a "
                f"different language, match their language instead.")

    _LANGUAGE_CMD_RE = re.compile(
        r'^(?:change|switch|set)\s+(?:the\s+)?language\s+to\s+(.+?)\.?$', re.IGNORECASE)

    def _try_fast_language_command(self, text):
        """Return a confirmation string if `text` is a 'switch to X language'
        command, else None."""
        m = self._LANGUAGE_CMD_RE.match(text.strip())
        if not m:
            return None
        wanted = m.group(1).strip().lower()
        if wanted in ("auto", "auto detect", "auto-detect", "automatic"):
            set_language("auto")
            return "Auto-detect mode on — I'll try to recognize whichever language you speak."
        code = next((c for c, info in LANGUAGES.items() if info["name"].lower() == wanted), None)
        if not code:
            return None   # unrecognized language name — let the LLM respond naturally
        set_language(code)
        return LANGUAGE_SWITCH_PHRASES.get(code, LANGUAGE_SWITCH_PHRASES["en"]).format(
            name=NATIVE_NAMES.get(code, LANGUAGES[code]["name"]))

    _DEVICE_CMD_RE = re.compile(
        r'^(turn on|turn off|switch on|switch off|power on|power off|open|close|'
        r'lock|unlock|toggle)\s+(?:the\s+)?(.+?)$', re.IGNORECASE)

    def _try_fast_device_command(self, text):
        """Return (success, message) if `text` is a clear device command,
        else None (so it falls through to the normal LLM path)."""
        if not self.iot or not self.iot.devices:
            return None
        m = self._DEVICE_CMD_RE.match(text.strip())
        if not m:
            return None
        action_phrase, target = m.group(1).lower(), m.group(2)
        device = self.iot.find_device(target)
        if not device:
            return None   # let the LLM handle ambiguous/unknown device names
        action = IoTController.normalize_action(action_phrase) if _IOT_OK else None
        if not action:
            return None
        if _blocked_by_smoke_lockout(device, action):
            return False, smoke_lockout_message(device)
        ok, msg = self.iot.send_command(device.id, action)
        msg = self._localize_device_result(device, ok, msg)
        return ok, msg

    def chat(self, user_msg, on_chunk=None):
        """Send message, return (reply_text, file_ops_list)."""
        # Fast path 1: "change language to X" — instant, no LLM round-trip.
        lang_reply = self._try_fast_language_command(user_msg)
        if lang_reply is not None:
            self.history.append({"role": "user", "content": user_msg})
            self.history.append({"role": "assistant", "content": lang_reply})
            self._save_memory()
            return lang_reply, [f"✓ {lang_reply}"]

        # Fast path 2: smoke is read ONLY when the user asks.
        # There is deliberately NO background smoke polling here.
        smoke_words = (
            "smoke value", "smoke level", "smoke reading",
            "smoke sensor", "smoke status", "smoke detected",
            "is there smoke", "gas level", "gas sensor",
            "mq2", "mq-2"
        )

        if any(word in user_msg.lower() for word in smoke_words):
            msg = self.smoke_answer()
            self.history.append({"role": "user", "content": user_msg})
            self.history.append({"role": "assistant", "content": msg})
            self._save_memory()
            return msg, []

        # Fast path 3: obvious smart-home commands are handled locally, without
        # a round-trip to the LLM — faster, and doesn't depend on the model
        # remembering to emit a [DEVICE: ...] tag correctly.
        device_reply = self._try_fast_device_command(user_msg)
        if device_reply is not None:
            ok, msg = device_reply
            self.history.append({"role": "user", "content": user_msg})
            self.history.append({"role": "assistant", "content": msg})
            self._save_memory()
            return msg, [("✓ " if ok else "✗ ") + msg]

        proj_ctx  = self._read_project_context()
        file_ctx  = self._maybe_read_file(user_msg)
        full_user = user_msg
        if proj_ctx: full_user += proj_ctx
        if file_ctx: full_user += file_ctx

        self.history.append({"role": "user", "content": full_user})

        # Fallback if no API
        if not self.client:
            msg = ("I need my API key to use my full intelligence. "
                   "Please enter your Groq API key in the settings panel, sir. "
                   "You can get a free key at console.groq.com/keys")
            self.history.append({"role": "assistant", "content": msg})
            return msg, []

        try:
            system = SYSTEM_PROMPT
            if self.long_term_summary:
                system += "\n\nLONG-TERM MEMORY ABOUT THE USER (persists across sessions):\n" + self.long_term_summary
            system += self._device_list_for_prompt()
            system += self._language_note_for_prompt()
            messages = [{"role": "system", "content": system}] + self.history
            response = self.client.chat.completions.create(
                model=GROQ_MODEL,
                max_tokens=2048,
                messages=messages
            )
            reply = response.choices[0].message.content
            reply = _fix_self_name(reply)
            reply = light_profanity_filter(reply)
            self.history.append({"role": "assistant", "content": reply})
            ops, written_blobs = self._apply_file_ops(reply)
            ops += self._apply_system_ops(reply)
            saved, zip_path = self._save_code_outputs(reply, exclude=written_blobs)
            if saved:
                names = ", ".join(os.path.basename(p) for p in saved)
                ops.append(f"✓ Saved code: {names}")
            if zip_path:
                ops.append(f"✓ Zipped outputs → {zip_path}")
            self._compress_memory()
            self._save_memory()
            return reply, ops
        except openai.AuthenticationError:
            msg = "My API key seems invalid, sir. Please check it in the settings panel."
            return msg, []
        except Exception as e:
            msg = f"I ran into a technical issue, sir: {str(e)[:120]}"
            return msg, []

# ══════════════════════════════════════════════════════════════
#  PALETTE
# ══════════════════════════════════════════════════════════════
BG      = "#050b14"
SURFACE = "#0a192f"
CARD    = "#0c1830"
CYAN    = "#00f2fe"   # default core color (primary)
PURPLE  = "#9d4ede"   # default core color (secondary)
WHITE   = "#eef2fa"
DIM     = "#8892b0"
VDIM    = "#1a2744"
BORDER  = "#1a2a44"

# Core-color presets — pick a primary + secondary pair, applied everywhere
# (orb, header, buttons, labels) at once. "Custom" opens two color pickers
# so any two colors can be combined live.
COLOR_THEMES = {
    "Cyan / Purple":  ("#00f2fe", "#9d4ede"),
    "Emerald / Gold": ("#00ffa3", "#ffd166"),
    "Red / Blue":     ("#ff4d5e", "#3da9fc"),
    "Pink / Teal":    ("#ff6ec7", "#25e0c8"),
    "Sunset / Ice":   ("#ff8a3d", "#4dd2ff"),
    "Mono Silver":    ("#e6ecf5", "#9aa8c2"),
}

# ── Modern system fonts (replaces the old blocky FONT_UI everywhere
#    except the retro HUD readouts / code blocks, where monospace is
#    intentional). No 90s-terminal look for actual chat text anymore.
_OSNAME = platform.system()
if _OSNAME == "Windows":
    FONT_UI, FONT_MONO = "Segoe UI", "Consolas"
elif _OSNAME == "Darwin":
    FONT_UI, FONT_MONO = "Helvetica Neue", "Menlo"
else:
    FONT_UI, FONT_MONO = "Ubuntu", "DejaVu Sans Mono"

# ══════════════════════════════════════════════════════════════
#  MAIN UI
# ══════════════════════════════════════════════════════════════