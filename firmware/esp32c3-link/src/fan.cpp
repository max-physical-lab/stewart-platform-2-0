// The fan's gate pin (src/fan.h). Arduino-ESP32 2.x LEDC (platform espressif32@6.9.0): 25 kHz at 10 bits (80 MHz / 25 kHz = 3200 steps, so
// 10 bits fit; the fan's window is 110-180 per mille, ~100 steps of it).
#include "fan.h"

#include <Arduino.h>

#include "fanline.h"

#ifndef FAN_PIN
#define FAN_PIN 5  // free on the SuperMini: not the link (4, 10), the IMU (0, 21), the LED (8), the strapping pins (2, 8, 9) or the USB (18, 19)
#endif
static const int CH = 0, RES = 10;  // (LEDC channel 0 is the one the Arduino core's analogWrite would pick too: nothing else here uses LEDC)
static const uint32_t FREQ = 25000;

static fan_state state;  // (zero: off, no kick)
static int applied = -1;  // the per-mille on the pin now

static void apply(int pm) {
    if (pm == applied) return;
    ledcWrite(CH, (uint32_t)pm * ((1U << RES) - 1) / FAN_PM_MAX);
    applied = pm;
}

void fan_begin() {
    pinMode(FAN_PIN, OUTPUT);
    digitalWrite(FAN_PIN, LOW);  // (off before the PWM is attached: a reset never leaves the gate floating high)
    ledcSetup(CH, FREQ, RES);
    ledcAttachPin(FAN_PIN, CH);
    apply(0);
}

bool fan_command(const char *c, uint32_t now_ms, char *out, size_t cap) {
    if (!fan_line(&state, c, now_ms, out, cap)) return false;
    apply(fan_duty(&state, now_ms));
    return true;
}

void fan_poll(uint32_t now_ms) { apply(fan_duty(&state, now_ms)); }
