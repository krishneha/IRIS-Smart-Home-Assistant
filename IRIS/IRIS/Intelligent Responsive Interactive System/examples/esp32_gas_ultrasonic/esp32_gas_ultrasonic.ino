/*
  IRIS — ESP32 Gas (MQ135) + Ultrasonic (HC-SR04) Safety Monitor
  ────────────────────────────────────────────────────────────────
  Matches the breadboard build: ESP32 + MQ135 gas/smoke sensor + one
  HC-SR04 ultrasonic distance sensor + an active buzzer + red/green
  status LEDs.

  Streams one JSON line every 2s over Bluetooth Classic SPP — same
  contract fire_monitor.py already reads:

    {"smoke":312,"distance_cm":47.3,"flame":false}

  (No DHT11 in this build, so "temp"/"humidity" are simply omitted —
  fire_monitor.py's threshold check already skips any field that's
  missing, so this works with the existing FireMonitor class as-is.)

  On a PC: pair the ESP32 over Bluetooth first ("IRIS_GasMonitor"), then
  it shows up as a COM port (Windows) or /dev/rfcomm0 (Linux) — that's
  the `port` you put in fire_config.json.

  ── WIRING (matches the photo) ──────────────────────────────────────
    MQ135 (red breakout board):
      VCC -> 5V / VIN         (needs 5V to heat the sensor properly)
      GND -> GND
      AOUT -> GPIO34            (ADC1, input-only — safe to use with WiFi/BT)
      DOUT -> not used

    HC-SR04 (the two silver "cans" module):
      VCC  -> 5V / VIN
      GND  -> GND
      TRIG -> GPIO5
      ECHO -> GPIO18   (ECHO is 5V logic on most HC-SR04 boards — ideally
                         run it through a voltage divider, e.g. 1k+2k
                         resistors, into GPIO18 to protect the ESP32's
                         3.3V-only GPIO pins. Some HC-SR04 clones already
                         output 3.3V-safe levels — check yours if unsure.)

    Active buzzer:
      +  -> GPIO25
      -  -> GND

    Status LEDs (with a ~220Ω resistor in series with each):
      Green LED anode -> GPIO26   (steady on = all clear)
      Red LED anode   -> GPIO27   (on = danger)
      Both cathodes   -> GND

  Libraries needed (Arduino Library Manager):
    - "BluetoothSerial" (bundled with the ESP32 board package)

  Calibration note: MQ135 raw readings vary a lot sensor-to-sensor and
  need ~24–48h "burn-in" before they're stable. Watch the Serial Monitor
  for a day in clean air to find your own baseline, then set
  "smoke_raw" in fire_config.json a good margin above that baseline
  (not the 300 default, which is just a starting guess).
*/

#include "BluetoothSerial.h"

#define GAS_PIN     34
#define TRIG_PIN    5
#define ECHO_PIN    18
#define BUZZER_PIN  25
#define LED_GREEN   26
#define LED_RED     27

// Tune these two once you've watched your own sensor's raw values.
const int   GAS_DANGER_THRESHOLD = 300;   // matches fire_config.json's default
const float DANGER_DISTANCE_CM   = 15.0;  // "something is right in front of it"

BluetoothSerial SerialBT;
const unsigned long SEND_INTERVAL_MS = 2000;
unsigned long lastSend = 0;

float readDistanceCm() {
  digitalWrite(TRIG_PIN, LOW);
  delayMicroseconds(2);
  digitalWrite(TRIG_PIN, HIGH);
  delayMicroseconds(10);
  digitalWrite(TRIG_PIN, LOW);

  // 30ms timeout ≈ ~5m max range — avoids a long block if nothing's in range.
  unsigned long duration = pulseIn(ECHO_PIN, HIGH, 30000UL);
  if (duration == 0) return -1.0;           // no echo received
  return duration / 58.0;                    // speed-of-sound conversion to cm
}

void setup() {
  Serial.begin(115200);
  SerialBT.begin("IRIS_GasMonitor");
  pinMode(TRIG_PIN, OUTPUT);
  pinMode(ECHO_PIN, INPUT);
  pinMode(BUZZER_PIN, OUTPUT);
  pinMode(LED_GREEN, OUTPUT);
  pinMode(LED_RED, OUTPUT);
  digitalWrite(BUZZER_PIN, LOW);
  digitalWrite(LED_GREEN, HIGH);
  digitalWrite(LED_RED, LOW);
  Serial.println("IRIS Gas/Ultrasonic monitor ready. Pair over Bluetooth as 'IRIS_GasMonitor'.");
}

void loop() {
  if (millis() - lastSend < SEND_INTERVAL_MS) return;
  lastSend = millis();

  int   gas      = analogRead(GAS_PIN);     // 0–4095 on ESP32's 12-bit ADC
  float distance  = readDistanceCm();
  bool  danger    = (gas > GAS_DANGER_THRESHOLD) ||
                     (distance > 0 && distance < DANGER_DISTANCE_CM);

  digitalWrite(LED_RED,   danger ? HIGH : LOW);
  digitalWrite(LED_GREEN, danger ? LOW  : HIGH);
  digitalWrite(BUZZER_PIN, danger ? HIGH : LOW);

  String json = "{";
  json += "\"smoke\":" + String(gas) + ",";
  json += "\"distance_cm\":" + String(distance, 1) + ",";
  json += "\"flame\":false";
  json += "}";

  SerialBT.println(json);
  Serial.println(json);   // mirror to USB serial for debugging/calibration
}
