// ============================================================
// IRIS PWA CLIENT
// Chat + Voice + ESP32 IoT Devices + Smoke Alerts
// ============================================================
//
// IMPORTANT:
// The browser loads this file from the same IRIS FastAPI server.
//
// Phone:
//   http://10.247.58.135:8000
//
// PC / IRIS FastAPI:
//   10.247.58.135:8000
//
// ESP32:
//   10.247.58.120
//
// DO NOT put the ESP32 IP here.
// API = "" means:
//   http://10.247.58.135:8000/api/...
//
// ============================================================

const API = "";

// ============================================================
// AUTH — shared PIN. A token from /api/login is required on
// every other /api/* call. Everything below runs before the
// rest of this file, so no request can slip out unauthenticated.
// ============================================================

const TOKEN_KEY = "979144";

function getAuthToken() {
  return localStorage.getItem(TOKEN_KEY) || "";
}

function setAuthToken(token) {
  localStorage.setItem(TOKEN_KEY, token);
}

function clearAuthToken() {
  localStorage.removeItem(TOKEN_KEY);
}

function showLoginOverlay(message) {
  const overlay = document.getElementById("login-overlay");
  const errorEl = document.getElementById("login-error");
  const alreadyShowing = overlay && overlay.classList.contains("show");

  if (errorEl && message) errorEl.textContent = message;
  if (overlay) overlay.classList.add("show");

  // Repeated background polls (status, smoke-alerts) will all 401 and
  // call this again and again while the user is typing — only clear/
  // refocus the field the FIRST time the overlay appears, never after.
  if (!alreadyShowing) {
    const pinInput = document.getElementById("login-pin");
    if (pinInput) {
      pinInput.value = "";
      pinInput.focus();
    }
  }
}

function hideLoginOverlay() {
  const overlay = document.getElementById("login-overlay");
  if (overlay) overlay.classList.remove("show");
}

// Every existing fetch("/api/...") call in this file goes through the
// normal global fetch — wrapping it once here means none of those call
// sites need to change individually to send the auth header.
const _rawFetch = window.fetch.bind(window);

window.fetch = function (input, init) {
  const url = typeof input === "string" ? input : (input && input.url) || "";
  const isApi = url.startsWith("/api/") || url.startsWith(API + "/api/");
  const isLogin = url.startsWith("/api/login") || url.startsWith(API + "/api/login");

  if (isApi && !isLogin) {
    const token = getAuthToken();
    const opts = Object.assign({}, init);
    opts.headers = Object.assign({}, (init && init.headers) || {}, {
      Authorization: "Bearer " + token,
    });

    return _rawFetch(input, opts).then((response) => {
      if (response.status === 401) {
        const hadToken = !!token;
        clearAuthToken();
        showLoginOverlay(hadToken ? "Session expired — enter the PIN again." : "");
      }
      return response;
    });
  }

  return _rawFetch(input, init);
};

async function attemptLogin(pin) {
  const loginBtn = document.getElementById("login-btn");
  const errorEl = document.getElementById("login-error");

  if (!pin || !pin.trim()) {
    if (errorEl) errorEl.textContent = "Enter the PIN.";
    return;
  }

  if (loginBtn) loginBtn.disabled = true;
  if (errorEl) errorEl.textContent = "";

  try {
    const response = await _rawFetch(API + "/api/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ pin: pin.trim() }),
    });

    let data = {};
    try {
      data = await response.json();
    } catch (_) {}

    if (!response.ok) {
      throw new Error(data.detail || "Incorrect PIN.");
    }

    setAuthToken(data.token);
    hideLoginOverlay();
    // A clean reload means every part of the app (devices, voices,
    // smoke polling, status) starts fresh with the token already in
    // place, instead of needing each of those calls re-triggered by hand.
    window.location.reload();
  } catch (error) {
    if (errorEl) errorEl.textContent = error.message || "Login failed.";
  } finally {
    if (loginBtn) loginBtn.disabled = false;
  }
}

document.addEventListener("DOMContentLoaded", () => {
  const loginBtn = document.getElementById("login-btn");
  const pinInput = document.getElementById("login-pin");

  if (loginBtn) {
    loginBtn.addEventListener("click", () => attemptLogin(pinInput ? pinInput.value : ""));
  }
  if (pinInput) {
    pinInput.addEventListener("keydown", (e) => {
      if (e.key === "Enter") attemptLogin(pinInput.value);
    });
  }

  if (!getAuthToken()) {
    showLoginOverlay();
  }
});

// ============================================================
// SPLASH SCREEN — logo shows for 3s, then fades into the app
// ============================================================

window.addEventListener("load", () => {
  const splash = document.getElementById("splash");
  if (!splash) return;

  setTimeout(() => {
    splash.classList.add("hide");
    setTimeout(() => splash.remove(), 500); // let the fade finish, then clean up
  }, 3000);
});


// ============================================================
// SERVICE WORKER
// ============================================================

