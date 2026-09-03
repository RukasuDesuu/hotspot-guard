#include <Arduino.h>

constexpr int kStatusLedPin = 2;

void setup() {
  pinMode(kStatusLedPin, OUTPUT);
  Serial.begin(115200);
}

void loop() {
  digitalWrite(kStatusLedPin, HIGH);
  delay(500);
  digitalWrite(kStatusLedPin, LOW);
  delay(500);
}
