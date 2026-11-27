/*
  IRIS — ESP32 Fire/Smoke Sensor (Bluetooth Classic SPP)
  ────────────────────────────────────────────────────────
  Reads a DHT11 (temp/humidity), an MQ2/MQ135 smoke sensor, and a flame
  sensor, then streams one JSON line per reading over Bluetooth Serial —
  exactly what fire_monitor.py expects to read:

    {"temp":32.1,"humidity":54,"smoke":128,"flame":false}

  On a PC, pair the ESP32 over Bluetooth first, then it shows up as a COM
  port (Windows) or /dev/rfcomm0 (Linux) — that's the `port` you pass to
  FireMonitor(...).

  Libraries needed (Arduino Library Manager):
    - "DHT sensor library" by Adafruit
    - "BluetoothSerial" (bundled with the ESP32 board package)

  Wiring:
    DHT11 data -> GPIO4
    MQ2/MQ135 analog out -> GPIO34 (ADC1, input-only pin)
    Flame sensor digital out -> GPIO35 (LOW = flame detected, typical)
*/

#include "BluetoothSerial.h"
#include <DHT.h>

#define DHTPIN   4
#define DHTTYPE  DHT11
#define SMOKE_PIN 34
#define FLAME_PIN 35

BluetoothSerial SerialBT;
DHT dht(DHTPIN, DHTTYPE);

const unsigned long SEND_INTERVAL_MS = 2000;
unsigned long lastSend = 0;

void setup() {
  Serial.begin(115200);
  SerialBT.begin("IRIS_FireSensor");   // Bluetooth device name to pair with
  dht.begin();
  pinMode(FLAME_PIN, INPUT);
  Serial.println("IRIS Fire Sensor ready. Pair over Bluetooth as 'IRIS_FireSensor'.");
}

void loop() {
  if (millis() - lastSend < SEND_INTERVAL_MS) return;
  lastSend = millis();

  float temp = dht.readTemperature();
  float hum  = dht.readHumidity();
  int   smoke = analogRead(SMOKE_PIN);      // 0–4095 on ESP32's 12-bit ADC
  bool  flame = (digitalRead(FLAME_PIN) == LOW);

  if (isnan(temp) || isnan(hum)) {
    // DHT11 read glitches happen occasionally — skip this cycle rather
    // than send bad data.
    return;
  }

  String json = "{";
  json += "\"temp\":" + String(temp, 1) + ",";
  json += "\"humidity\":" + String(hum, 1) + ",";
  json += "\"smoke\":" + String(smoke) + ",";
  json += "\"flame\":" + String(flame ? "true" : "false");
  json += "}";

  SerialBT.println(json);
  Serial.println(json);   // also mirror to USB serial for debugging
}