if ("serviceWorker" in navigator) {
  navigator.serviceWorker
    .register("/service-worker.js?v=20260912g")
    .catch((error) => {
      console.warn("Service worker registration failed:", error);
    });
}


// ============================================================
// ELEMENTS
// ============================================================

const $ = (id) => document.getElementById(id);

const core = $("core");
const stateLabel = $("state-label");
const statusPill = $("status-pill");

const log = $("log");

const textInput = $("text-input");
const sendBtn = $("send-btn");
const micBtn = $("mic-btn");

const tabs = {
  chat: $("tab-chat"),
  voice: $("tab-voice"),
  devices: $("tab-devices"),
  settings: $("tab-settings"),
};

const panels = {
  voice: $("voice-panel"),
  devices: $("devices-panel"),
  settings: $("settings-panel"),
};

let currentRate = "+12%";
let busy = false;


// ============================================================
// SMOKE ALERT STATE
// ============================================================

let lastSmokeAlertId = 0;
let smokePollingStarted = false;
let smokeAlarmSoundTimer = null;   // repeats the beep while alarm_active stays true

// ============================================================
// NOTIFICATION PERMISSION
// ============================================================
//
// Browser Notification popups need a secure context (HTTPS) — most
// mobile browsers silently refuse them on a plain http://<lan-ip>:8000
// origin (only "localhost" is exempt). We still ask for permission (it
// costs nothing and works fine if you later put IRIS behind HTTPS), but
// we do NOT rely on it — see showSmokeAlertFallback() below, which is
// the alert path that actually works on every device/browser regardless
// of HTTPS.
//
function requestNotificationPermission() {

  if (!("Notification" in window)) {
    return;
  }

  if (Notification.permission === "default") {
    Notification.requestPermission().catch(() => {});
  }
}

requestNotificationPermission();


// ============================================================
// IRIS CORE STATE
// ============================================================

function setState(state) {

  if (core) {
    core.className = String(state).toLowerCase();
  }

  if (stateLabel) {
    stateLabel.textContent = state;
  }
}

setState("IDLE");


// ============================================================
// SERVER STATUS
// ============================================================

async function refreshStatus() {

  if (!statusPill) return;

  try {

    const response = await fetch(
      API + "/api/status",
      {
        method: "GET",
        cache: "no-store",
        headers: {
          "Accept": "application/json"
        }
      }
    );

    if (!response.ok) {
      throw new Error(
        "Server returned HTTP " + response.status
      );
    }

    const data = await response.json();

    statusPill.classList.remove("offline");

    if (data.groq_connected) {

      statusPill.textContent = "ONLINE";

    } else {

      statusPill.textContent = "NO API KEY";
      statusPill.classList.add("offline");
    }

  } catch (error) {

    statusPill.textContent = "OFFLINE";
    statusPill.classList.add("offline");

    console.error(
      "IRIS status error:",
      error
    );
  }
}


// First status check immediately.
refreshStatus();

// Continue checking every 10 seconds.
setInterval(
  refreshStatus,
  10000
);


// ============================================================
// TABS
// ============================================================

function showTab(name) {

  Object.values(tabs).forEach(
    (button) => {

      if (button) {
        button.classList.remove("active");
      }

    }
  );


  Object.values(panels).forEach(
    (panel) => {

      if (panel) {
        panel.classList.remove("active");
      }

    }
  );


  if (log) {

    log.style.display =
      name === "chat" ? "flex" : "none";
  }


  const inputBar =
    $("input-bar");


  if (inputBar) {

    inputBar.style.display =
      name === "voice" ? "none" : "flex";
  }


  if (tabs[name]) {
    tabs[name].classList.add("active");
  }


  if (panels[name]) {
    panels[name].classList.add("active");
  }


  if (name === "devices") {
    loadDevices();
  }


  if (name === "settings") {
    loadVoices();
  }
}


if (tabs.chat) {

  tabs.chat.onclick =
    () => showTab("chat");
}


if (tabs.voice) {

  tabs.voice.onclick =
    () => showTab("voice");
}


if (tabs.devices) {

  tabs.devices.onclick =
    () => showTab("devices");
}


if (tabs.settings) {

  tabs.settings.onclick =
    () => showTab("settings");
}


// ============================================================
// CHAT LOG
// ============================================================

function addMessage(
  sender,
  text,
  cls
) {

  if (!log) return;


  const div =
    document.createElement("div");

  div.className =
    "msg " + cls;


  if (
    cls !== "system" &&
    cls !== "ops"
  ) {

    const senderEl =
      document.createElement("div");

    senderEl.className =
      "sender";

    senderEl.textContent =
      sender;

    div.appendChild(senderEl);
  }


  const bubble =
    document.createElement("div");

  bubble.className =
    "bubble";

  bubble.textContent =
    text;

  div.appendChild(bubble);

  log.appendChild(div);

  log.scrollTop =
    log.scrollHeight;
}


// ============================================================
// CHAT
// ============================================================

