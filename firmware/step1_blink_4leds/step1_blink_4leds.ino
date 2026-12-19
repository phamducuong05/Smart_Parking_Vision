/*
 * Step 1: Test ESP32-S3-N16R8 and 4 Parking Slot LEDs
 *
 * Wiring (per LED):
 *   ESP32 GPIO -> 220-330 ohm resistor -> LED Long Leg (+) -> LED Short Leg (-) -> GND
 *
 * Pin mapping (4 adjacent pins on the same side of ESP32-S3-N16R8):
 *   Slot 1 -> GPIO 16
 *   Slot 2 -> GPIO 17
 *   Slot 3 -> GPIO 18
 *   Slot 4 -> GPIO 8   (replaces GPIO 19 to stay on the same row and avoid USB D-)
 */

const int LED_PINS[4] = {16, 17, 18, 8};

void setup() {
  Serial.begin(115200);
  delay(1000);

  Serial.println();
  Serial.println("========================================");
  Serial.println("Smart Parking - Step 1: ESP32-S3 & 4 LEDs Test");
  Serial.println("========================================");
  Serial.printf("Chip model : %s\n", ESP.getChipModel());
  Serial.printf("Flash size : %u MB\n", ESP.getFlashChipSize() / (1024 * 1024));
  Serial.printf("PSRAM size : %u MB\n", ESP.getPsramSize() / (1024 * 1024));

  for (int i = 0; i < 4; i++) {
    pinMode(LED_PINS[i], OUTPUT);
    digitalWrite(LED_PINS[i], LOW);
  }
}

void loop() {
  // 1. Turn each LED ON one by one (Slot 1 -> Slot 4)
  for (int i = 0; i < 4; i++) {
    Serial.printf("Slot %d (GPIO %d) -> ON\n", i + 1, LED_PINS[i]);
    digitalWrite(LED_PINS[i], HIGH);
    delay(600);
    digitalWrite(LED_PINS[i], LOW);
  }

  // 2. Blink all 4 LEDs together
  Serial.println("All 4 LEDs -> ON");
  for (int i = 0; i < 4; i++) {
    digitalWrite(LED_PINS[i], HIGH);
  }
  delay(800);

  Serial.println("All 4 LEDs -> OFF");
  for (int i = 0; i < 4; i++) {
    digitalWrite(LED_PINS[i], LOW);
  }
  delay(800);
}
