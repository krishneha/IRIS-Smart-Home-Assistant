#include <WiFi.h>
#include <WebServer.h>

const char* ssid = "TAMILARASAN";
const char* password = "00000000";

// =========================
// SENSOR / DEVICE PINS
// =========================

#define TRIG_PIN 5
#define ECHO_PIN 18

#define BUZZER_PIN 23
#define LED_PIN 2
#define FIVE_LED_PIN 19   // NEW: five LEDs together on D19
#define SMOKE_PIN 34

// L298N motor driver
#define fan_IN1 26
#define fan_IN2 27

// =========================
// SETTINGS
// =========================

#define OBJECT_DISTANCE 15.0
#define SMOKE_THRESHOLD 3000

WebServer server(80);

// =========================
// SENSOR VARIABLES
// =========================

float distanceCm = -1;
int smokeValue = 0;

bool objectDetected = false;
bool smokeDetected = false;

String fanState = "stopped";

// =========================
// ULTRASONIC SENSOR
// =========================

float readDistance() {

  digitalWrite(TRIG_PIN, LOW);
  delayMicroseconds(2);

  digitalWrite(TRIG_PIN, HIGH);
  delayMicroseconds(10);

  digitalWrite(TRIG_PIN, LOW);

  long duration = pulseIn(ECHO_PIN, HIGH, 30000);

  if (duration == 0) {
    return -1;
  }

  return duration * 0.0343 / 2.0;
}

// =========================
// READ SENSORS
// =========================

void readSensors() {

  distanceCm = readDistance();

  smokeValue = analogRead(SMOKE_PIN);

  objectDetected =
      distanceCm > 0 &&
      distanceCm <= OBJECT_DISTANCE;

  smokeDetected =
      smokeValue > SMOKE_THRESHOLD;

  // Object detected -> LED ON
  digitalWrite(
      LED_PIN,
      objectDetected ? HIGH : LOW
  );

  // Smoke detected -> buzzer ON
  // Buzzer is ACTIVE LOW
  digitalWrite(
      BUZZER_PIN,
      smokeDetected ? LOW : HIGH
  );
}

// =========================
// fan CONTROL
// =========================

void fanForward() {

  digitalWrite(fan_IN1, HIGH);
  digitalWrite(fan_IN2, LOW);

  fanState = "forward";

  server.send(
      200,
      "application/json",
      "{\"fan\":\"forward\"}"
  );
}

void fanBackward() {

  digitalWrite(fan_IN1, LOW);
  digitalWrite(fan_IN2, HIGH);

  fanState = "backward";

  server.send(
      200,
      "application/json",
      "{\"fan\":\"backward\"}"
  );
}

void fanStop() {

  digitalWrite(fan_IN1, LOW);
  digitalWrite(fan_IN2, LOW);

  fanState = "stopped";

  server.send(
      200,
      "application/json",
      "{\"fan\":\"stopped\"}"
  );
}

// =========================
// STATUS
// =========================

void handleStatus() {

  String json = "{";

  json += "\"distance\":";
  json += String(distanceCm, 2);

  json += ",\"smoke\":";
  json += String(smokeValue);

  json += ",\"smoke_threshold\":";
  json += String(SMOKE_THRESHOLD);

  json += ",\"object_detected\":";
  json += objectDetected ? "true" : "false";

  json += ",\"smoke_detected\":";
  json += smokeDetected ? "true" : "false";

  json += ",\"led\":";
  json += digitalRead(LED_PIN) ? "true" : "false";

  json += ",\"buzzer\":";
  json += smokeDetected ? "true" : "false";

  json += ",\"motor\":\"";
  json += fanState;
  json += "\"";

  json += "}";

  server.send(
      200,
      "application/json",
      json
  );
}

// =========================
// LED
// =========================

void ledOn() {

  digitalWrite(LED_PIN, HIGH);

  server.send(
      200,
      "text/plain",
      "LED ON"
  );
}

void ledOff() {

  digitalWrite(LED_PIN, LOW);

  server.send(
      200,
      "text/plain",
      "LED OFF"
  );
}

// =========================
// BUZZER
// =========================