async function sendToIris(
  message,
  { speak = false } = {}
) {

  if (busy) return;

  if (!message || !message.trim()) {
    return;
  }

  busy = true;


  addMessage(
    "You",
    message,
    "user"
  );


  setState("THINKING");


  try {

    const response =
      await fetch(
        API + "/api/chat",
        {
          method: "POST",

          headers: {
            "Content-Type":
              "application/json",
            "Accept":
              "application/json"
          },

          body: JSON.stringify({
            message: message
          })
        }
      );


    let data = {};

    try {

      data =
        await response.json();

    } catch (_) {}


    if (!response.ok) {

      throw new Error(
        data.detail ||
        data.message ||
        "Server error " +
          response.status
      );
    }


    addMessage(
      "IRIS",
      data.reply || "",
      "iris"
    );


    if (Array.isArray(data.ops)) {

      data.ops.forEach(
        (op) => {

          addMessage(
            "",
            String(op),
            "ops"
          );

        }
      );
    }


    if (speak) {

      await speakText(
        data.reply || ""
      );

    } else {

      setState("IDLE");
    }


  } catch (error) {

    console.error(
      "Chat error:",
      error
    );


    addMessage(
      "",
      "Connection problem — couldn't reach IRIS: " +
        error.message,
      "system"
    );


    setState("IDLE");

  } finally {

    busy = false;
  }
}


// ============================================================
// SEND BUTTON
// ============================================================

if (sendBtn) {

  sendBtn.onclick = () => {

    if (!textInput) return;


    const value =
      textInput.value.trim();


    if (!value) return;


    textInput.value =
      "";


    sendToIris(value);
  };
}


// ============================================================
// ENTER KEY
// ============================================================

if (textInput) {

  textInput.addEventListener(
    "keydown",
    (event) => {

      if (event.key === "Enter") {

        event.preventDefault();


        if (
          sendBtn &&
          !sendBtn.disabled
        ) {

          sendBtn.click();
        }
      }
    }
  );
}


// ============================================================
// TEXT TO SPEECH
// ============================================================

async function speakText(text) {

  setState("SPEAKING");


  try {

    const response =
      await fetch(
        API + "/api/tts",
        {
          method: "POST",

          headers: {
            "Content-Type":
              "application/json"
          },

          body: JSON.stringify({
            text: text,
            rate: currentRate
          })
        }
      );


    if (!response.ok) {

      let message =
        "TTS failed";

      try {

        const data =
          await response.json();

        message =
          data.detail ||
          data.message ||
          message;

      } catch (_) {}


      throw new Error(
        message
      );
    }


    const blob =
      await response.blob();


    const url =
      URL.createObjectURL(blob);


    const audio =
      new Audio(url);


    await new Promise(
      (resolve) => {

        audio.onended =
          resolve;

        audio.onerror =
          resolve;


        audio.play()
          .catch(
            (error) => {

              console.warn(
                "Audio playback failed:",
                error
              );

              resolve();
            }
          );
      }
    );


    URL.revokeObjectURL(url);


  } catch (error) {

    console.error(
      "TTS error:",
      error
    );


    addMessage(
      "",
      "Voice playback unavailable — showing text only.",
      "system"
    );

  } finally {

    setState("IDLE");
  }
}


// ============================================================
// VOICE RECOGNITION
// ============================================================

const SpeechRecognition =
  window.SpeechRecognition ||
  window.webkitSpeechRecognition;


let recognizer = null;


if (SpeechRecognition) {

  recognizer =
    new SpeechRecognition();


  recognizer.lang =
    "en-US";


  recognizer.interimResults =
    false;


  recognizer.maxAlternatives =
    1;


  recognizer.onstart =
    () => {

      setState("LISTENING");

      if (micBtn) {
        micBtn.classList.add(
          "listening"
        );
      }
    };


  recognizer.onresult =
    (event) => {

      const text =
        event.results[0][0]
          .transcript;


      if (text && text.trim()) {

        sendToIris(
          text.trim(),
          {
            speak: true
          }
        );
      }
    };


  recognizer.onerror =
    (event) => {

      if (micBtn) {

        micBtn.classList.remove(
          "listening"
        );
      }


      setState("IDLE");


      if (
        event.error ===
          "not-allowed" ||
        event.error ===
          "permission-denied"
      ) {

        addMessage(
          "",
          "Microphone permission denied — you can still use Chat mode.",
          "system"
        );

      } else {

        addMessage(
          "",
          "Didn't catch that — tap the mic and try again.",
          "system"
        );
      }
    };


  recognizer.onend =
    () => {

      if (micBtn) {

        micBtn.classList.remove(
          "listening"
        );
      }


      if (
        stateLabel &&
        (
          stateLabel.textContent ===
            "LISTENING" ||
          stateLabel.textContent ===
            "listening"
        )
      ) {

        setState("IDLE");
      }
    };

} else {

  const voiceHint =
    $("voice-hint");


  if (voiceHint) {

    voiceHint.textContent =
      "Voice input isn't supported in this browser — use Chat mode instead.";
  }


  if (micBtn) {
    micBtn.disabled = true;
  }
}


