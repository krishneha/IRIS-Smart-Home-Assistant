"""
IRIS Desktop — Tkinter UI.
All AI/voice/IoT logic now lives in iris_core.py (shared with the web/PWA
backend in server.py) so there is exactly one implementation of the brain,
not two copies that can drift apart.
"""
import tkinter as tk
from tkinter import filedialog, ttk, colorchooser
from iris_core import *
from iris_core import (
    IRIS_BUILD, GROQ_API_KEY, GROQ_MODEL, Brain,
    handle_system_command, voices_by_gender, set_voice, set_rate,
    set_language, current_language, say, stop_speaking,
    set_tts_status_callback, speak_diagnostic, light_profanity_filter,
    _OS, _tts_gender, _tts_q, _tts_voice_label, set_smoke_lockout,
)
class IrisUI:
    def __init__(self, root):
        self.root      = root
        self.root.title("I.R.I.S")
        self.root.geometry("1300x800")
        self.root.configure(bg=BG)
        self.root.resizable(True, True)
        self.root.minsize(900, 600)

        self.brain      = Brain()
        self.voice_on   = True
        self.busy       = False
        self.listening  = False
        self.thinking   = False
        self._wave_ph   = 0.0
        self._arc_ph    = 0.0
        self._blink_on  = True
        self.status_var = tk.StringVar(value="STANDBY")

        # Live core-color theme — orb + accents all read from these two, so
        # switching themes updates everything together, not piecemeal.
        self.color_primary   = CYAN
        self.color_secondary = PURPLE
        # Widgets that need recoloring when the theme changes:
        # list of (widget, option_name, "primary"|"secondary")
        self._themed_widgets = []

        self._build()
        self._clock_tick()
        self._orb_anim()
        self._blink_loop()
        self.root.after(800, self._greet)
        self._init_fire_monitor()
        self._smoke_monitor_enabled = True
        self._smoke_alarm_active = False
        self._smoke_last_error = None
        self._start_smoke_monitor()
        set_tts_status_callback(lambda msg: self._log("system", f"🔈 {msg}"))
        threading.Thread(target=validate_voice_ids, daemon=True).start()

    def _init_fire_monitor(self):
        """Opt-in: only starts if fire_config.json exists next to iris.py.
        See fire_config.example.json for the format. Silent no-op otherwise,
        so this never gets in the way of people without the sensor wired up."""
        cfg_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fire_config.json")
        if not os.path.isfile(cfg_path):
            return
        try:
            from fire_monitor import FireMonitor
            with open(cfg_path, "r", encoding="utf-8") as f:
                cfg = json.load(f)
            self.fire_monitor = FireMonitor(
                iot_controller=self.brain.iot,
                speak_fn=lambda t: threading.Thread(target=self._speak, args=(t,), daemon=True).start(),
                log_fn=self._log,
                port=cfg.get("port"),
                baud=cfg.get("baud", 115200),
                thresholds=cfg.get("thresholds"),
                telegram_token=cfg.get("telegram_token"),
                telegram_chat_id=cfg.get("telegram_chat_id"),
                email_cfg=cfg.get("email"),
                repeat_seconds=cfg.get("repeat_seconds", 15),
                emergency_devices=cfg.get("emergency_devices"),
            )
            self.fire_monitor.start()
        except Exception as e:
            self._log("system", f"Fire monitor didn't start: {e}")

    def _cut_power_for_smoke(self):
        """Emergency response when smoke crosses the threshold: turn OFF
        every light/fan device (don't feed a fire with airflow, and lights
        aren't worth the risk) and turn ON any buzzer — same IoTController
        normal commands go through. Runs once per rising edge."""
        if not self.brain.iot:
            return
        for device in list(self.brain.iot.devices.values()):
            dtype = (device.type or "").lower()
            if dtype in ("light", "fan"):
                ok, msg = self.brain.iot.send_command(device.id, "off")
                self._log("ops", ("✓ " if ok else "✗ ") + f"[Auto cutoff] {msg}")
            elif dtype == "buzzer":
                ok, msg = self.brain.iot.send_command(device.id, "on")
                self._log("ops", ("✓ " if ok else "✗ ") + f"[Auto alarm] {msg}")

    def _start_smoke_monitor(self):
        """Continuously poll ESP32 /status.
        This alert path is independent of Groq/LLM."""
        def monitor():
            time.sleep(2)

            while self._smoke_monitor_enabled:
                try:
                    if not self.brain.iot:
                        time.sleep(3)
                        continue

                    device = self.brain.iot.devices.get("smoke_sensor")
                    if not device:
                        time.sleep(3)
                        continue

                    base = device.cfg.get("base_url", "").rstrip("/")
                    path = device.cfg.get("endpoints", {}).get("status", "/status")

                    if not base or "XXX" in base:
                        # No configured ESP32 smoke endpoint.
                        # Keep the monitor silent instead of spamming the chat.
                        self._smoke_last_error = "missing_ip"
                        time.sleep(5)
                        continue

                    with urllib.request.urlopen(
                        base + path, timeout=3
                    ) as response:
                        data = json.loads(response.read().decode("utf-8"))

                    value = data.get("smoke")
                    threshold = data.get("smoke_threshold", 1800)

                    if not isinstance(value, (int, float)):
                        time.sleep(2)
                        continue

                    value = float(value)
                    threshold = float(threshold)
                    self._smoke_last_error = None

                    above = value > threshold

                    # Rising edge: <= threshold -> > threshold
                    if above and not self._smoke_alarm_active:
                        self._smoke_alarm_active = True
                        set_smoke_lockout(True, value, threshold)

                        self._cut_power_for_smoke()

                        msg = (
                            f"Warning! Smoke value is {value:.0f}, "
                            f"above the threshold of {threshold:.0f}. "
                            f"Smoke has been detected."
                        )

                        self._log("system", "🚨 " + msg)

                        if self.voice_on:
                            threading.Thread(
                                target=self._speak,
                                args=(msg,),
                                daemon=True,
                                name="IRIS-Smoke-Alert"
                            ).start()

                    # Recovery: > threshold -> <= threshold
                    elif not above and self._smoke_alarm_active:
                        self._smoke_alarm_active = False
                        set_smoke_lockout(False, value, threshold)

                        msg = (
                            f"Smoke level is back below the threshold. "
                            f"Current value is {value:.0f}."
                        )

                        self._log("system", "✓ " + msg)

                        if self.voice_on:
                            threading.Thread(
                                target=self._speak,
                                args=(msg,),
                                daemon=True,
                                name="IRIS-Smoke-Recovery"
                            ).start()

                except Exception:
                    # ESP32 unavailable/offline or request timed out.
                    # Do NOT write timeout errors into the IRIS chat.
                    # A valid smoke reading will automatically resume
                    # monitoring on the next polling cycle.
                    self._smoke_last_error = None

                time.sleep(2)

        threading.Thread(
            target=monitor,
            daemon=True,
            name="IRIS-Smoke-Monitor"
        ).start()

    # ══════════════════════════════════════════════════════════
    #  BUILD
    # ══════════════════════════════════════════════════════════
    def _build(self):
        # Grid layout: left sidebar | orb center | right chat
        self.root.columnconfigure(0, weight=0, minsize=236)
        self.root.columnconfigure(1, weight=0, minsize=420)
        self.root.columnconfigure(2, weight=1, minsize=400)
        self.root.rowconfigure(0, weight=0, minsize=56)
        self.root.rowconfigure(1, weight=1)

        # ── HEADER (full width) ───────────────────────────────
        hdr = tk.Frame(self.root, bg=SURFACE, height=56)
        hdr.grid(row=0, column=0, columnspan=3, sticky="ew")

        hdr_bar = tk.Frame(hdr, bg=self.color_primary, width=4, height=56)
        hdr_bar.pack(side="left")
        self._themed_widgets.append((hdr_bar, "bg", "primary"))
        title_lbl = tk.Label(hdr, text="I.R.I.S", bg=SURFACE, fg=self.color_primary,
                 font=(FONT_UI, 19, "bold"))
        title_lbl.pack(side="left", padx=(14,6))
        self._themed_widgets.append((title_lbl, "fg", "primary"))
        tk.Label(hdr, text="//  NEURAL CORE  ·  INTELLIGENT RESPONSIVE INTERACTIVE SYSTEM",
                 bg=SURFACE, fg=DIM,
                 font=(FONT_UI, 8)).pack(side="left", pady=20)

        self.clock_lbl = tk.Label(hdr, bg=SURFACE, fg="#ffe000",
                                   font=(FONT_MONO, 11, "bold"))
        self.clock_lbl.pack(side="right", padx=20)

        self.pill = tk.Label(hdr, textvariable=self.status_var,
                              bg=self.color_primary, fg=BG,
                              font=(FONT_UI, 8, "bold"),
                              padx=10, pady=3)
        self.pill.pack(side="right", padx=8, pady=16)

        divider = tk.Frame(self.root, bg=self.color_primary, height=1)
        divider.grid(row=0, column=0, columnspan=3, sticky="ews", pady=(55,0))
        self._themed_widgets.append((divider, "bg", "primary"))

        # ── LEFT SIDEBAR (scrollable — content can outgrow the window
        #    height at smaller sizes, and it should always stay reachable
        #    instead of getting clipped off the bottom, e.g. the API key
        #    Save button) ─────────────────────────────────────
        SB_WIDTH = 236
        sb_container = tk.Frame(self.root, bg=SURFACE, width=SB_WIDTH)
        sb_container.grid(row=1, column=0, sticky="nsew")
        sb_container.grid_propagate(False)
        sb_container.rowconfigure(0, weight=1)
        sb_container.columnconfigure(0, weight=1)

        sb_canvas = tk.Canvas(sb_container, bg=SURFACE, highlightthickness=0,
                               width=SB_WIDTH)
        sb_canvas.grid(row=0, column=0, sticky="nsew")
        sb_scroll = tk.Scrollbar(sb_container, orient="vertical",
                                  command=sb_canvas.yview,
                                  bg=SURFACE, troughcolor=VDIM,
                                  activebackground=self.color_primary, bd=0, width=8)
        sb_scroll.grid(row=0, column=1, sticky="ns")
        sb_canvas.configure(yscrollcommand=sb_scroll.set)
        self._themed_widgets.append((sb_scroll, "activebackground", "primary"))

        sb = tk.Frame(sb_canvas, bg=SURFACE)   # everything below packs into this, unchanged
        sb_window = sb_canvas.create_window((0, 0), window=sb, anchor="nw", width=SB_WIDTH)

        def _sb_on_configure(event):
            sb_canvas.configure(scrollregion=sb_canvas.bbox("all"))
        sb.bind("<Configure>", _sb_on_configure)

        def _sb_mousewheel(event):
            sb_canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")
        sb_canvas.bind("<Enter>", lambda e: sb_canvas.bind_all("<MouseWheel>", _sb_mousewheel))
        sb_canvas.bind("<Leave>", lambda e: sb_canvas.unbind_all("<MouseWheel>"))

        sb_border = tk.Frame(self.root, bg=self.color_primary, width=1)
        sb_border.grid(row=1, column=0, sticky="nse")
        self._themed_widgets.append((sb_border, "bg", "primary"))

        tk.Label(sb, text="CONTROLS", bg=SURFACE, fg=DIM,
                 font=(FONT_UI, 7, "bold")).pack(pady=(18,6), padx=14, anchor="w")

        # Voice toggle
        self.v_btn = self._sbtn(sb, "🔊  Voice  ON", "#00ff88",
                                 self._toggle_voice)
        self.v_btn.pack(fill="x", padx=14, pady=(0,6))

        # Language — drives both STT (what you can speak) and TTS (what IRIS
        # replies in). English keeps the full voice-personality list below;
        # other languages use one solid native male/female voice each.
        tk.Label(sb, text="LANGUAGE", bg=SURFACE, fg=DIM,
                 font=(FONT_UI, 7, "bold")).pack(padx=14, anchor="w")
        self._lang_names = [info["name"] for info in LANGUAGES.values()] + ["Auto-Detect"]
        self.language_picker = ttk.Combobox(sb, values=self._lang_names,
                                             state="readonly",
                                             style="Iris.TCombobox",
                                             font=(FONT_UI, 9))
        self.language_picker.set(LANGUAGES.get(current_language(), LANGUAGES["en"])["name"])
        self.language_picker.pack(fill="x", padx=14, pady=(4,8))
        self.language_picker.bind("<<ComboboxSelected>>", self._on_language_picked)

        # Voice pickers — segregated into MALE / FEMALE, so the list isn't a
        # mixed jumble. Picking from one clears the other.
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure("Iris.TCombobox",
                         fieldbackground=CARD, background=CARD,
                         foreground=WHITE, arrowcolor=self.color_primary,
                         bordercolor=VDIM, lightcolor=CARD, darkcolor=CARD)

        cur_label, cur_gender = _tts_voice_label[0], _tts_gender[0]

        tk.Label(sb, text="MALE VOICES  (English)", bg=SURFACE, fg=DIM,
                 font=(FONT_UI, 7, "bold")).pack(padx=14, anchor="w")
        self.male_names = list(voices_by_gender("male").keys())
        self.voice_picker_male = ttk.Combobox(sb, values=self.male_names,
                                               state="readonly",
                                               style="Iris.TCombobox",
                                               font=(FONT_UI, 9))
        self.voice_picker_male.set(cur_label if cur_gender == "male" and cur_label in self.male_names else "")
        self.voice_picker_male.pack(fill="x", padx=14, pady=(4,8))
        self.voice_picker_male.bind("<<ComboboxSelected>>",
                                     lambda e: self._on_voice_picked(self.voice_picker_male))

        tk.Label(sb, text="FEMALE VOICES  (English)", bg=SURFACE, fg=DIM,
                 font=(FONT_UI, 7, "bold")).pack(padx=14, anchor="w")
        self.female_names = list(voices_by_gender("female").keys())
        self.voice_picker_female = ttk.Combobox(sb, values=self.female_names,
                                                 state="readonly",
                                                 style="Iris.TCombobox",
                                                 font=(FONT_UI, 9))
        self.voice_picker_female.set(cur_label if cur_gender == "female" and cur_label in self.female_names else "")
        self.voice_picker_female.pack(fill="x", padx=14, pady=(4,10))
        self.voice_picker_female.bind("<<ComboboxSelected>>",
                                       lambda e: self._on_voice_picked(self.voice_picker_female))

        self.voice_note_lbl = tk.Label(sb, text="", bg=SURFACE, fg=DIM,
                                        font=(FONT_UI, 7, "italic"), wraplength=190,
                                        justify="left")
        self.voice_note_lbl.pack(padx=14, anchor="w", pady=(0,4))
        self._refresh_voice_note()

        self.test_voice_btn = self._sbtn(sb, "🔈  Test Voice", self.color_primary, self._test_voice)
        self.test_voice_btn.pack(fill="x", padx=14, pady=(0,6))
        self._themed_widgets.append((self.test_voice_btn, "fg", "primary"))


        # Speed — Alexa/Siri-style brisk pace by default, adjustable
        tk.Label(sb, text="SPEAKING SPEED", bg=SURFACE, fg=DIM,
                 font=(FONT_UI, 7, "bold")).pack(padx=14, anchor="w")
        rf = tk.Frame(sb, bg=SURFACE)
        rf.pack(fill="x", padx=14, pady=(4,10))
        self.rate_btns = {}
        for code, label in [("-5%","Slower"), ("+12%","Normal"), ("+20%","Faster")]:
            b = tk.Button(rf, text=label, bg=(self.color_primary if code=="+12%" else VDIM),
                          fg=(BG if code=="+12%" else DIM),
                          font=(FONT_UI, 8, "bold"), bd=0,
                          padx=6, pady=5, cursor="hand2", relief="flat",
                          command=lambda c=code: self._set_rate(c))
            b.pack(side="left", fill="x", expand=True, padx=(0,3))
            self.rate_btns[code] = b

        # Speak
        self.mic_btn = self._sbtn(sb, "🎤  SPEAK", self.color_primary, self._trigger_listen)
        self.mic_btn.pack(fill="x", padx=14, pady=(0,6))
        self._themed_widgets.append((self.mic_btn, "fg", "primary"))

        # Clear chat
        self._sbtn(sb, "🗑  Clear Chat", DIM, self._clear_log).pack(
            fill="x", padx=14, pady=(0,6))

        # Smart-home devices
        self.devices_btn = self._sbtn(sb, "🏠  Devices", self.color_secondary, self._show_devices)
        self.devices_btn.pack(fill="x", padx=14, pady=(0,6))
        self._themed_widgets.append((self.devices_btn, "fg", "secondary"))

        tk.Frame(sb, bg=BORDER, height=1).pack(fill="x", padx=14, pady=8)

        # Core color theme
        tk.Label(sb, text="CORE COLOR", bg=SURFACE, fg=DIM,
                 font=(FONT_UI, 7, "bold")).pack(padx=14, anchor="w")
        self.theme_picker = ttk.Combobox(sb, values=list(COLOR_THEMES.keys()) + ["Custom…"],
                                          state="readonly",
                                          style="Iris.TCombobox",
                                          font=(FONT_UI, 9))
        self.theme_picker.set("Cyan / Purple")
        self.theme_picker.pack(fill="x", padx=14, pady=(4,8))
        self.theme_picker.bind("<<ComboboxSelected>>", self._on_theme_picked)

        # Project folder
        tk.Label(sb, text="PROJECT FOLDER", bg=SURFACE, fg=DIM,
                 font=(FONT_UI, 7, "bold")).pack(padx=14, anchor="w")
        self.folder_btn = self._sbtn(sb, "📁  Open Folder", self.color_secondary, self._pick_folder)
        self.folder_btn.pack(fill="x", padx=14, pady=(4,4))
        self._themed_widgets.append((self.folder_btn, "fg", "secondary"))
        self.folder_lbl = tk.Label(sb, text="No folder selected",
                                    bg=SURFACE, fg=DIM, wraplength=190,
                                    font=(FONT_UI, 7), justify="left")
        self.folder_lbl.pack(padx=14, anchor="w", pady=(0,8))

        # Code outputs — every code block IRIS writes is auto-saved + zipped
        # here, like Claude.ai's downloadable file panel.
        self.outputs_btn = self._sbtn(sb, "📦  Code Outputs", self.color_secondary,
                                       self._open_code_outputs)
        self.outputs_btn.pack(fill="x", padx=14, pady=(0,8))
        self._themed_widgets.append((self.outputs_btn, "fg", "secondary"))

        tk.Frame(sb, bg=BORDER, height=1).pack(fill="x", padx=14, pady=8)

        # API key
        tk.Label(sb, text="GROQ API KEY", bg=SURFACE, fg=DIM,
                 font=(FONT_UI, 7, "bold")).pack(padx=14, anchor="w")
        self.api_entry = tk.Entry(sb, bg=VDIM, fg=self.color_primary,
                                   font=(FONT_UI, 8), bd=0,
                                   insertbackground=self.color_primary,
                                   show="*", highlightthickness=1,
                                   highlightbackground=BORDER,
                                   highlightcolor=self.color_primary)
        self.api_entry.pack(fill="x", padx=14, pady=(4,4), ipady=5)
        self._themed_widgets.append((self.api_entry, "fg", "primary"))
        self._themed_widgets.append((self.api_entry, "insertbackground", "primary"))
        self._themed_widgets.append((self.api_entry, "highlightcolor", "primary"))
        if GROQ_API_KEY:
            self.api_entry.insert(0, GROQ_API_KEY)
        self.save_key_btn = self._sbtn(sb, "💾  Save Key", "#ffe000", self._save_api_key)
        self.save_key_btn.pack(fill="x", padx=14, pady=(0,8))

        tk.Frame(sb, bg=BORDER, height=1).pack(fill="x", padx=14, pady=8)

        # Shutdown
        self._sbtn(sb, "⏻  Shut Down", "#ff4455", self._quit).pack(
            fill="x", padx=14, side="bottom", pady=14)

        # ── ORB CENTER ───────────────────────────────────────
        orb_frame = tk.Frame(self.root, bg=BG, width=420)
        orb_frame.grid(row=1, column=1, sticky="nsew")
        orb_frame.grid_propagate(False)

        self.orb = tk.Canvas(orb_frame, bg=BG, bd=0,
                              highlightthickness=0,
                              width=380, height=380)
        self.orb.place(relx=0.5, rely=0.38, anchor="center")
        self._draw_orb_background()

        # HUD texts on orb
        self.hud_top = tk.Label(orb_frame,
                                 text="AI CORE: ACTIVE\nFREQ: 44.1kHz",
                                 bg=BG, fg=self.color_primary,
                                 font=(FONT_MONO, 8),
                                 justify="center")
        self.hud_top.place(relx=0.5, rely=0.10, anchor="center")
        self._themed_widgets.append((self.hud_top, "fg", "primary"))

        self.hud_bot = tk.Label(orb_frame, textvariable=self.status_var,
                                 bg=BG, fg=self.color_secondary,
                                 font=(FONT_MONO, 8))
        self.hud_bot.place(relx=0.5, rely=0.65, anchor="center")
        self._themed_widgets.append((self.hud_bot, "fg", "secondary"))

        # Status title below orb
        orb_title = tk.Label(orb_frame, text="I.R.I.S", bg=BG, fg=self.color_primary,
                 font=(FONT_UI, 14, "bold"))
        orb_title.place(relx=0.5, rely=0.75, anchor="center")
        self._themed_widgets.append((orb_title, "fg", "primary"))
        self.sub_lbl = tk.Label(orb_frame, text="INTELLIGENT RESPONSIVE INTERACTIVE SYSTEM",
                                 bg=BG, fg=DIM,
                                 font=(FONT_UI, 7))
        self.sub_lbl.place(relx=0.5, rely=0.82, anchor="center")

        # ── RIGHT CHAT ───────────────────────────────────────
        chat_frame = tk.Frame(self.root, bg=BG)
        chat_frame.grid(row=1, column=2, sticky="nsew")
        chat_frame.columnconfigure(0, weight=1)
        chat_frame.rowconfigure(0, weight=1)
        chat_frame.rowconfigure(1, weight=0)

        # Log
        log_outer = tk.Frame(chat_frame, bg=self.color_primary, padx=1, pady=1)
        log_outer.grid(row=0, column=0, sticky="nsew", padx=10, pady=(10,4))
        self._themed_widgets.append((log_outer, "bg", "primary"))
        log_inner = tk.Frame(log_outer, bg=CARD)
        log_inner.pack(fill="both", expand=True)

        self.log = tk.Text(log_inner, bg=CARD, fg=WHITE,
                           font=(FONT_UI, 12), bd=0,
                           wrap="word", state="disabled",
                           insertbackground=self.color_primary, highlightthickness=0,
                           padx=20, pady=16, spacing1=3, spacing2=4, spacing3=18)
        self.log.pack(side="left", fill="both", expand=True)
        self._themed_widgets.append((self.log, "insertbackground", "primary"))

        scr = tk.Scrollbar(log_inner, command=self.log.yview,
                            bg=SURFACE, troughcolor=VDIM,
                            activebackground=self.color_primary, bd=0, width=5)
        scr.pack(side="right", fill="y")
        self.log.configure(yscrollcommand=scr.set)

        # Message body text stays neutral/legible (like a real chat app) —
        # only the small sender label above each message is color-coded.
        self.log.tag_config("iris", foreground="#dce6f7",
                             font=(FONT_UI, 12))
        self.log.tag_config("user",   foreground=WHITE,
                             font=(FONT_UI, 12))
        self.log.tag_config("ai",     foreground="#dce6f7",
                             font=(FONT_UI, 12))
        self.log.tag_config("code",   foreground="#e0e0e0",
                             background="#0d1f33",
                             font=(FONT_MONO, 10))
        self.log.tag_config("label_user", foreground="#ffcc66",
                             font=(FONT_UI, 9, "bold"))
        self.log.tag_config("label_ai",   foreground=self.color_primary,
                             font=(FONT_UI, 9, "bold"))
        self.log.tag_config("system", foreground=self.color_secondary,
                             font=(FONT_UI, 8, "italic"))
        self.log.tag_config("ops",    foreground="#00ff88",
                             font=(FONT_UI, 8, "italic"))

        # Input bar
        inp_outer = tk.Frame(chat_frame, bg=self.color_primary, padx=1, pady=1)
        inp_outer.grid(row=1, column=0, sticky="ew", padx=10, pady=(0,10))
        self._themed_widgets.append((inp_outer, "bg", "primary"))
        inp_inner = tk.Frame(inp_outer, bg=SURFACE)
        inp_inner.pack(fill="both", expand=True)

        prompt_lbl = tk.Label(inp_inner, text="›", bg=SURFACE, fg=self.color_primary,
                 font=(FONT_UI, 16, "bold"))
        prompt_lbl.pack(side="left", padx=(10,4))
        self._themed_widgets.append((prompt_lbl, "fg", "primary"))

        self.entry = tk.Entry(inp_inner, bg=SURFACE, fg=WHITE,
                               font=(FONT_UI, 12), bd=0,
                               insertbackground=self.color_primary, highlightthickness=0)
        self.entry.pack(side="left", fill="both", expand=True, ipady=11)
        self.entry.bind("<Return>", self._send_text)
        self.entry.focus()
        self._themed_widgets.append((self.entry, "insertbackground", "primary"))

        self.send_btn = tk.Button(inp_inner, text="SEND", bg=SURFACE, fg=self.color_primary,
                  font=(FONT_UI, 10, "bold"), bd=0, padx=16,
                  cursor="hand2", relief="flat",
                  activebackground=VDIM, activeforeground=self.color_primary,
                  command=self._send_text)
        self.send_btn.pack(side="right", padx=6, pady=7)
        self._themed_widgets.append((self.send_btn, "fg", "primary"))

    def _sbtn(self, parent, text, fg, cmd):
        btn = tk.Button(parent, text=text, bg=VDIM, fg=fg,
                         font=(FONT_UI, 9, "bold"), bd=0,
                         pady=8, cursor="hand2", relief="flat",
                         activebackground=fg, activeforeground=BG,
                         command=cmd)
        # Subtle hover feedback — the flat "no distinction between resting and
        # hovered" look is what read as unfinished/unprofessional. Only
        # applies while the button is at its normal resting color, so it
        # doesn't fight with the selected-state buttons (e.g. speaking speed).
        hover_bg = "#22314f"
        def _enter(e):
            if btn.cget("bg") == VDIM:
                btn.config(bg=hover_bg)
        def _leave(e):
            if btn.cget("bg") == hover_bg:
                btn.config(bg=VDIM)
        btn.bind("<Enter>", _enter)
        btn.bind("<Leave>", _leave)
        return btn

    # ══════════════════════════════════════════════════════════
    #  ORB ANIMATION  (matches HTML design)
    # ══════════════════════════════════════════════════════════
    def _draw_orb_background(self):
        """Static layer — glow + inner ring — drawn once instead of every
        frame. This is most of what made the old animation feel choppy:
        redrawing ~130 shapes from scratch 33 times a second, including
        things that never move. Now only the moving pieces get redrawn."""
        c = self.orb
        cx = cy = 190
        R = 170

        # Background glow
        for r, col in [(R+10, "#001020"), (R, "#001828"),
                       (R-12, "#002030"), (R-24, "#0a192f")]:
            c.create_oval(cx-r, cy-r, cx+r, cy+r, fill=col, outline="")

        # Inner ring — a single smooth stroked circle instead of 60 tiny
        # 1px dots (which is what read as "pixelated" up close).
        R3 = int(R * 0.85)
        c.create_oval(cx-R3, cy-R3, cx+R3, cy+R3,
                      outline="#004466", width=1)

    def _orb_anim(self):
        c = self.orb
        c.delete("dynamic")   # only clear the moving layer, not the static bg
        cx = cy = 190
        R = 170

        # Outer dashed cyan ring (simulated with arc segments)
        self._arc_ph = (self._arc_ph + 0.8) % 360
        for i in range(36):
            a = math.radians(self._arc_ph + i * 10)
            a2 = a + math.radians(6)
            x1 = cx + R*math.cos(a); y1 = cy + R*math.sin(a)
            x2 = cx + R*math.cos(a2); y2 = cy + R*math.sin(a2)
            c.create_line(x1, y1, x2, y2, fill=self.color_primary, width=2, tags="dynamic")

        # Secondary counter-rotating ring
        a_off = math.radians(-self._arc_ph * 1.67)
        R2 = int(R * 0.93)
        for i in range(4):
            a = a_off + math.radians(i * 90)
            c.create_arc(cx-R2, cy-R2, cx+R2, cy+R2,
                         start=math.degrees(a), extent=30,
                         outline=self.color_secondary, width=3, style="arc", tags="dynamic")

        # Waveform (3 layered sine waves like the HTML)
        R3 = int(R * 0.85)
        self._draw_waves(c, cx, cy, R3-20)

        # Center node
        glow_r = 18 + math.sin(time.time()*2)*2
        for r, col in [(glow_r*2.5,"#002233"),(glow_r*1.6,"#004466"),
                       (glow_r, "#00aacc"),(14, self.color_primary),(7,"white")]:
            c.create_oval(cx-r, cy-r, cx+r, cy+r,
                          fill=col, outline="", tags="dynamic")

        self.root.after(30, self._orb_anim)

    def _draw_waves(self, c, cx, cy, radius):
        """Draw 3 layered sine waves across orb center, matching HTML design."""
        t = time.time()
        waves = [
            (0.6, self.color_primary,   2.0, 4,   t*1.2),
            (0.35, self.color_secondary, 1.5, 2.5, -t*1.2),
            (0.2, "white", 1.0, 6,   t*1.8),
        ]
        W = int(radius * 2)
        x0 = cx - radius
        amp_mult = 1.0 if not self.listening else 1.8
        if self.thinking: amp_mult = 0.6

        for opacity, color, lw, freq, phase in waves:
            pts = []
            steps = 80
            for i in range(steps+1):
                progress = i / steps
                x = x0 + progress * W
                envelope = math.sin(progress * math.pi)
                y = cy + math.sin(i*(freq/20)+phase) * math.cos(i*0.05+phase) * 55 * envelope * amp_mult
                pts.extend([x, y])
            if len(pts) >= 4:
                col = self._hex_alpha(color, opacity)
                c.create_line(pts, fill=col, width=max(1,int(lw)),
                              smooth=True, tags="dynamic")

    def _hex_alpha(self, hex_col, alpha):
        """Blend hex colour toward BG by alpha."""
        if hex_col == "white": hex_col = "#ffffff"
        bg = (5, 11, 20)
        try:
            r = int(hex_col[1:3],16); g = int(hex_col[3:5],16); b = int(hex_col[5:7],16)
        except:
            return hex_col
        r2 = int(r*alpha + bg[0]*(1-alpha))
        g2 = int(g*alpha + bg[1]*(1-alpha))
        b2 = int(b*alpha + bg[2]*(1-alpha))
        return f"#{r2:02x}{g2:02x}{b2:02x}"

    # ══════════════════════════════════════════════════════════
    #  ANIMATIONS
    # ══════════════════════════════════════════════════════════
    def _clock_tick(self):
        self.clock_lbl.config(
            text=datetime.datetime.now().strftime("%a %d %b  %H:%M:%S"))
        self.root.after(1000, self._clock_tick)

    def _blink_loop(self):
        self._blink_on = not self._blink_on
        if self.listening:
            col = "#00ff88" if self._blink_on else VDIM
            self.pill.config(bg=col, fg=BG if self._blink_on else DIM)
        elif self.thinking:
            col = self.color_secondary if self._blink_on else VDIM
            self.pill.config(bg=col, fg="white" if self._blink_on else DIM)
        else:
            self.pill.config(bg=self.color_primary, fg=BG)
        self.root.after(600, self._blink_loop)

    # ══════════════════════════════════════════════════════════
    #  LOG
    # ══════════════════════════════════════════════════════════
    def _log(self, speaker, text):
        def _do():
            self.log.config(state="normal")
            ts = datetime.datetime.now().strftime("%H:%M")
            if speaker == "user":
                self.log.insert("end", f"You  ·  {ts}\n", "label_user")
                self.log.insert("end", text+"\n\n", "user")
                self.log.see("end")
                self.log.config(state="disabled")
            elif speaker in ("iris","ai"):
                self.log.insert("end", f"IRIS  ·  {ts}\n", "label_ai")
                self.log.see("end")
                self.log.config(state="disabled")
                tag = "ai" if speaker == "ai" else "iris"
                self._stream_text(text, tag)
            elif speaker == "ops":
                self.log.insert("end", text+"\n", "ops")
                self.log.see("end")
                self.log.config(state="disabled")
            else:
                self.log.insert("end", f"  ─  {text}  ─\n\n", "system")
                self.log.see("end")
                self.log.config(state="disabled")
        self.root.after(0, _do)

    def _stream_text(self, text, tag):
        """Reveal a reply word-by-word like a real chat client streaming
        tokens in, instead of dumping the whole paragraph on screen at once."""
        parts = re.split(r'(```[a-zA-Z]*\n.*?```)', text, flags=re.DOTALL)
        tokens = []
        for p in parts:
            if p.startswith("```"):
                tokens.append(("code", p + "\n"))
            elif p:
                words = p.split(" ")
                for i, w in enumerate(words):
                    tokens.append(("text", w + (" " if i < len(words)-1 else "")))
        idx = [0]
        def step():
            self.log.config(state="normal")
            # Reveal a few tokens per tick for a brisk, smooth-feeling scroll
            for _ in range(3):
                if idx[0] >= len(tokens):
                    self.log.insert("end", "\n\n")
                    self.log.see("end")
                    self.log.config(state="disabled")
                    return
                kind, content = tokens[idx[0]]
                self.log.insert("end", content, "code" if kind == "code" else tag)
                idx[0] += 1
            self.log.see("end")
            self.log.config(state="disabled")
            self.root.after(12, step)
        step()

    # ══════════════════════════════════════════════════════════
    #  SPEAK
    # ══════════════════════════════════════════════════════════
    def _speak(self, text, tag="iris"):
        # Strip code blocks before speaking
        clean = re.sub(r'```.*?```', 'Code block included in log.', text, flags=re.DOTALL)
        clean = re.sub(r'\[WRITE FILE:[^\]]+\]', '', clean)
        clean = re.sub(r'\[OPEN URL:[^\]]+\]', '', clean)
        clean = re.sub(r'\[OPEN APP:[^\]]+\]', '', clean)
        clean = re.sub(r'\[YOUTUBE:[^\]]+\]', '', clean)
        clean = re.sub(r'\[DEVICE:[^\]]+\]', '', clean).strip()
        self._log(tag, text)
        if self.voice_on and clean:
            say(clean)

    # ══════════════════════════════════════════════════════════
    #  STATUS
    # ══════════════════════════════════════════════════════════
    def _set_status(self, text, listening=False, thinking=False):
        self.listening = listening
        self.thinking  = thinking
        self.root.after(0, lambda: self.status_var.set(text))

    # ══════════════════════════════════════════════════════════
    #  CONTROLS
    # ══════════════════════════════════════════════════════════
    def _toggle_voice(self):
        self.voice_on = not self.voice_on
        if self.voice_on:
            self.v_btn.config(text="🔊  Voice  ON",  fg="#00ff88")
            self._log("system", "Voice output enabled")
        else:
            # Kill whatever's speaking right now AND drop anything queued —
            # this is the fix for voice continuing to talk after being
            # switched off mid-sentence.
            stop_speaking()
            self.v_btn.config(text="🔇  Voice  OFF", fg=DIM)
            self._log("system", "Voice output disabled — text only")

    def _on_voice_picked(self, picker):
        label = picker.get()
        if not label:
            return
        # Selecting from one list clears the other, so it's obvious only
        # one voice is active at a time.
        other = self.voice_picker_female if picker is self.voice_picker_male else self.voice_picker_male
        other.set("")
        # A newly picked voice should be heard immediately, not queued
        # behind whatever was already talking.
        stop_speaking()
        set_voice(label)
        # These two lists are English voices only — picking one means STT
        # should go back to expecting English too, so the language and the
        # active voice never disagree with each other.
        set_language("en")
        self.language_picker.set("English")
        self._refresh_voice_note()
        short_name = label.split(" — ")[0]
        threading.Thread(
            target=self._speak,
            args=(f"Hey, it's {short_name} now. How do I sound?",), daemon=True).start()

    def _on_language_picked(self, event=None):
        name = self.language_picker.get()
        if name == "Auto-Detect":
            set_language("auto")
            self._log("system", "Language set to Auto-Detect — I'll try to recognize whatever you speak.")
            self.voice_picker_male.set("")
            self.voice_picker_female.set("")
            self._refresh_voice_note()
            return
        code = next((c for c, info in LANGUAGES.items() if info["name"] == name), None)
        if not code:
            return
        stop_speaking()
        set_language(code)
        # The English personality lists no longer reflect the active voice
        # once we're on another language's native voice — clear them so
        # nothing looks selected-but-wrong.
        self.voice_picker_male.set("")
        self.voice_picker_female.set("")
        self._refresh_voice_note()
        confirm = LANGUAGE_SWITCH_PHRASES.get(code, LANGUAGE_SWITCH_PHRASES["en"]).format(
            name=NATIVE_NAMES.get(code, name))
        self._log("system", f"Language set to {name}")
        threading.Thread(target=self._speak, args=(confirm,), daemon=True).start()

    def _refresh_voice_note(self):
        lang = current_language()
        if lang == "auto":
            self.voice_note_lbl.config(text="Auto-detect: I'll guess the language you're speaking.")
        elif lang == "en":
            self.voice_note_lbl.config(text=f"Active voice: {_tts_voice_label[0]}")
        else:
            self.voice_note_lbl.config(
                text=f"Using {LANGUAGES[lang]['name']}'s native voice ({_tts_gender[0]}).")

    def _test_voice(self):
        """Speaks a short test phrase in the currently active language using
        the fully-instrumented diagnostic path — reports every step (bytes
        generated, playback backend, playback duration, any exception) so a
        'nothing happened' report is actually diagnosable, not a dead end."""
        lang = current_language()
        code = lang if lang != "auto" else "en"
        phrase = TEST_VOICE_PHRASES.get(code, TEST_VOICE_PHRASES["en"])
        self._log("system", f"🔈 Testing voice output ({LANGUAGES.get(code, {}).get('name', code)})…")
        self._log("ai", phrase)   # show the phrase being tested, in the log

        def _run():
            lines = speak_diagnostic(phrase)
            if not lines:
                self._log("system", "🔈 [debug] Diagnostic returned nothing at all — "
                                     "the Test Voice thread may not be the code that's "
                                     "actually running. Make sure you fully replaced "
                                     "iris.py with the latest version and relaunched.")
            for line in lines:
                self._log("system", f"🔈 {line}")
        threading.Thread(target=_run, daemon=True).start()

    def _set_rate(self, code):
        set_rate(code)
        for c, btn in self.rate_btns.items():
            if c == code:
                btn.config(bg=self.color_primary, fg=BG)
            else:
                btn.config(bg=VDIM, fg=DIM)
        names = {"-5%": "slower", "+12%": "normal", "+20%": "faster"}
        threading.Thread(
            target=self._speak,
            args=(f"Speaking speed set to {names.get(code, code)}.",), daemon=True).start()

    def _pick_folder(self):
        path = filedialog.askdirectory(title="Select Project Folder")
        if path:
            self.brain.set_project(path)
            short = path if len(path) < 30 else "…"+path[-27:]
            self.folder_lbl.config(text=short, fg=self.color_primary)
            self._log("system", f"Project folder: {path}")
            threading.Thread(
                target=self._speak,
                args=(f"Project folder loaded. I can now read and help with your project files.",),
                daemon=True).start()

    def _open_code_outputs(self):
        """Open the folder where every code block IRIS has written gets
        auto-saved + zipped (per-project 'iris_outputs' if a project folder
        is loaded, otherwise ~/IRIS_outputs)."""
        out_dir = os.path.join(self.brain.proj_root, "iris_outputs") if self.brain.proj_root \
            else os.path.join(os.path.expanduser("~"), "IRIS_outputs")
        os.makedirs(out_dir, exist_ok=True)
        try:
            if _OS == "windows":
                os.startfile(out_dir)
            elif _OS == "darwin":
                subprocess.Popen(["open", out_dir])
            else:
                subprocess.Popen(["xdg-open", out_dir])
            self._log("system", f"Code outputs folder: {out_dir}")
        except Exception as e:
            self._log("system", f"Couldn't open outputs folder: {e}")

    def _save_api_key(self):
        key = self.api_entry.get().strip()
        if not key:
            self._log("system", "Enter a Groq API key before saving.")
            return
        self.brain.set_api_key(key)
        self._log("system", "API key saved — Groq AI activated")
        self.save_key_btn.config(text="✓  Saved", bg="#00ff88", fg=BG)
        self.root.after(1400, lambda: self.save_key_btn.config(
            text="💾  Save Key", bg=VDIM, fg="#ffe000"))
        threading.Thread(
            target=self._speak,
            args=("My API key is saved. I'm now running on full intelligence.",),
            daemon=True).start()

    def _clear_log(self):
        self.log.config(state="normal")
        self.log.delete("1.0", "end")
        self.log.config(state="disabled")
        self.brain.history.clear()   # long_term_summary is intentionally kept
        self.brain._save_memory()
        self._log("system", "Conversation cleared — long-term memory kept")

    def _show_devices(self):
        if not self.brain.iot or not self.brain.iot.devices:
            self._log("system", "No smart-home devices configured — see devices.json")
            return
        for d in self.brain.iot.list_devices():
            self._log("ops", f"🏠 {d['name']} ({d['room']}) — {d['state']}")

    # ══════════════════════════════════════════════════════════
    #  CORE COLOR THEME
    # ══════════════════════════════════════════════════════════
    def _on_theme_picked(self, event=None):
        choice = self.theme_picker.get()
        if choice == "Custom…":
            primary = colorchooser.askcolor(title="Pick the primary core color",
                                             color=self.color_primary)[1]
            if not primary:
                self.theme_picker.set("Cyan / Purple")
                return
            secondary = colorchooser.askcolor(title="Pick the secondary core color",
                                               color=self.color_secondary)[1]
            if not secondary:
                secondary = self.color_secondary
            self._apply_theme(primary, secondary)
        elif choice in COLOR_THEMES:
            primary, secondary = COLOR_THEMES[choice]
            self._apply_theme(primary, secondary)

    def _apply_theme(self, primary, secondary):
        self.color_primary   = primary
        self.color_secondary = secondary
        for widget, opt, role in self._themed_widgets:
            color = primary if role == "primary" else secondary
            try:
                widget.config(**{opt: color})
            except Exception:
                pass
        # Ttk widgets (comboboxes) aren't plain tk widgets, so they're
        # restyled separately via the shared style name.
        try:
            ttk.Style().configure("Iris.TCombobox", arrowcolor=primary)
        except Exception:
            pass
        # Re-color whichever speed button is currently selected
        for code, btn in self.rate_btns.items():
            if btn.cget("bg") not in (VDIM,):
                btn.config(bg=primary)
        self._log("system", "Core color theme updated")

    # ══════════════════════════════════════════════════════════
    #  GREET
    # ══════════════════════════════════════════════════════════
    def _greet(self):
        self._log("system", f"IRIS INITIALIZED  ·  ALL SYSTEMS NOMINAL  ·  build {IRIS_BUILD}")
        h = datetime.datetime.now().hour
        if   h < 12: msg = "Good morning! I'm IRIS, fully online and ready. What are we working on today?"
        elif h < 18: msg = "Good afternoon! IRIS here, all systems running perfectly. How can I help you?"
        else:        msg = "Good evening! I'm up and ready whenever you are. What's on your mind?"
        self._set_status("ONLINE")
        threading.Thread(target=self._speak, args=(msg,), daemon=True).start()

    # ══════════════════════════════════════════════════════════
    #  LISTEN
    # ══════════════════════════════════════════════════════════
    def _trigger_listen(self):
        if self.busy: return
        threading.Thread(target=self._listen_cycle, daemon=True).start()

    def _listen_cycle(self):
        self.busy = True
        self._set_status("LISTENING", listening=True)
        self.root.after(0, lambda: self.mic_btn.config(
            text="🔴  LISTENING…", fg="#00ff88"))

        SR = 16000
        try:
            rec = sd.rec(int(6*SR), samplerate=SR, channels=1, dtype='int16')
            sd.wait()
        except Exception as e:
            self._speak(f"Microphone error: {e}")
            self._reset_listen()
            return

        self._set_status("PROCESSING")
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
            wavfile.write(f.name, SR, rec)
            tmp = f.name

        r = sr.Recognizer()
        r.energy_threshold = 250
        r.pause_threshold  = 0.8
        try:
            with sr.AudioFile(tmp) as src:
                r.adjust_for_ambient_noise(src, duration=0.3)
                audio = r.record(src)
            query = self._recognize_speech(r, audio)
            if query and query.strip():
                self._log("user", query)
                self._respond(query)
            else:
                self._log("system", "No speech detected")
        except sr.UnknownValueError:
            self._log("system", "Could not understand — try again")
        except sr.RequestError:
            self._speak("Network error — speech recognition unavailable.")
        except Exception as e:
            print(f"[Listen] {e}")
        finally:
            try: os.remove(tmp)
            except: pass
            self._reset_listen()

    def _recognize_speech(self, r, audio):
        """Transcribe using the currently selected language. In Auto-Detect
        mode, tries each language in AUTO_DETECT_ORDER and returns the first
        one that actually recognizes something — best-effort, since free
        Google STT has no true language-ID mode of its own."""
        lang = current_language()
        if lang != "auto":
            stt_code = LANGUAGES.get(lang, LANGUAGES["en"])["stt"]
            return r.recognize_google(audio, language=stt_code).lower()

        last_err = None
        for code in AUTO_DETECT_ORDER:
            try:
                return r.recognize_google(audio, language=LANGUAGES[code]["stt"]).lower()
            except sr.UnknownValueError as e:
                last_err = e
                continue
        if last_err:
            raise last_err
        return None

    def _reset_listen(self):
        self.busy = False
        self._set_status("ONLINE")
        self.root.after(0, lambda: self.mic_btn.config(
            text="🎤  SPEAK", fg=self.color_primary))

    # ══════════════════════════════════════════════════════════
    #  TEXT INPUT
    # ══════════════════════════════════════════════════════════
    def _send_text(self, event=None):
        q = self.entry.get().strip()
        if not q or self.busy: return
        self.entry.delete(0, "end")
        self._log("user", q)
        threading.Thread(target=self._respond, args=(q,), daemon=True).start()

    # ══════════════════════════════════════════════════════════
    #  RESPOND
    # ══════════════════════════════════════════════════════════
    def _respond(self, query):
        q = query.lower().strip()
        self.busy = True
        self._set_status("THINKING", thinking=True)

        # Quick local commands (no AI needed)
        if any(w in q for w in ["what time","current time","time is it"]):
            reply = datetime.datetime.now().strftime("It's %I:%M %p right now.")
            self._speak(reply)

        elif any(w in q for w in ["what date","today's date","what day"]):
            reply = datetime.datetime.now().strftime("Today is %A, %B %d, %Y.")
            self._speak(reply)

        elif "open folder" in q or "browse folder" in q:
            self.root.after(0, self._pick_folder)
            reply = "Opening folder browser for you."
            self._speak(reply)

        elif any(w in q for w in ["exit","quit","shut down","goodbye","bye iris"]):
            self._speak("Take care! Shutting down now.")
            self.root.after(2500, self._quit)

        elif "clear" in q and "chat" in q:
            self.root.after(0, self._clear_log)
            self._speak("Conversation cleared. Fresh start!")

        elif (sys_result := handle_system_command(q))[0]:
            self._speak(sys_result[1] or "Done.")

        else:
            # Send to Groq AI
            reply, ops = self.brain.chat(query)
            self._speak(reply, tag="ai")
            for op in ops:
                self._log("ops", op)

        self.busy = False
        self._set_status("ONLINE")

    # ══════════════════════════════════════════════════════════
    def _quit(self):
        self._smoke_monitor_enabled = False
        _tts_q.put(None)
        self.root.destroy()

# ══════════════════════════════════════════════════════════════
if __name__ == "__main__":
    print(f"IRIS build {IRIS_BUILD}")
    root = tk.Tk()
    IrisUI(root)
    root.mainloop()