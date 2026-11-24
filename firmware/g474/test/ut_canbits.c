/* fw_can_bits (the exact length of a CAN frame on the wire) against its definition: the bits SOF..CRC stuffed one at a time, the CRC-15
 * one bit at a time. The core uses byte tables; the reference below is the plain bit-by-bit version it replaced. */
#include <stdint.h>
#include <string.h>

#include "fw_canbits.h"
#include "ut.h"

typedef struct { unsigned n, run; int last; uint16_t crc; } ref_s;

static void ref_put(ref_s *s, int bit) {
    s->n++;
    if (bit == s->last) s->run++;
    else { s->last = bit; s->run = 1; }
    if (s->run == 5) { s->n++; s->last = !bit; s->run = 1; }
}

static void ref_field(ref_s *s, uint32_t v, int nbits, int with_crc) {
    for (int i = nbits - 1; i >= 0; i--) {
        int b = (v >> i) & 1;
        if (with_crc) {
            int top = ((s->crc >> 14) & 1) ^ b;
            s->crc = (uint16_t)((s->crc << 1) & 0x7FFF);
            if (top) s->crc ^= 0x4599;
        }
        ref_put(s, b);
    }
}

static unsigned ref_bits(uint16_t id, uint8_t dlc, const uint8_t *data) {
    ref_s s = {0, 0, -1, 0};
    ref_field(&s, 0, 1, 1);
    ref_field(&s, id & 0x7FF, 11, 1);
    ref_field(&s, 0, 3, 1);
    ref_field(&s, dlc, 4, 1);
    for (unsigned i = 0; i < dlc && i < 8; i++) ref_field(&s, data[i], 8, 1);
    ref_field(&s, s.crc, 15, 0);
    return s.n + 1 + 2 + 7 + 3;
}

static uint32_t rng = 12345U;
static uint32_t rnd(void) { return rng = rng * 1664525U + 1013904223U; }

void ut_canbits(void) {
    uint8_t d[8];
    CHECK(ref_bits(0x2A5, 8, (const uint8_t *)"\x31\x00\xFF\x7F\x80\x01\x55\xAA") == fw_can_bits(0x2A5, 8, (const uint8_t *)"\x31\x00\xFF\x7F\x80\x01\x55\xAA"));
    CHECK(fw_can_bits(0, 0, d) >= 44U && fw_can_bits(0x7FF, 8, (const uint8_t *)"\xFF\xFF\xFF\xFF\xFF\xFF\xFF\xFF") <= 160U);
    int bad = 0;
    static const uint8_t pat[][8] = { {0}, {0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF}, {0x55, 0x55, 0x55, 0x55, 0x55, 0x55, 0x55, 0x55}, {0xAA, 0xAA, 0xAA, 0xAA, 0xAA, 0xAA, 0xAA, 0xAA}, {0xF8, 0x07, 0xF8, 0x07, 0xF8, 0x07, 0xF8, 0x07}, {0x0F, 0xF0, 0x0F, 0xF0, 0x0F, 0xF0, 0x0F, 0xF0}, {0x01, 0x80, 0x01, 0x80, 0x01, 0x80, 0x01, 0x80} };
    for (unsigned id = 0; id < 2048; id++)
        for (unsigned dlc = 0; dlc <= 8; dlc++)
            for (unsigned p = 0; p < sizeof pat / sizeof pat[0]; p++)
                if (fw_can_bits((uint16_t)id, (uint8_t)dlc, pat[p]) != ref_bits((uint16_t)id, (uint8_t)dlc, pat[p])) bad++;
    CHECK(bad == 0);
    for (int k = 0; k < 400000; k++) {
        uint32_t r = rnd();
        for (int i = 0; i < 8; i++) d[i] = (uint8_t)(rnd() >> 13);
        if ((r & 3U) == 0) memset(d, (int)(rnd() & 1U ? 0xFF : 0), sizeof d); /* long runs */
        uint16_t id = (uint16_t)(r >> 8);
        uint8_t dlc = (uint8_t)(rnd() % 9U);
        if (fw_can_bits(id, dlc, d) != ref_bits(id, dlc, d)) bad++;
    }
    CHECK(bad == 0);
}
