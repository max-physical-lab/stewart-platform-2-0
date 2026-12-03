/* One checksummed text line, the NMEA 0183 style: `$<body>*HH\r\n`, HH = two uppercase hex digits of the XOR of every byte of
 * <body> (between `$` and `*`, both excluded). Plain C99, no Arduino or HAL: the one parser of both ends of the ESP32-C3 link,
 * firmware/esp32c3-link (src/main.cpp) and the G474 (firmware/g474/core/fw_aux.c); host-tested by firmware/esp32c3-link/test/test_nmea_line.c. */
#ifndef NMEA_LINE_H
#define NMEA_LINE_H

#include <stddef.h>
#include <stdint.h>
#include <stdio.h>

#define NMEA_MAX 64 /* a line longer than this (with `$`, `*HH`) is dropped and counted bad */

static inline uint8_t nmea_xor(const char *s, size_t n) {
    uint8_t x = 0;
    for (size_t i = 0; i < n; i++) x ^= (uint8_t)s[i];
    return x;
}

static inline int nmea_hex(char c) { /* an uppercase hex digit's value, else -1 */
    return c >= '0' && c <= '9' ? c - '0' : c >= 'A' && c <= 'F' ? c - 'A' + 10 : -1;
}

/* `$<body>*HH\r\n` into out (size cap); the length written, 0 if it does not fit. */
static inline size_t nmea_format(char *out, size_t cap, const char *body) {
    size_t n = 0;
    while (body[n]) n++;
    if (n + 6 > cap || n + 4 > NMEA_MAX) return 0;
    int w = snprintf(out, cap, "$%s*%02X\r\n", body, nmea_xor(body, n));
    return w > 0 && (size_t)w < cap ? (size_t)w : 0;
}

typedef struct {
    char buf[NMEA_MAX + 1];
    size_t n;
    int on;        /* inside a line (a `$` was seen) */
    int overlong;  /* this line ran past NMEA_MAX: dropped at its end */
    uint32_t good, bad;
} nmea_rx;

/* Feed one byte. Returns 1 when a good line ended: its body (NUL-terminated, without `$` and `*HH`) is in r->buf. A `$` always
 * starts a new line (a line cut short is counted bad); a line ends at `\n` (a `\r` before it is ignored). */
static inline int nmea_feed(nmea_rx *r, char c) {
    if (c == '$') {
        if (r->on) r->bad++;
        r->on = 1, r->n = 0, r->overlong = 0;
        return 0;
    }
    if (!r->on || c == '\r') return 0;
    if (c != '\n') {
        if (r->n < NMEA_MAX) r->buf[r->n++] = c;
        else r->overlong = 1;
        return 0;
    }
    r->on = 0;
    if (r->overlong || r->n < 3 || r->buf[r->n - 3] != '*') return r->bad++, 0;
    int hi = nmea_hex(r->buf[r->n - 2]), lo = nmea_hex(r->buf[r->n - 1]);
    if (hi < 0 || lo < 0 || (uint8_t)(hi << 4 | lo) != nmea_xor(r->buf, r->n - 3)) return r->bad++, 0;
    r->buf[r->n - 3] = 0;
    r->good++;
    return 1;
}

#endif
