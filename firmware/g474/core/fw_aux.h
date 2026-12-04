/* The ESP32-C3 link on USART3 (docs/hardware/controller-g474.md §7, firmware/esp32c3-link): the ESP sends `$ESP,<seq>,<up_ms>*HH` at
 * 50 Hz, the G474 answers `$G474,<seq>*HH` at 1 Hz (firmware/common/nmea_line.h). Over those heartbeats the link is a tunnel the G474 does
 * not read: a host AUX frame goes to the ESP as a line, and every other good line the ESP sends goes up as an AUXLINE (fw_wire.h; fw_app.c).
 * Plain C: the port feeds the received bytes and its UART error count, the core keeps the counts HEALTH carries (fw_wire.h fw_health_t aux_*). The link is optional: nothing
 * else in the firmware depends on it. */
#ifndef FW_AUX_H
#define FW_AUX_H
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "nmea_line.h"

#define FW_AUX_NEVER 0xFFFFFFFF /* age_ms when no good ESP line has come since boot */

typedef struct {
    nmea_rx rx;
    uint32_t bytes;    /* bytes received */
    uint32_t gaps;     /* ESP lines missed: the sum of the seq jumps between good lines (a reset of the ESP, seq going back, counts 0) */
    uint32_t last_seq; /* the last good ESP line's seq */
    bool seen;         /* a good ESP line has come */
    double last_t;     /* when it came (the core's clock, s) */
    uint32_t uart_err; /* receive errors the port saw (overrun, framing, noise): each byte lost or bad is one */
    uint32_t tx_seq;   /* the G474's own line counter */
    uint16_t up_seq;   /* lines sent up to the host (AUXLINE seq: the host reads a gap as one lost) */
} fw_aux;

enum { FW_AUX_NONE, FW_AUX_BEAT, FW_AUX_LINE }; /* what a byte completed: nothing, an ESP heartbeat, another good line (its body in rx.buf) */

/* one received byte at `now`: FW_AUX_* */
int fw_aux_rx(fw_aux *x, double now, uint8_t b);
/* ms since the last good ESP line, FW_AUX_NEVER if none */
uint32_t fw_aux_age_ms(const fw_aux *x, double now);
/* the G474's next line (`$G474,<seq>*HH\r\n`) into out; its length, 0 if it does not fit */
size_t fw_aux_line(fw_aux *x, char *out, size_t cap);
#endif