// ============================================================
// MICROPHONE BUTTON
// ============================================================

if (micBtn) {

  micBtn.onclick = () => {

    if (!recognizer || busy) {
      return;
    }


    try {

      recognizer.start();

    } catch (error) {

      console.warn(
        "Speech recognition start error:",
        error
      );


      try {
        recognizer.stop();
      } catch (_) {}


      micBtn.classList.remove(
        "listening"
      );


      setState("IDLE");
    }
  };
}


// ============================================================
// DEVICES
// ============================================================

async function loadDevices() {

  if (!panels.devices) {
    return;
  }


  panels.devices.innerHTML = `
    <div style="
      color:var(--dim);
      font-size:13px;
      padding:10px;
    ">
      Loading devices…
    </div>
  `;


  try {

    const response =
      await fetch(
        API + "/api/devices",
        {
          method: "GET",
          cache: "no-store",
          headers: {
            "Accept":
              "application/json"
          }
        }
      );


    let data = {};


    try {

      data =
        await response.json();

    } catch (_) {}


    if (!response.ok) {

      throw new Error(
        data.detail ||
        "Failed to load devices"
      );
    }


    console.log("Devices API response:", data);


    /*
     * Your server.py returns:
     *
     * {
     *   "devices": [
     *     {
     *       "id": "room_light",
     *       "name": "Light",
     *       "type": "light"
     *     },
     *     {
     *       "id": "smoke_buzzer",
     *       "name": "Buzzer",
     *       "type": "buzzer"
     *     },
     *     {
     *       "id": "smoke_sensor",
     *       "type": "smoke_sensor"
     *     },
     *     {
     *       "id": "dc_fan",
     *       "name": "Fan",
     *       "type": "fan"
     *     }
     *   ]
     * }
     *
     * Smoke sensor is intentionally NOT shown
     * as a manually controlled device.
     */


    const allDevices =
      Array.isArray(data.devices)
        ? data.devices
        : [];


    const devices =
      allDevices.filter(
        (device) => {

          const type =
            String(
              device.type || ""
            ).toLowerCase();


          return (
            type === "light" ||
            type === "buzzer" ||
            type === "fan"
          );
        }
      );


    if (!devices.length) {

      panels.devices.innerHTML = `
        <div style="
          color:var(--dim);
          font-size:13px;
          padding:10px;
        ">
          No Light, Buzzer or Fan devices configured.
        </div>
      `;

      return;
    }


    panels.devices.innerHTML =
      "";


    devices.forEach(
      (device) => {
        try {
          createDeviceCard(device);
        } catch (cardError) {
          // A bad single device shouldn't blank the whole panel — log it
          // and keep rendering the rest.
          console.error("Device card error:", device, cardError);
        }
      }
    );

    if (!panels.devices.children.length) {
      // Every card failed to render — surface that instead of leaving
      // a silent blank panel.
      panels.devices.innerHTML = `
        <div style="
          color:var(--red);
          font-size:13px;
          padding:10px;
        ">
          Devices were found but couldn't be displayed. Check the
          browser console for details.
        </div>
      `;
    }

  } catch (error) {

    console.error(
      "Device loading error:",
      error
    );


    panels.devices.innerHTML = `
      <div style="
        color:var(--red);
        font-size:13px;
        padding:10px;
      ">
        Couldn't reach IRIS server.
        <br><br>
        <small>
          ${escapeHtml(error.message)}
        </small>
      </div>
    `;
  }
}


// ============================================================
// ESCAPE HTML
// ============================================================

function escapeHtml(value) {

  return String(value)
    .replace(
      /&/g,
      "&amp;"
    )
    .replace(
      /</g,
      "&lt;"
    )
    .replace(
      />/g,
      "&gt;"
    )
    .replace(
      /"/g,
      "&quot;"
    )
    .replace(
      /'/g,
      "&#039;"
    );
}


// ============================================================
// DEVICE CARD
// ============================================================

