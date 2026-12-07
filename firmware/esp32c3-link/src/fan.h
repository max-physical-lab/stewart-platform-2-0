// The cooling fan's MOSFET gate (LR7843, low side) on one GPIO as 25 kHz PWM: command `fan` / `fan <pm>` (firmware/esp32c3-link/src/fanline.h has the words). The
// fan is not a safety device: it is off at boot and after a reset, and a lost link leaves it as it was.
#pragma once
#include <stddef.h>
#include <stdint.h>

void fan_begin();  // the pin low, the PWM set up
// a `fan` command: true if it was one (its answer in out, cap bytes)
bool fan_command(const char *c, uint32_t now_ms, char *out, size_t cap);
void fan_poll(uint32_t now_ms);  // once per loop pass: the start-up kick's end changes the duty
