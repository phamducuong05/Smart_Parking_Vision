/*
 * Smart Parking Vision - ESP32-S3 MQTT LED Controller Firmware
 *
 * Framework : Arduino (ESP32)
 * Libraries : WiFi (built-in), PubSubClient (by Nick O'Leary)
 *
 * Wiring (per LED):
 *   ESP32 GPIO -> 220-330 ohm resistor -> LED Long Leg (+) -> LED Short Leg (-) -> GND
 *
 * Pin mapping:
 *   Slot 1 -> GPIO 16
 *   Slot 2 -> GPIO 17
 *   Slot 3 -> GPIO 18
 *   Slot 4 -> GPIO 19
 *
 * LED logic:
 *   '1' (free)     -> LED ON  (HIGH)
 *   '0' (occupied) -> LED OFF (LOW)
 *
 * IMPORTANT for ESP32-S3-N16R8:
 *   - Connect USB-C to the "COM" (UART) port when flashing/monitoring
 *     (GPIO 19 shares the native USB D- pin on the "USB" port).
 *   - WiFi MUST be 2.4 GHz (ESP32 does not support 5 GHz WiFi).
 */

#include <WiFi.h>
#include <PubSubClient.h>

// ===================== USER CONFIGURATION =====================
const char* WIFI_SSID     = "YOUR_2.4GHZ_WIFI_NAME";
const char* WIFI_PASSWORD = "YOUR_WIFI_PASSWORD";

const char* MQTT_BROKER   = "broker.hivemq.com";
const uint16_t MQTT_PORT  = 1883;

// Must match "mqtt.prefix" in config/config.json
const char* TOPIC_PREFIX  = "baido_spv_8842";
// ==============================================================

const int LED_PINS[4] = {16, 17, 18, 19};

String topicSlots;
String topicStatus;
String mqttClientId;

WiFiClient wifiClient;
PubSubClient mqttClient(wifiClient);

unsigned long lastWifiAttemptMs = 0;
unsigned long lastMqttAttemptMs = 0;
const unsigned long WIFI_RETRY_INTERVAL_MS = 5000;
const unsigned long MQTT_RETRY_INTERVAL_MS = 3000;

void applySlotStates(const String& payload) {
  for (int i = 0; i < 4; i++) {
    bool isFree = (payload[i] == '1');
    digitalWrite(LED_PINS[i], isFree ? HIGH : LOW);
  }
  Serial.printf("[LED] Applied slot state '%s' (1=FREE/ON, 0=OCCUPIED/OFF)\n", payload.c_str());
}

bool isValidSlotPayload(const String& payload) {
  if (payload.length() != 4) {
    return false;
  }
  for (int i = 0; i < 4; i++) {
    if (payload[i] != '0' && payload[i] != '1') {
      return false;
    }
  }
  return true;
}

void onMqttMessage(char* topic, byte* payload, unsigned int length) {
  String topicStr(topic);
  String message;
  message.reserve(length);
  for (unsigned int i = 0; i < length; i++) {
    message += (char)payload[i];
  }
  message.trim();

  Serial.printf("[MQTT] Message on '%s': '%s'\n", topicStr.c_str(), message.c_str());

  if (topicStr == topicSlots) {
    if (isValidSlotPayload(message)) {
      applySlotStates(message);
    } else {
      Serial.printf("[WARN] Ignored invalid slots payload: '%s' (expected 4 chars of 0/1)\n",
                    message.c_str());
    }
  }
}

void ensureWiFiConnected() {
  if (WiFi.status() == WL_CONNECTED) {
    return;
  }

  unsigned long now = millis();
  if (lastWifiAttemptMs != 0 && (now - lastWifiAttemptMs < WIFI_RETRY_INTERVAL_MS)) {
    return;
  }
  lastWifiAttemptMs = now;

  Serial.printf("[WiFi] Connecting to '%s' (2.4 GHz)...\n", WIFI_SSID);
  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);

  unsigned long startWait = millis();
  while (WiFi.status() != WL_CONNECTED && millis() - startWait < 8000) {
    delay(250);
    Serial.print(".");
  }
  Serial.println();

  if (WiFi.status() == WL_CONNECTED) {
    Serial.printf("[WiFi] Connected! IP: %s | RSSI: %d dBm\n",
                  WiFi.localIP().toString().c_str(), WiFi.RSSI());
  } else {
    Serial.println("[WiFi] Connection failed. Will retry...");
  }
}

void ensureMqttConnected() {
  if (WiFi.status() != WL_CONNECTED) {
    return;
  }
  if (mqttClient.connected()) {
    return;
  }

  unsigned long now = millis();
  if (lastMqttAttemptMs != 0 && (now - lastMqttAttemptMs < MQTT_RETRY_INTERVAL_MS)) {
    return;
  }
  lastMqttAttemptMs = now;

  Serial.printf("[MQTT] Connecting to %s:%u as '%s'...\n",
                MQTT_BROKER, MQTT_PORT, mqttClientId.c_str());

  // Connect with Last Will: topic=<prefix>/status, QoS=1, retain=true, payload="offline"
  bool connected = mqttClient.connect(
      mqttClientId.c_str(),
      topicStatus.c_str(),
      1,
      true,
      "offline"
  );

  if (connected) {
    Serial.println("[MQTT] Connected!");

    // Publish retained "online" status
    mqttClient.publish(topicStatus.c_str(), "online", true);
    Serial.printf("[MQTT] Published 'online' (retained) -> %s\n", topicStatus.c_str());

    // Subscribe to slot state updates
    mqttClient.subscribe(topicSlots.c_str(), 1);
    Serial.printf("[MQTT] Subscribed -> %s\n", topicSlots.c_str());
  } else {
    Serial.printf("[MQTT] Connect failed, rc=%d. Will retry...\n", mqttClient.state());
  }
}

void startupLedSweep() {
  for (int i = 0; i < 4; i++) {
    digitalWrite(LED_PINS[i], HIGH);
    delay(150);
    digitalWrite(LED_PINS[i], LOW);
  }
}

void setup() {
  Serial.begin(115200);
  delay(800);

  Serial.println();
  Serial.println("==========================================");
  Serial.println(" Smart Parking Vision - ESP32 MQTT Client ");
  Serial.println("==========================================");

  for (int i = 0; i < 4; i++) {
    pinMode(LED_PINS[i], OUTPUT);
    digitalWrite(LED_PINS[i], LOW);
  }
  startupLedSweep();

  topicSlots  = String(TOPIC_PREFIX) + "/slots";
  topicStatus = String(TOPIC_PREFIX) + "/status";

  String mac = WiFi.macAddress();
  mac.replace(":", "");
  mqttClientId = "esp32_parking_" + mac;

  mqttClient.setServer(MQTT_BROKER, MQTT_PORT);
  mqttClient.setCallback(onMqttMessage);
  mqttClient.setKeepAlive(15);

  ensureWiFiConnected();
  ensureMqttConnected();
}

void loop() {
  ensureWiFiConnected();
  ensureMqttConnected();

  if (mqttClient.connected()) {
    mqttClient.loop();
  }
}