function createDeviceCard(device) {

  const row =
    document.createElement("div");


  row.className =
    "device-row";


  const type =
    String(
      device.type || ""
    ).toLowerCase();


  const currentState =
    device.state ||
    device.status ||
    device.initial_state ||
    (
      type === "fan"
        ? "stopped"
        : "off"
    );


  let icon =
    "💡";


  let defaultName =
    "Light";


  if (type === "buzzer") {

    icon =
      "🔔";

    defaultName =
      "Buzzer";

  } else if (type === "fan") {

    icon =
      "🌀";

    defaultName =
      "Fan";

  } else if (type === "light") {

    icon =
      "💡";

    defaultName =
      "Light";
  }


  row.innerHTML = `

    <div class="device-info">

      <div class="device-icon">
        ${icon}
      </div>

      <div>

        <div class="name">
          ${escapeHtml(
            device.name ||
            defaultName
          )}
        </div>

        <div class="room device-status">

          ${escapeHtml(
            device.room ||
            "Room"
          )}

          ·

          <span class="device-state">
            ${escapeHtml(
              currentState
            )}
          </span>

        </div>

      </div>

    </div>

    <div class="actions device-actions">
    </div>
  `;


  const actions =
    row.querySelector(
      ".device-actions"
    );


  const status =
    row.querySelector(
      ".device-state"
    );


  if (!actions) {
    return;
  }


  // ==========================================================
  // LIGHT
  // ==========================================================

  if (type === "light") {

    const isOn =
      String(currentState).toLowerCase() === "on";

    const toggle =
      createToggleSwitch(
        isOn,
        "Toggle Light"
      );

    actions.appendChild(toggle.wrapper);

    toggle.input.onchange =
      () => {

        controlDevice(
          device,
          toggle.input.checked ? "on" : "off",
          row,
          status,
          toggle
        );
      };
  }


  // ==========================================================
  // BUZZER
  // ==========================================================

  else if (type === "buzzer") {

    const isOn =
      String(currentState).toLowerCase() === "on";

    const toggle =
      createToggleSwitch(
        isOn,
        "Toggle Buzzer"
      );

    actions.appendChild(toggle.wrapper);

    toggle.input.onchange =
      () => {

        controlDevice(
          device,
          toggle.input.checked ? "on" : "off",
          row,
          status,
          toggle
        );
      };
  }


  // ==========================================================
  // FAN
  // ==========================================================

  else if (type === "fan") {

    /*
     * FAN ON/OFF
     *
     * Your current IoT backend uses:
     *
     * forward
     * backward
     * stop
     *
     * Therefore:
     *
     * ON  -> forward
     * OFF -> stop
     *
     * The main toggle handles ON/OFF; Reverse and Stop stay as small
     * buttons alongside it for the extra fan-specific controls.
     */

    const isOn =
      !["stopped", "stop", "off"].includes(
        String(currentState).toLowerCase()
      );

    const toggle =
      createToggleSwitch(
        isOn,
        "Toggle Fan"
      );

    actions.appendChild(toggle.wrapper);

    toggle.input.onchange =
      () => {

        controlDevice(
          device,
          toggle.input.checked ? "forward" : "stop",
          row,
          status,
          toggle
        );
      };
  }


  // The card is fully built at this point (icon, name, room, state,
  // and every button wired up) but was never actually inserted into
  // the page — that's the bug that made every device silently vanish.
  panels.devices.appendChild(row);
}


// ============================================================
// CREATE TOGGLE SWITCH
// ============================================================

function createToggleSwitch(initiallyOn, title) {

  const wrapper = document.createElement("label");
  wrapper.className = "toggle-switch";
  wrapper.title = title;

  const input = document.createElement("input");
  input.type = "checkbox";
  input.checked = !!initiallyOn;

  const slider = document.createElement("span");
  slider.className = "toggle-slider";

  wrapper.appendChild(input);
  wrapper.appendChild(slider);

  return { wrapper, input };
}


// ============================================================
// CREATE BUTTON
// ============================================================

function createButton(
  text,
  title
) {

  const button =
    document.createElement(
      "button"
    );


  button.type =
    "button";


  button.textContent =
    text;


  button.title =
    title;


  return button;
}


// ============================================================
// DEVICE CONTROL
// ============================================================

