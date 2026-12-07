/* The fan's command line and its start-up kick, in plain C99 (no Arduino): host-tested by firmware/esp32c3-link/test/test_fanline.c, and compiled again by
 * tests/test_fan_parity.py to hold host/emu/espwire.py (the emulated ESP) to the same words. The pin and the PWM are src/fan.cpp's.
 *
 * `fan`           -> `fan pm=<target> duty=<now> kick=<0|1>`
 * `fan <pm>`      the same answer after setting the target: pm = the share of the 25 kHz period the MOSFET gate is high, per mille (0 off,
 *                 1000 always on); anything else: `? fan <pm 0-1000>`.
 * The gate drives the LR7843 low-side switch directly (history: the removed G474 bridge's `f <pm>`, commit 2937c4f0a): gate high = fan powered, no
 * inversion. The fan's measured run window is 11-18 % duty and below ~15 % it only holds a speed it was first spun above (operator, 2026-11-14,
 * commit 2937c4f0a), so a start from off to a target under FAN_KICK_PM runs FAN_KICK_PM for FAN_KICK_MS first: `duty` is what the pin does now,
 * `pm` what was asked, `kick` 1 while the start-up is under way. */
#ifndef FANLINE_H
#define FANLINE_H

#include <stdint.h>
#include <stdio.h>
#include <string.h>

#define FAN_PM_MAX 1000
#define FAN_KICK_PM 160
#define FAN_KICK_MS 1000U

typedef struct {
    int pm;               /* the target, per mille */
    uint32_t kick_until;  /* ms clock: the start-up runs until here (valid while kick) */
    int kick;
} fan_state;

/* the duty at the pin at `now` (ms): the kick's while it runs, else the target; ends the kick once it is over */
static inline int fan_duty(fan_state *f, uint32_t now) {
    if (f->kick && (int32_t)(now - f->kick_until) >= 0) f->kick = 0;
    return f->kick ? FAN_KICK_PM : f->pm;
}

static inline void fan_set(fan_state *f, int pm, uint32_t now) {
    fan_duty(f, now); /* (a finished kick is over before the new target) */
    if (f->pm == 0 && pm > 0 && pm < FAN_KICK_PM) f->kick = 1, f->kick_until = now + FAN_KICK_MS;
    if (pm == 0) f->kick = 0;
    f->pm = pm;
}

/* the command `c`: 1 a set (pm in *pm), 0 a query, -1 not a fan command, -2 a fan command with a bad value */
static inline int fan_parse(const char *c, int *pm) {
    int n = 0, v;
    if (strcmp(c, "fan") == 0) return 0;
    if (strncmp(c, "fan ", 4) != 0) return -1;
    if (sscanf(c + 4, "%d%n", &v, &n) != 1 || c[4 + n] != 0 || v < 0 || v > FAN_PM_MAX) return -2;
    *pm = v;
    return 1;
}

/* the command's answer into out (cap bytes); `fan_state` is updated by a set. Returns 0 when `c` is no fan command. */
static inline int fan_line(fan_state *f, const char *c, uint32_t now, char *out, size_t cap) {
    int pm = 0, k = fan_parse(c, &pm);
    if (k == -1) return 0;
    if (k == -2) {
        snprintf(out, cap, "? fan <pm 0-%d>", FAN_PM_MAX);
        return 1;
    }
    if (k == 1) fan_set(f, pm, now);
    int d = fan_duty(f, now);
    snprintf(out, cap, "fan pm=%d duty=%d kick=%d", f->pm, d, f->kick);
    return 1;
}

#endif
