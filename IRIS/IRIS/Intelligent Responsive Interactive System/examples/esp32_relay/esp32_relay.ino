/*
  IRIS — ESP32 HTTP Relay Controller
  ──────────────────────────────────
  Exposes simple HTTP endpoints so IRIS (via iot/controller.py, protocol:
  "http") can turn an appliance on/off and check its status:

    GET /relay/on      -> turns the relay ON,  returns {"state":"on"}
    GET /relay/off     -> turns the relay OFF, returns {"state":"off"}
    GET /status        -> returns {"state":"on"|"off"}

  Matches this devices.json entry:
    {
      "id": "bedroom_fan",
      "protocol": "http",
      "base_url": "http://192.168.1.61",
      "endpoints": { "on": "/relay/on", "off": "/relay/off", "status": "/status" }
    }

  Wiring: relay IN -> GPIO26, VCC -> 5V/3.3V (per your relay module), GND -> GND.
  Most cheap relay boards are ACTIVE-LOW (LOW = energized) — set RELAY_ACTIVE_LOW
  below to match yours.
*/

#include <WiFi.h>
#include <WebServer.h>

const char* WIFI_SSID     = "YOUR_WIFI_SSID";
const char* WIFI_PASSWORD = "YOUR_WIFI_PASSWORD";

const int  RELAY_PIN         = 26;
const bool RELAY_ACTIVE_LOW  = true;   // flip if your relay board is active-high

WebServer server(80);
bool relayOn = false;

void setRelay(bool on) {
  relayOn = on;
  digitalWrite(RELAY_PIN, (on != RELAY_ACTIVE_LOW) ? HIGH : LOW);
}

void sendState() {
  server.send(200, "application/json",
              String("{\"state\":\"") + (relayOn ? "on" : "off") + "\"}");
}

void handleOn()     { setRelay(true);  sendState(); }
void handleOff()    { setRelay(false); sendState(); }
void handleStatus() { sendState(); }
void handleNotFound() { server.send(404, "application/json", "{\"error\":\"not found\"}"); }

void setup() {
  Serial.begin(115200);
  pinMode(RELAY_PIN, OUTPUT);
  setRelay(false);

  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  Serial.print("Connecting to WiFi");
  while (WiFi.status() != WL_CONNECTED) {
    delay(400);
    Serial.print(".");
  }
  Serial.println();
  Serial.print("Connected. IP address: ");
  Serial.println(WiFi.localIP());   // <-- put this IP in devices.json as base_url

  server.on("/relay/on",  handleOn);
  server.on("/relay/off", handleOff);
  server.on("/status",    handleStatus);
  server.onNotFound(handleNotFound);
  server.begin();
}

void loop() {
  server.handleClient();
}
