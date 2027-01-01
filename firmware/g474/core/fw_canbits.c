#include "fw_canbits.h"

#include "fw_cfg.h" /* FW_CAN_RATE */

/* The bits SOF..CRC go through a stuffer (a bit of the opposite level after five alike) and the CRC-15
 * (x^15 + x^14 + x^10 + x^8 + x^7 + x^4 + x^3 + 1) over the same unstuffed bits. Every frame the silicon takes or sends is measured
 * here (about 3000 a second), and a bit at a time it was a tenth of the CPU: so a whole byte goes through two tables. The stuffer is a
 * state machine of (level of the last bit, its run of 1..4: a fifth bit is stuffed at once and the stuff bit starts the next run), whose
 * step over one byte is a function of the state and the byte alone: stuff bits it adds, state after. The CRC's step over a byte is the
 * textbook one (the register's top 8 bits against the byte, through a table of the remainder). firmware/g474/test/ut_canbits.c checks both against
 * the bit-at-a-time definition for every length and a wide spread of ids and data. */
static unsigned bit_step(unsigned st, unsigned b, unsigned *added) { /* one bit through the stuffer */
    unsigned last = st >> 2, run = (st & 3U) + 1U;
    if (b == last) run++;
    else { last = b; run = 1; }
    if (run == 5) { /* a stuff bit of the other level, which itself starts the next run */
        (*added)++;
        last = !b;
        run = 1;
    }
    return last << 2 | (run - 1U);
}

#if FW_CANBITS_CONST
#include "fw_canbits_tables.h"
static const int ready = 1;
void fw_can_bits_init(void) {}
#else
static uint8_t stuff_t[8][256]; /* [state][byte]: stuff bits added << 3 | state after */
static uint16_t crc_t[256];
/* secs_t[n] = n / FW_CAN_RATE, the same division a frame's wire time was (fw_send.c fw_tx, fw_reads.c rx_start), done once per n here: on the
 * G474 a soft-double divide is ~650 cycles and a frame paid it twice or more. No classic frame is 256 bits long: fw_bits_secs divides for any count past the table */
static double secs_t[256];
static int ready;

void fw_can_bits_init(void) {
    for (unsigned st = 0; st < 8; st++)
        for (unsigned v = 0; v < 256; v++) {
            unsigned s = st, added = 0;
            for (int i = 7; i >= 0; i--) s = bit_step(s, (v >> i) & 1U, &added);
            stuff_t[st][v] = (uint8_t)(added << 3 | s);
        }
    for (unsigned i = 0; i < 256; i++) {
        unsigned r = i << 7;
        for (int k = 0; k < 8; k++) {
            unsigned top = (r >> 14) & 1U;
            r = (r << 1) & 0x7FFFU;
            if (top) r ^= 0x4599U;
        }
        crc_t[i] = (uint16_t)r;
    }
    for (unsigned n = 0; n < 256; n++) secs_t[n] = (double)n / FW_CAN_RATE;
    ready = 1;
}
#endif

double fw_bits_secs(unsigned nb) {
    if (!ready) fw_can_bits_init();
    return nb < 256 ? secs_t[nb] : (double)nb / FW_CAN_RATE;
}

typedef struct {
    unsigned n;   /* bits on the wire so far */
    unsigned st;  /* the stuffer's state */
    unsigned crc; /* the CRC register */
} acc;

static void bits(acc *a, unsigned v, int nbits, int with_crc) { /* the low nbits of v, most significant first, one at a time (the tails) */
    for (int i = nbits - 1; i >= 0; i--) {
        unsigned b = (v >> i) & 1U, added = 0;
        if (with_crc) {
            unsigned top = ((a->crc >> 14) & 1U) ^ b;
            a->crc = (a->crc << 1) & 0x7FFFU;
            if (top) a->crc ^= 0x4599U;
        }
        a->st = bit_step(a->st, b, &added);
        a->n += 1U + added;
    }
}

static void byte(acc *a, unsigned v, int with_crc) { /* eight bits at once */
    unsigned e = stuff_t[a->st][v];
    a->n += 8U + (e >> 3);
    a->st = e & 7U;
    if (with_crc) a->crc = ((a->crc << 8) & 0x7FFFU) ^ crc_t[((a->crc >> 7) ^ v) & 0xFFU];
}

unsigned fw_can_bits(uint16_t id, uint8_t dlc, const uint8_t *data) {
    if (!ready) fw_can_bits_init();
    acc a = {1, 0, 0}; /* SOF: a dominant bit, which starts a run of one and leaves the CRC register at zero */
    unsigned head = (unsigned)(id & 0x7FFU) << 7 | (dlc & 0xFU); /* 11 id bits, RTR IDE r0 (3 zeros), 4 DLC bits: 18 bits */
    byte(&a, head >> 10, 1);
    byte(&a, (head >> 2) & 0xFFU, 1);
    bits(&a, head & 3U, 2, 1);
    for (unsigned i = 0; i < dlc && i < 8; i++) byte(&a, data[i], 1);
    unsigned crc = a.crc;
    byte(&a, crc >> 7, 0); /* the CRC sequence, stuffed, not itself in the CRC */
    bits(&a, crc & 0x7FU, 7, 0);
    return a.n + 1 + 2 + 7 + 3; /* CRC delimiter, ACK slot + delimiter, EOF, intermission: none of them stuffed */
}