async function controlDevice(
  device,
  action,
  row,
  status,
  toggle
) {

  if (!device || !device.id) {

    console.error(
      "Invalid device:",
      device
    );

    return;
  }


  const buttons =
    row.querySelectorAll(
      ".actions button"
    );


  buttons.forEach(
    (button) => {

      button.disabled =
        true;
    }
  );

  if (toggle) {
    toggle.input.disabled = true;
  }


  if (status) {

    status.textContent =
      "sending…";
  }


  try {

    /*
     * CURRENT server.py endpoint:
     *
     * POST
     * /api/devices/{device_id}/command
     *
     * Body:
     *
     * {
     *   "action": "on"
     * }
     *
     * or:
     *
     * {
     *   "action": "off"
     * }
     *
     * or:
     *
     * {
     *   "action": "forward"
     * }
     *
     * {
     *   "action": "backward"
     * }
     *
     * {
     *   "action": "stop"
     * }
     */


    const endpoint =
      API +
      "/api/devices/" +
      encodeURIComponent(
        device.id
      ) +
      "/command";


    const response =
      await fetch(
        endpoint,
        {
          method: "POST",

          headers: {
            "Content-Type":
              "application/json",

            "Accept":
              "application/json"
          },

          body:
            JSON.stringify({
              action: action
            })
        }
      );


    let data = {};


    try {

      data =
        await response.json();

    } catch (_) {

      data = {};
    }


    if (!response.ok) {

      throw new Error(
        data.detail ||
        data.message ||
        data.error ||
        "Device command failed (HTTP " +
          response.status +
          ")"
      );
    }


    // ========================================================
    // DISPLAY STATE
    // ========================================================

    let displayState =
      action;


    if (action === "forward") {

      displayState =
        "on";

    } else if (
      action === "backward"
    ) {

      displayState =
        "reverse";

    } else if (
      action === "stop"
    ) {

      displayState =
        "off";
    }


    if (status) {

      status.textContent =
        displayState;
    }


    // ========================================================
    // IRIS OPERATION MESSAGE
    // ========================================================

    const deviceName =
      device.name ||
      device.type ||
      "Device";


    let actionText =
      action;


    if (action === "forward") {

      actionText =
        "ON";

    } else if (
      action === "backward"
    ) {

      actionText =
        "reverse";

    } else if (
      action === "stop"
    ) {

      actionText =
        "OFF";
    }


    addMessage(
      "",
      `${deviceName} ${actionText}.`,
      "ops"
    );


  } catch (error) {

    console.error(
      "Device command error:",
      error
    );


    if (status) {

      status.textContent =
        "ERROR";
    }

    // The command was refused (e.g. smoke-alarm lockout) — snap the
    // switch back to reflect reality instead of showing an ON state
    // that never actually happened.
    if (toggle) {
      toggle.input.checked = !toggle.input.checked;
    }


    addMessage(
      "",
      `Couldn't control ${
        device.name ||
        device.type ||
        "device"
      }: ${error.message}`,
      "system"
    );


  } finally {

    buttons.forEach(
      (button) => {

        button.disabled =
          false;
      }
    );

    if (toggle) {
      toggle.input.disabled = false;
    }
  }
}


// ============================================================
// SMOKE MONITOR
// ============================================================
//
// server.py:
//
// GET /api/smoke-alerts?since=<id>
//
// The server only creates an alert when:
//
// normal <= threshold
//        ↓
// smoke > threshold
//        ↓
// ONE ALERT
//
// No repeated alert while value remains high.
//
// ============================================================

async function pollSmokeAlerts() {

  try {

    const response =
      await fetch(
        API +
          "/api/smoke-alerts?since=" +
          encodeURIComponent(
            lastSmokeAlertId
          ),
        {
          method: "GET",
          cache: "no-store",
          headers: {
            "Accept":
              "application/json"
          }
        }
      );


    if (!response.ok) {

      throw new Error(
        "Smoke API HTTP " +
          response.status
      );
    }


    const data =
      await response.json();


    // ========================================================
    // UPDATE ALERT ID
    // ========================================================

    if (
      typeof data.latest_id ===
        "number"
    ) {

      lastSmokeAlertId =
        data.latest_id;
    }


    // ========================================================
    // DISPLAY NEW ALERTS
    // ========================================================

    if (
      Array.isArray(data.alerts)
    ) {

      data.alerts.forEach(
        (alert) => {

          if (!alert) {
            return;
          }


          addMessage(
            "",
            alert.message ||
              "⚠️ Smoke detected!",
            "system"
          );


          /*
           * If the page supports browser notifications,
           * try to show one.
           */
          showSmokeNotification(
            alert.message ||
              "⚠️ Smoke detected!"
          );

          // Works regardless of HTTPS/notification permission — this is
          // the alert path that actually reaches you on a phone.
          showSmokeAlertFallback(
            alert.message ||
              "⚠️ Smoke detected!"
          );
        }
      );
    }


    // ========================================================
    // OPTIONAL STATUS DISPLAY
    // ========================================================

    if (
      data.alarm_active === true
    ) {

      /*
       * Do not change the main ONLINE/OFFLINE pill.
       * Smoke alarm is handled separately.
       *
       * We can show a temporary state on the IRIS core.
       */
      if (
        stateLabel &&
        stateLabel.textContent ===
          "IDLE"
      ) {

        setState("ALERT");
      }

      // Keep sounding every 2.5s for as long as smoke stays above
      // threshold — not just once on the rising edge.
      startSmokeAlarmSound();

    } else {

      if (
        stateLabel &&
        stateLabel.textContent ===
          "ALERT"
      ) {

        setState("IDLE");
      }

      // Smoke is back to normal — hide the fallback banner and stop the
      // repeating alarm sound right away instead of waiting for a timer.
      // This is the real source of truth (the ESP32 reading).
      hideSmokeAlertFallback();
      stopSmokeAlarmSound();
    }


  } catch (error) {

    /*
     * Smoke polling failure must NOT make the
     * whole application look offline.
     */
    console.warn(
      "Smoke monitor polling error:",
      error
    );
  }
}


// ============================================================
// START SMOKE POLLING
// ============================================================

function startSmokePolling() {

  if (smokePollingStarted) {
    return;
  }


  smokePollingStarted =
    true;


  /*
   * Poll immediately.
   */
  pollSmokeAlerts();


  /*
   * Then every 2 seconds,
   * matching server.py documentation.
   */
  setInterval(
    pollSmokeAlerts,
    2000
  );
}


