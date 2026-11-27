"""
IRIS IoT Controller
===================

Supports:
    - HTTP devices
    - MQTT devices
    - WebSocket devices

Fan actions:
    forward
    backward
    stop

Standard actions:
    on
    off
    toggle
    open
    close

This file is independent of the IRIS UI.
"""

import json
import os
import time
import queue
import re


# ================================================================
# OPTIONAL DEPENDENCIES
# ================================================================

try:
    import requests
    _HTTP_OK = True
except ImportError:
    requests = None
    _HTTP_OK = False


try:
    import paho.mqtt.client as mqtt
    _MQTT_OK = True
except ImportError:
    mqtt = None
    _MQTT_OK = False


try:
    import websocket
    _WS_OK = True
except ImportError:
    websocket = None
    _WS_OK = False


# ================================================================
# ACTION SYNONYMS
# ================================================================
#
# IMPORTANT:
# This MUST be ACTION_SYNONYMS.
# The previous file had a typo:
#
#     CTION_SYNONYMS
#
# which caused the fan command to fail.
#

ACTION_SYNONYMS = {

    # ------------------------------------------------------------
    # Standard ON
    # ------------------------------------------------------------

    "on": "on",
    "turn on": "on",
    "switch on": "on",
    "power on": "on",
    "start": "on",

    # ------------------------------------------------------------
    # Standard OFF
    # ------------------------------------------------------------

    "off": "off",
    "turn off": "off",
    "switch off": "off",
    "power off": "off",

    # ------------------------------------------------------------
    # FAN
    # ------------------------------------------------------------

    "forward": "forward",
    "fan forward": "forward",
    "move forward": "forward",
    "rotate forward": "forward",
    "run forward": "forward",

    "backward": "backward",
    "fan backward": "backward",
    "move backward": "backward",
    "rotate backward": "backward",
    "run backward": "backward",

    "stop": "stop",
    "fan stop": "stop",
    "stop fan": "stop",
    "stop the fan": "stop",

    # ------------------------------------------------------------
    # DOORS / LOCKS
    # ------------------------------------------------------------

    "open": "open",
    "unlock": "open",

    "close": "close",
    "lock": "close",
    "shut": "close",

    # ------------------------------------------------------------
    # GENERIC
    # ------------------------------------------------------------

    "toggle": "toggle",
}


# ================================================================
# DEVICE
# ================================================================

class Device:

    def __init__(self, cfg):

        self.id = cfg["id"]

        self.name = cfg["name"]

        self.room = cfg.get("room", "")

        self.type = cfg.get(
            "type",
            "generic"
        )

        self.protocol = cfg.get(
            "protocol",
            "http"
        )

        self.cfg = cfg

        self.state = cfg.get(
            "initial_state",
            "unknown"
        )


    def to_dict(self):

        return {
            "id": self.id,
            "name": self.name,
            "room": self.room,
            "type": self.type,
            "protocol": self.protocol,
            "state": self.state,
        }


# ================================================================
# IOT CONTROLLER
# ================================================================

