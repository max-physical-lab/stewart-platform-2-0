#include "fw_log.h"

#include <inttypes.h>
#include <math.h>
#include <stdio.h>

int fw_log_alert(char *out, size_t n, int bus, uint32_t alerts, int64_t t_us, int64_t tx_us, int64_t rx_us, int outstanding) {
    return snprintf(out, n, "A %d %" PRIx32 " %" PRId64 " %" PRId64 " %" PRId64 " %d\n", bus, alerts, t_us, tx_us, rx_us, outstanding);
}

int fw_log_giveup(char *out, size_t n, int bus, double t, int count) {
    return snprintf(out, n, "X %d %" PRId64 " %d\n", bus, (int64_t)nearbyint(t * 1e6), count);
}

int fw_log_status(char *out, size_t n, int bus, const char *state, int tec, int rec, uint32_t rx_missed, uint32_t bus_err,
                  uint32_t arb_lost, uint32_t tx_failed) {
    return snprintf(out, n, "S %d %s %d %d %" PRIu32 " %" PRIu32 " %" PRIu32 " %" PRIu32 "\n", bus, state, tec, rec, rx_missed, bus_err,
                    arb_lost, tx_failed);
}

int fw_log_error(char *out, size_t n, const char *msg) { return snprintf(out, n, "E %s\n", msg); }
