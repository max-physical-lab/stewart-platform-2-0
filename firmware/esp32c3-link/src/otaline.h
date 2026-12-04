/* The firmware-update data line of the ESP32-C3 link (src/ota.cpp; the host's end: host/machine/espflash.py): `D<offset><data>`, the
 * offset 6 hex digits (the byte of the image the data starts at), the data standard base64 (RFC 4648, `=` padded). Both alphabets are
 * printable and have no `$` or `*`, so one line body (NMEA_MAX - 4 = 60 characters) carries 1 + 6 + 52 = 59: 39 bytes of image.
 * Plain C99 (no Arduino): host-tested by firmware/esp32c3-link/test/test_otaline.c. */
#ifndef OTALINE_H
#define OTALINE_H

#include <stddef.h>
#include <stdint.h>

#define OTA_LINE_BYTES 39 /* image bytes in one full data line */

static inline int ota_b64(char c) {
    return c >= 'A' && c <= 'Z' ? c - 'A' : c >= 'a' && c <= 'z' ? c - 'a' + 26 : c >= '0' && c <= '9' ? c - '0' + 52 : c == '+' ? 62 : c == '/' ? 63 : -1;
}

static inline int ota_hexval(char c) {
    return c >= '0' && c <= '9' ? c - '0' : c >= 'a' && c <= 'f' ? c - 'a' + 10 : c >= 'A' && c <= 'F' ? c - 'A' + 10 : -1;
}

/* base64 `s` (n characters, a multiple of 4) into out (cap bytes): the bytes decoded, or -1 (a bad character, length, or padding) */
static inline int ota_b64_decode(const char *s, size_t n, uint8_t *out, size_t cap) {
    size_t w = 0;
    if (n % 4) return -1;
    for (size_t i = 0; i < n; i += 4) {
        int v[4], pad = 0;
        for (int k = 0; k < 4; k++) {
            if (s[i + k] == '=' && i + 4 == n && k >= 2) {
                v[k] = 0, pad++;
            } else {
                if (pad || (v[k] = ota_b64(s[i + k])) < 0) return -1; /* (a `=` then a digit) */
            }
        }
        uint32_t x = (uint32_t)v[0] << 18 | (uint32_t)v[1] << 12 | (uint32_t)v[2] << 6 | (uint32_t)v[3];
        int m = 3 - pad;
        if (w + (size_t)m > cap) return -1;
        for (int k = 0; k < m; k++) out[w++] = (uint8_t)(x >> (16 - 8 * k));
    }
    return (int)w;
}

/* a data line's body: its offset into *off and its bytes into out (cap); the byte count (>= 1), or -1 if it is not a data line */
static inline int ota_data_line(const char *body, uint32_t *off, uint8_t *out, size_t cap) {
    if (body[0] != 'D') return -1;
    uint32_t o = 0;
    for (int i = 1; i <= 6; i++) {
        int h = ota_hexval(body[i]);
        if (h < 0) return -1;
        o = o << 4 | (uint32_t)h;
    }
    size_t n = 0;
    while (body[7 + n]) n++;
    int got = n ? ota_b64_decode(body + 7, n, out, cap) : -1;
    if (got > 0) *off = o;
    return got > 0 ? got : -1;
}

#endif
