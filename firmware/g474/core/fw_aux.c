/* The ESP32-C3 link's counts (fw_aux.h). */
#include "fw_aux.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* the seq of an `ESP,<seq>,<up_ms>` body; false if it is not one */
static bool esp_seq(const char *body, uint32_t *seq) {
    if (strncmp(body, "ESP,", 4) != 0) return false;
    char *end;
    unsigned long v = strtoul(body + 4, &end, 10);
    if (end == body + 4 || *end != ',') return false;
    *seq = (uint32_t)v;
    return true;
}

void fw_aux_rx(fw_aux *x, double now, uint8_t b) {
    x->bytes++;
    if (!nmea_feed(&x->rx, (char)b)) return;
    uint32_t seq;
    if (!esp_seq(x->rx.buf, &seq)) {
        x->rx.good--, x->rx.bad++; /* a well-formed line that is not the ESP's: counted bad */
        return;
    }
    if (x->seen && seq > x->last_seq + 1U) x->gaps += seq - x->last_seq - 1U;
    x->last_seq = seq, x->seen = true, x->last_t = now;
}

uint32_t fw_aux_age_ms(const fw_aux *x, double now) {
    if (!x->seen) return FW_AUX_NEVER;
    double ms = (now - x->last_t) * 1000.0;
    return ms <= 0.0 ? 0U : ms >= 4.0e9 ? FW_AUX_NEVER - 1U : (uint32_t)ms;
}

size_t fw_aux_line(fw_aux *x, char *out, size_t cap) {
    char body[24];
    snprintf(body, sizeof body, "G474,%lu", (unsigned long)x->tx_seq++);
    return nmea_format(out, cap, body);
}
