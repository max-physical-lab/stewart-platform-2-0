#include "fw_canbits.h"

/* the bits SOF..CRC go through a stuffer (a bit of the opposite level after five alike) and the CRC-15
 * (x^15 + x^14 + x^10 + x^8 + x^7 + x^4 + x^3 + 1) over the same unstuffed bits */
typedef struct {
    unsigned n;          /* bits on the wire so far */
    unsigned run;        /* length of the current run of equal bits */
    int last;            /* the last bit sent (-1: none) */
    uint16_t crc;
} stuffer;

static void put(stuffer *s, int bit) {
    s->n++;
    if (bit == s->last) s->run++;
    else { s->last = bit; s->run = 1; }
    if (s->run == 5) { /* a stuff bit of the other level, which itself starts the next run */
        s->n++;
        s->last = !bit;
        s->run = 1;
    }
}

static void crc_put(stuffer *s, int bit) {
    int top = ((s->crc >> 14) & 1) ^ bit;
    s->crc = (uint16_t)((s->crc << 1) & 0x7FFF);
    if (top) s->crc ^= 0x4599;
}

static void field(stuffer *s, uint32_t v, int nbits, int with_crc) {
    for (int i = nbits - 1; i >= 0; i--) {
        int b = (v >> i) & 1;
        if (with_crc) crc_put(s, b);
        put(s, b);
    }
}

unsigned fw_can_bits(uint16_t id, uint8_t dlc, const uint8_t *data) {
    stuffer s = {0, 0, -1, 0};
    field(&s, 0, 1, 1);           /* SOF */
    field(&s, id & 0x7FF, 11, 1); /* identifier */
    field(&s, 0, 3, 1);           /* RTR, IDE, r0 */
    field(&s, dlc, 4, 1);
    for (unsigned i = 0; i < dlc && i < 8; i++) field(&s, data[i], 8, 1);
    field(&s, s.crc, 15, 0);      /* the CRC sequence, stuffed, not itself in the CRC */
    return s.n + 1 + 2 + 7 + 3;   /* CRC delimiter, ACK slot + delimiter, EOF, intermission: none of them stuffed */
}