startSmokePolling();


// ============================================================
// BROWSER SMOKE NOTIFICATION
// ============================================================

async function showSmokeNotification(
  message
) {

  /*
   * Notification permission must be granted by
   * the user. We do NOT automatically request it.
   */
  if (
    !("Notification" in window)
  ) {
    return;
  }


  if (
    Notification.permission !==
      "granted"
  ) {
    return;
  }


  try {

    new Notification(
      "IRIS Smoke Warning",
      {
        body: message,
        tag: "iris-smoke-warning"
      }
    );

  } catch (error) {

    console.warn(
      "Browser notification failed:",
      error
    );
  }
}


// ============================================================
// SMOKE ALERT FALLBACK  (works with no HTTPS, no permission prompt)
// ============================================================
//
// Real OS Notification popups need a secure context, which a plain
// http://<lan-ip>:8000 origin doesn't have on most mobile browsers. This
// fallback is what actually gets your attention on a phone instead:
//   - a full-width red banner across the top of the app
//   - a vibration pulse (Android — iOS Safari doesn't support this API)
//   - a short beep via the Web Audio API (no audio file needed)
//
function showSmokeAlertFallback(message) {

  const banner = getSmokeAlertBanner();

  banner.textContent = message;
  banner.classList.add("show");

  // Safety-net only: normally hideSmokeAlertFallback() (called when
  // alarm_active flips back to false) clears it immediately. This timer
  // just guarantees it can't get stuck forever if a poll is ever missed.
  clearTimeout(showSmokeAlertFallback._hideTimer);
  showSmokeAlertFallback._hideTimer = setTimeout(() => {
    banner.classList.remove("show");
  }, 30000);

  playSmokeAlertBeep();
}

function hideSmokeAlertFallback() {
  clearTimeout(showSmokeAlertFallback._hideTimer);
  const banner = document.getElementById("smoke-alert-banner");
  if (banner) {
    banner.classList.remove("show");
  }
}

function getSmokeAlertBanner() {
  let banner = document.getElementById("smoke-alert-banner");
  if (!banner) {
    banner = document.createElement("div");
    banner.id = "smoke-alert-banner";
    document.body.appendChild(banner);
  }
  return banner;
}

// ============================================================
// SMOKE ALERT BEEP  (single pulse — vibration + tone)
// ============================================================
//
// Factored out of showSmokeAlertFallback so the repeating alarm loop
// below can reuse the exact same pulse, instead of only sounding once
// per rising edge.
//
function playSmokeAlertBeep() {

  // ---- vibration (Android Chrome; no-op elsewhere) ----
  if ("vibrate" in navigator) {
    try {
      navigator.vibrate([200, 100, 200, 100, 200]);
    } catch (_) {}
  }

  // ---- beep (Web Audio API — no audio file dependency) ----
  try {
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    if (AudioCtx) {
      const ctx = new AudioCtx();
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = "square";
      osc.frequency.value = 880;
      gain.gain.value = 0.15;
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.start();
      setTimeout(() => {
        osc.stop();
        ctx.close();
      }, 500);
    }
  } catch (_) {}
}

// ============================================================
// REPEATING SMOKE ALARM  (keeps sounding until smoke clears)
// ============================================================

function startSmokeAlarmSound() {
  if (smokeAlarmSoundTimer) {
    return;   // already running
  }
  playSmokeAlertBeep();   // sound immediately, don't wait for the first interval
  smokeAlarmSoundTimer = setInterval(playSmokeAlertBeep, 2500);
}

function stopSmokeAlarmSound() {
  if (smokeAlarmSoundTimer) {
    clearInterval(smokeAlarmSoundTimer);
    smokeAlarmSoundTimer = null;
  }
}



// ============================================================
// SETTINGS — VOICES
// ============================================================

async function loadVoices() {

  try {

    const response =
      await fetch(
        API + "/api/voices",
        {
          method: "GET",
          cache: "no-store",
          headers: {
            "Accept":
              "application/json"
          }
        }
      );


    if (!response.ok) {

      throw new Error(
        "Voice API HTTP " +
          response.status
      );
    }


    const data =
      await response.json();


    fillSelect(
      "voice-select-female",
      data.female || [],
      data.current
    );


    fillSelect(
      "voice-select-male",
      data.male || [],
      data.current
    );


  } catch (error) {

    console.error(
      "Voice loading error:",
      error
    );
  }
}


// ============================================================
// FILL VOICE SELECT
// ============================================================

function fillSelect(
  id,
  options,
  current
) {

  const select =
    $(id);


  if (!select) {
    return;
  }


  select.innerHTML =
    "";


  options.forEach(
    (label) => {

      const option =
        document.createElement(
          "option"
        );


      option.value =
        label;


      option.textContent =
        String(label)
          .split(" — ")[0];


      if (
        label === current
      ) {

        option.selected =
          true;
      }


      select.appendChild(
        option
      );
    }
  );
}


