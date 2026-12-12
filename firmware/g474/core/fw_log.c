#include "fw_log.h"

#include <math.h>
#include <stdio.h>

/* 64-bit decimals by hand: newlib-nano's printf has no %lld */
static void dec(char *out, int64_t v) {
    char tmp[24];
    int n = 0, neg = v < 0;
    uint64_t u = neg ? 0 - (uint64_t)v : (uint64_t)v;
    do { tmp[n++] = (char)('0' + (int)(u % 10)); u /= 10; } while (u);
    int k = 0;
    if (neg) out[k++] = '-';
    while (n) out[k++] = tmp[--n];
    out[k] = 0;
}

int fw_log_alert(char *out, size_t n, int bus, uint32_t alerts, int64_t t_us, int64_t tx_us, int64_t rx_us, int outstanding) {
    char a[24], b[24], c[24];
    dec(a, t_us); dec(b, tx_us); dec(c, rx_us);
    return snprintf(out, n, "A %d %lx %s %s %s %d\n", bus, (unsigned long)alerts, a, b, c, outstanding);
}

int fw_log_giveup(char *out, size_t n, int bus, double t, int count) {
    char a[24];
    dec(a, (int64_t)nearbyint(t * 1e6));
    return snprintf(out, n, "X %d %s %d\n", bus, a, count);
}

int fw_log_status(char *out, size_t n, int bus, const char *state, int tec, int rec, uint32_t rx_missed, uint32_t bus_err,
                  uint32_t arb_lost, uint32_t tx_failed) {
    return snprintf(out, n, "S %d %s %d %d %lu %lu %lu %lu\n", bus, state, tec, rec, (unsigned long)rx_missed,
                    (unsigned long)bus_err, (unsigned long)arb_lost, (unsigned long)tx_failed);
}

int fw_log_error(char *out, size_t n, const char *msg) { return snprintf(out, n, "E %s\n", msg); }

static long ms_or_none(double s) { /* -1: none; held to +-2^31 ms (a long is 32 bits on the G474: a cast past it is undefined) */
    if (isnan(s)) return -1L;
    double ms = nearbyint(s * 1e3);
    return ms > 2147483647.0 ? 2147483647L : ms < -2147483647.0 ? -2147483647L : (long)ms;
}

int fw_log_up(char *out, size_t n, int leg, double heard_s, double en_s, double over_s, int enabled) {
    return snprintf(out, n, "U %d %ld %ld %ld %d\n", leg, ms_or_none(heard_s), ms_or_none(en_s), ms_or_none(over_s), enabled);
}

int fw_log_turn(char *out, size_t n, int leg, int turn, int window) {
    return snprintf(out, n, "T %d %d %d\n", leg, turn, window);
}

bool fw_gate_pass(fw_gate *g, uint64_t now, uint64_t gap) {
    if (now < g->next && g->next - now <= gap) return false; /* (a clock that went back by more than a gap: the gate lets go, it does not hold for ever) */
    g->next = now + gap;
    return true;
}