class IoTController:

    def __init__(
        self,
        devices_file,
        mqtt_broker=None,
        mqtt_port=1883,
        mqtt_user=None,
        mqtt_pass=None,
    ):

        self.devices = {}

        self.devices_file = devices_file

        self._mqtt = None

        self._mqtt_events = queue.Queue()

        self._config = {}

        self._load_devices()

        broker = (
            mqtt_broker
            or self._config.get("mqtt_broker")
        )

        port = (
            mqtt_port
            or self._config.get(
                "mqtt_port",
                1883
            )
        )

        # Only initialize MQTT if there are MQTT devices.
        if (
            _MQTT_OK
            and broker
            and any(
                d.protocol == "mqtt"
                for d in self.devices.values()
            )
        ):

            self._init_mqtt(
                broker,
                port,
                mqtt_user,
                mqtt_pass,
            )


    # ============================================================
    # LOAD DEVICES
    # ============================================================

    def _load_devices(self):

        self._config = {}

        if not os.path.isfile(
            self.devices_file
        ):
            print(
                f"[IoT] devices.json not found: "
                f"{self.devices_file}"
            )
            return

        try:

            with open(
                self.devices_file,
                "r",
                encoding="utf-8"
            ) as f:

                self._config = json.load(f)

        except Exception as e:

            print(
                f"[IoT] Failed to load devices.json: {e}"
            )

            return

        devices = self._config.get(
            "devices",
            []
        )

        for cfg in devices:

            try:

                device = Device(cfg)

                self.devices[
                    device.id
                ] = device

            except Exception as e:

                print(
                    f"[IoT] Invalid device configuration: "
                    f"{e}"
                )


        print(
            f"[IoT] Loaded {len(self.devices)} device(s)."
        )


    # ============================================================
    # RELOAD
    # ============================================================

    def reload_devices(self):

        self.devices.clear()

        self._load_devices()


    # ============================================================
    # MQTT
    # ============================================================

    def _init_mqtt(
        self,
        broker,
        port,
        user,
        password,
    ):

        if not _MQTT_OK:

            print(
                "[IoT] paho-mqtt is not installed."
            )

            return


        try:

            if hasattr(
                mqtt,
                "CallbackAPIVersion"
            ):

                self._mqtt = mqtt.Client(
                    mqtt.CallbackAPIVersion.VERSION1
                )

            else:

                self._mqtt = mqtt.Client()


            if user:

                self._mqtt.username_pw_set(
                    user,
                    password
                )


            self._mqtt.on_message = (
                self._on_mqtt_message
            )

            self._mqtt.on_connect = (
                self._on_mqtt_connect
            )


            self._mqtt.connect_async(
                broker,
                port,
                keepalive=30
            )

            self._mqtt.loop_start()

            print(
                f"[IoT] MQTT starting: "
                f"{broker}:{port}"
            )


        except Exception as e:

            print(
                f"[IoT] MQTT connect failed: {e}"
            )

            self._mqtt = None


    def _on_mqtt_connect(
        self,
        client,
        userdata,
        flags,
        rc,
    ):

        if rc != 0:

            print(
                f"[IoT] MQTT connection rejected "
                f"(rc={rc})"
            )

            return


        print(
            "[IoT] MQTT connected."
        )


        for d in self.devices.values():

            if (
                d.protocol == "mqtt"
                and d.cfg.get("state_topic")
            ):

                client.subscribe(
                    d.cfg["state_topic"]
                )


    def _on_mqtt_message(
        self,
        client,
        userdata,
        msg,
    ):

        payload = (
            msg.payload
            .decode(errors="ignore")
            .strip()
        )


        for d in self.devices.values():

            if (
                d.cfg.get("state_topic")
                == msg.topic
            ):

                d.state = payload

                self._mqtt_events.put(
                    (
                        d.id,
                        payload
                    )
                )


    # ============================================================
    # DEVICE LIST
    # ============================================================

    def list_devices(self):

        return [
            d.to_dict()
            for d in self.devices.values()
        ]


    # ============================================================
    # FIND DEVICE
    # ============================================================

    def find_device(self, text):

        text = (
            text
            or ""
        ).lower().strip()


        text_clean = re.sub(
            r"[^a-z0-9_ ]+",
            " ",
            text
        )

        text_clean = re.sub(
            r"\s+",
            " ",
            text_clean
        ).strip()


        # --------------------------------------------------------
        # Exact name / ID
        # --------------------------------------------------------

        for d in self.devices.values():

            name = d.name.lower()

            device_id = (
                d.id
                .lower()
                .replace("_", " ")
            )


            if (
                name
                and name in text_clean
            ):

                return d


            if (
                device_id
                and device_id in text_clean
            ):

                return d


        # --------------------------------------------------------
        # Room + type
        # --------------------------------------------------------

        for d in self.devices.values():

            room = (
                d.room
                .lower()
                .strip()
            )

            dtype = (
                d.type
                .lower()
                .strip()
            )


            if (
                room
                and dtype
                and room in text_clean
                and dtype in text_clean
            ):

                return d


        # --------------------------------------------------------
        # Generic aliases
        # --------------------------------------------------------

        aliases = {

            "light": {
                "light",
                "lights",
                "lamp",
                "led",
                "bulb",
            },

            "buzzer": {
                "buzzer",
                "alarm",
                "beeper",
                "smoke alarm",
            },

            "fan": {
                "fan",
                "ceiling fan",
                "dc fan",
            },

            "relay": {
                "relay",
                "switch",
            },

        }


        for d in self.devices.values():

            words = aliases.get(
                d.type.lower(),
                {d.type.lower()}
            )


            if any(
                word in text_clean
                for word in words
                if word
            ):

                return d


        return None


    # ============================================================
    # ACTION NORMALIZATION
    # ============================================================

    @staticmethod
    def normalize_action(
        phrase
    ):

        phrase = re.sub(
            r"\s+",
            " ",
            (phrase or "")
            .strip()
            .lower()
        )


        if not phrase:
            return ""


        # Exact synonym.
        if phrase in ACTION_SYNONYMS:

            return ACTION_SYNONYMS[
                phrase
            ]


        # Prefix matching.
        for key, value in ACTION_SYNONYMS.items():

            if phrase.startswith(
                key + " "
            ):

                return value


        return phrase


    # ============================================================
    # SEND COMMAND
    # ============================================================

    def send_command(
        self,
        device_id,
        action,
        timeout=3.0,
    ):

        d = self.devices.get(
            device_id
        )


        if not d:

            return (
                False,
                f"I don't have a device called "
                f"'{device_id}'."
            )


        action = self.normalize_action(
            action
        )


        if not action:

            return (
                False,
                "No device action was specified."
            )


        # --------------------------------------------------------
        # FAN SAFETY / VALIDATION
        # --------------------------------------------------------

        if d.type.lower() == "fan":

            allowed = {
                "forward",
                "backward",
                "stop",
                "on",
                "off",
            }


            if action not in allowed:

                return (
                    False,
                    f"Unsupported fan action "
                    f"'{action}'. Use forward, "
                    f"backward, or stop."
                )


            # Map standard ON/OFF to fan actions.
            if action == "on":

                action = "forward"

            elif action == "off":

                action = "stop"


        try:

            if d.protocol == "mqtt":

                return self._send_mqtt(
                    d,
                    action,
                    timeout
                )


            elif d.protocol == "http":

                return self._send_http(
                    d,
                    action,
                    timeout
                )


            elif d.protocol == "websocket":

                return self._send_ws(
                    d,
                    action,
                    timeout
                )


            return (
                False,
                f"{d.name} uses an unsupported "
                f"protocol ({d.protocol})."
            )


        except Exception as e:

            return (
                False,
                f"Couldn't reach {d.name}: {e}"
            )


    # ============================================================
    # MQTT COMMAND
    # ============================================================

    def _send_mqtt(
        self,
        d,
        action,
        timeout,
    ):

        if not (
            _MQTT_OK
            and self._mqtt
        ):

            return (
                False,
                "MQTT isn't set up."
            )


        if not self._mqtt.is_connected():

            return (
                False,
                f"MQTT isn't connected — "
                f"can't reach {d.name}."
            )


        topic = d.cfg.get(
            "command_topic"
        )


        if not topic:

            return (
                False,
                f"No MQTT command topic "
                f"configured for {d.name}."
            )


        result = self._mqtt.publish(
            topic,
            action,
            qos=1
        )


        if result.rc != 0:

            return (
                False,
                f"MQTT command failed "
                f"for {d.name}."
            )


        deadline = (
            time.time()
            + timeout
        )


        while time.time() < deadline:

            try:

                dev_id, payload = (
                    self._mqtt_events.get(
                        timeout=0.2
                    )
                )


                if dev_id == d.id:

                    d.state = payload

                    return (
                        True,
                        f"{d.name} is now "
                        f"{payload}."
                    )


            except queue.Empty:

                continue


        d.state = action


        return (
            True,
            f"Sent '{action}' to "
            f"{d.name}."
        )


    # ============================================================
    # HTTP COMMAND
    # ============================================================

    def _send_http(
        self,
        d,
        action,
        timeout,
    ):

        if not _HTTP_OK:

            return (
                False,
                "The 'requests' package "
                "isn't installed."
            )


        base = (
            d.cfg
            .get("base_url", "")
            .rstrip("/")
        )


        if not base:

            return (
                False,
                f"No HTTP base_url configured "
                f"for {d.name}."
            )


        endpoints = d.cfg.get(
            "endpoints",
            {}
        )


        path = endpoints.get(
            action
        )


        if not path:

            return (
                False,
                f"No endpoint configured for "
                f"'{action}' on {d.name}."
            )


        url = base + path


        print(
            f"[IoT] HTTP GET {url}"
        )


        response = requests.get(
            url,
            timeout=timeout
        )


        response.raise_for_status()


        # --------------------------------------------------------
        # Try JSON response.
        # --------------------------------------------------------

        state = action


        try:

            data = response.json()

            if isinstance(
                data,
                dict
            ):

                # ESP32 fan returns:
                # {"fan":"forward"}
                #
                # ESP32 status returns:
                # {"motor":"forward"}

                if "fan" in data:

                    state = data["fan"]

                elif "motor" in data:

                    state = data["motor"]

                elif "state" in data:

                    state = data["state"]


        except Exception:

            # Plain text response is also valid.
            text = (
                response.text
                .strip()
            )

            if text:

                upper = text.upper()

                if "FORWARD" in upper:

                    state = "forward"

                elif "BACKWARD" in upper:

                    state = "backward"

                elif "STOP" in upper:

                    state = "stopped"

                elif "ON" in upper:

                    state = "on"

                elif "OFF" in upper:

                    state = "off"


        d.state = state


        return (
            True,
            f"{d.name} is now "
            f"{state}."
        )


    # ============================================================
    # WEBSOCKET COMMAND
    # ============================================================

    def _send_ws(
        self,
        d,
        action,
        timeout,
    ):

        if not _WS_OK:

            return (
                False,
                "The 'websocket-client' "
                "package isn't installed."
            )


        ws_url = d.cfg.get(
            "ws_url"
        )


        if not ws_url:

            return (
                False,
                f"No WebSocket URL configured "
                f"for {d.name}."
            )


        ws = websocket.create_connection(
            ws_url,
            timeout=timeout
        )


        try:

            ws.send(
                json.dumps(
                    {
                        "device": d.id,
                        "action": action,
                    }
                )
            )


            ws.settimeout(
                timeout
            )


            reply = json.loads(
                ws.recv()
            )


            state = reply.get(
                "state",
                action
            )


            d.state = state


            return (
                True,
                f"{d.name} is now "
                f"{state}."
            )


        finally:

            ws.close()


    # ============================================================
    # GET DEVICE STATUS
    # ============================================================

    def get_status(
        self,
        device_id
    ):

        d = self.devices.get(
            device_id
        )


        if not d:

            return None


        return d.to_dict()


    # ============================================================
    # REFRESH HTTP STATUS
    # ============================================================

    def refresh_status(
        self,
        device_id,
        timeout=3.0,
    ):

        d = self.devices.get(
            device_id
        )


        if not d:

            return None


        if (
            d.protocol == "http"
            and _HTTP_OK
        ):

            try:

                base = (
                    d.cfg
                    .get("base_url", "")
                    .rstrip("/")
                )


                path = (
                    d.cfg
                    .get("endpoints", {})
                    .get(
                        "status",
                        "/status"
                    )
                )


                response = requests.get(
                    base + path,
                    timeout=timeout
                )


                response.raise_for_status()


                data = response.json()


                # ------------------------------------------------
                # Fan status
                # ------------------------------------------------

                if d.type.lower() == "fan":

                    if "motor" in data:

                        d.state = data[
                            "motor"
                        ]

                    elif "fan" in data:

                        d.state = data[
                            "fan"
                        ]

                # ------------------------------------------------
                # Generic state
                # ------------------------------------------------

                elif "state" in data:

                    d.state = data[
                        "state"
                    ]


            except Exception as e:

                print(
                    f"[IoT] status check failed "
                    f"for {d.name}: {e}"
                )


        return d.to_dict()