// ============================================================
// VOICE SELECTION
// ============================================================

[
  "voice-select-female",
  "voice-select-male"
].forEach(
  (id) => {

    const select =
      $(id);


    if (!select) {
      return;
    }


    select.addEventListener(
      "change",
      async (event) => {

        try {

          const label =
            event.target.value;


          const response =
            await fetch(
              API +
                "/api/voice/select?label=" +
                encodeURIComponent(
                  label
                ),
              {
                method: "POST"
              }
            );


          if (!response.ok) {

            throw new Error(
              "Voice selection failed"
            );
          }


          console.log(
            "Voice selected:",
            label
          );


        } catch (error) {

          console.error(
            "Voice selection error:",
            error
          );
        }
      }
    );
  }
);


// ============================================================
// SPEAKING RATE
// ============================================================

document
  .querySelectorAll(
    ".rate-row button"
  )
  .forEach(
    (button) => {

      button.onclick =
        () => {

          document
            .querySelectorAll(
              ".rate-row button"
            )
            .forEach(
              (otherButton) => {

                otherButton.classList.remove(
                  "active"
                );
              }
            );


          button.classList.add(
            "active"
          );


          if (
            button.dataset &&
            button.dataset.rate
          ) {

            currentRate =
              button.dataset.rate;
          }
        };
    }
  );


// ============================================================
// GROQ API KEY
// ============================================================

const saveKeyBtn =
  $("save-key-btn");


if (saveKeyBtn) {

  saveKeyBtn.onclick =
    async () => {

      const keyInput =
        $("api-key-input");


      if (!keyInput) {
        return;
      }


      const key =
        keyInput.value.trim();


      if (!key) {

        addMessage(
          "",
          "Please enter an API key.",
          "system"
        );

        return;
      }


      saveKeyBtn.disabled =
        true;


      try {

        const response =
          await fetch(
            API +
              "/api/settings/api-key",
            {
              method: "POST",

              headers: {
                "Content-Type":
                  "application/json",

                "Accept":
                  "application/json"
              },

              body:
                JSON.stringify({
                  api_key: key
                })
            }
          );


        let data = {};


        try {

          data =
            await response.json();

        } catch (_) {}


        if (!response.ok) {

          throw new Error(
            data.detail ||
            "Could not save key"
          );
        }


        keyInput.value =
          "";


        addMessage(
          "",
          "API key saved.",
          "system"
        );


        refreshStatus();


      } catch (error) {

        console.error(
          "API key error:",
          error
        );


        addMessage(
          "",
          "Could not save API key: " +
            error.message,
          "system"
        );


      } finally {

        saveKeyBtn.disabled =
          false;
      }
    };
}


// ============================================================
// INITIAL LOAD
// ============================================================

/*
 * Load devices immediately so the Devices panel is ready.
 */
if (panels.devices) {
  loadDevices();
}


/*
 * Load voices immediately if the settings elements exist.
 */
if (
  $("voice-select-female") ||
  $("voice-select-male")
) {

  loadVoices();
}


// ============================================================
// WELCOME MESSAGE
// ============================================================

addMessage(
  "IRIS",
  "Hi! I'm IRIS. Ask me anything, or switch to Voice mode to talk.",
  "iris"
);


// ============================================================
// FINAL STARTUP MESSAGE
// ============================================================

console.log(
  "IRIS PWA client started."
);

console.log(
  "IRIS API:",
  window.location.origin
);

console.log(
  "ESP32 is controlled through the IRIS FastAPI server."
);
// ============================================================
// ORB ANIMATION PATCH — cyan/purple theme + animated core
// ============================================================
// Paste this block near the TOP of app.js (right after the
// `const core = $("core");` line and other element lookups),
// or simply append it at the very end of app.js — it only
// depends on #core already existing in the DOM.
// ============================================================

(function setupAnimatedOrb() {
  const coreEl = document.getElementById("core");
  if (!coreEl) return;

  // Inject the waveform bars once.
  if (!coreEl.querySelector(".wave-bars")) {
    const bars = document.createElement("div");
    bars.className = "wave-bars";
    for (let i = 0; i < 9; i++) {
      const span = document.createElement("span");
      bars.appendChild(span);
    }
    coreEl.appendChild(bars);
  }

  // Wrap setState so the orb visually reacts to IRIS's state
  // (listening / thinking / speaking / alert / idle), the same
  // way the desktop app's canvas orb changes color and speed.
  const originalSetState = window.setState;
  if (typeof originalSetState === "function") {
    window.setState = function (state) {
      originalSetState(state);
      const normalized = String(state).toLowerCase();
      coreEl.classList.remove("listening", "thinking", "speaking", "alert", "idle");
      if (["listening", "thinking", "speaking", "alert"].includes(normalized)) {
        coreEl.classList.add(normalized);
      } else {
        coreEl.classList.add("idle");
      }
    };
  }
})();