void buzzerOn() {

  digitalWrite(BUZZER_PIN, LOW);

  server.send(
      200,
      "text/plain",
      "BUZZER ON"
  );
}

void buzzerOff() {

  // Safety:
  // If smoke is still detected, keep buzzer ON.
  digitalWrite(
      BUZZER_PIN,
      smokeDetected ? LOW : HIGH
  );

  server.send(
      200,
      "text/plain",
      "BUZZER OFF"
  );
}

// =========================
// FIVE LEDs (D19)  -- NEW
// =========================

void fiveLedOn() {

  digitalWrite(FIVE_LED_PIN, HIGH);

  server.send(
      200,
      "text/plain",
      "FIVE LEDS ON"
  );
}

void fiveLedOff() {

  digitalWrite(FIVE_LED_PIN, LOW);

  server.send(
      200,
      "text/plain",
      "FIVE LEDS OFF"
  );
}

// =========================
// SETUP
// =========================

void setup() {

  Serial.begin(9600);

  // Sensor pins
  pinMode(TRIG_PIN, OUTPUT);
  pinMode(ECHO_PIN, INPUT);
  pinMode(SMOKE_PIN, INPUT);

  // LED / buzzer
  pinMode(BUZZER_PIN, OUTPUT);
  pinMode(LED_PIN, OUTPUT);
  pinMode(FIVE_LED_PIN, OUTPUT);   // NEW

  // L298N
  pinMode(fan_IN1, OUTPUT);
  pinMode(fan_IN2, OUTPUT);

  // Initial states
  digitalWrite(BUZZER_PIN, HIGH);
  digitalWrite(LED_PIN, LOW);
  digitalWrite(FIVE_LED_PIN, LOW);   // NEW

  digitalWrite(fan_IN1, LOW);
  digitalWrite(fan_IN2, LOW);

  fanState = "stopped";

  // =========================
  // WIFI
  // =========================

  WiFi.mode(WIFI_STA);

  WiFi.begin(
      ssid,
      password
  );

  Serial.println();
  Serial.println("Connecting to Wi-Fi...");

  int attempts = 0;

  while (
      WiFi.status() != WL_CONNECTED &&
      attempts < 30
  ) {

    delay(500);

    Serial.print(".");

    attempts++;
  }

  Serial.println();

  if (WiFi.status() == WL_CONNECTED) {

    Serial.println("================================");
    Serial.println("IRIS ESP32 ONLINE");

    Serial.print("IP Address: ");
    Serial.println(WiFi.localIP());

    Serial.println("================================");

  } else {

    Serial.println(
        "Wi-Fi connection FAILED!"
    );
  }

  // =========================
  // HTTP ROUTES
  // =========================

  server.on("/", []() {

    server.send(
        200,
        "text/plain",
        "IRIS ESP32 IoT ONLINE"
    );

  });

  // Sensor status
  server.on(
      "/status",
      handleStatus
  );

  // LED
  server.on(
      "/led/on",
      ledOn
  );

  server.on(
      "/led/off",
      ledOff
  );

  // Five LEDs (NEW)
  server.on(
      "/leds/on",
      fiveLedOn
  );

  server.on(
      "/leds/off",
      fiveLedOff
  );

  // Buzzer
  server.on(
      "/buzzer/on",
      buzzerOn
  );

  server.on(
      "/buzzer/off",
      buzzerOff
  );

  // =========================
  // MOTOR
  // =========================

  server.on(
      "/fan/forward",
      fanForward
  );

  server.on(
      "/fan/backward",
      fanBackward
  );

  server.on(
      "/fan/stop",
      fanStop
  );

  // Start server
  server.begin();

  Serial.println(
      "Web server started!"
  );
}

// =========================
// LOOP
// =========================

void loop() {

  readSensors();

  server.handleClient();

  // Serial monitor
  Serial.print("Smoke: ");
  Serial.print(smokeValue);

  Serial.print(" | Threshold: ");
  Serial.print(SMOKE_THRESHOLD);

  Serial.print(" | Alarm: ");
  Serial.print(
      smokeDetected ? "YES" : "NO"
  );

  Serial.print(" | Distance: ");
  Serial.print(distanceCm);

  Serial.print(" cm | fan: ");
  Serial.println(fanState);

  delay(1000);
}
