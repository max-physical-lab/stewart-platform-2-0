#include "fw_wire.h"

#include <string.h>

#if !defined(__BYTE_ORDER__) || __BYTE_ORDER__ != __ORDER_LITTLE_ENDIAN__
#error "the wire format is little-endian and this copies host memory: port the put/get helpers"
#endif

uint16_t fw_crc16(const uint8_t *p, size_t n) { /* CRC-CCITT-FALSE, as binascii.crc_hqx(data, 0xFFFF) */
    uint16_t crc = 0xFFFF;
    while (n--) {
        crc ^= (uint16_t)(*p++ << 8);
        for (int k = 0; k < 8; k++) crc = (uint16_t)(crc & 0x8000 ? (crc << 1) ^ 0x1021 : crc << 1);
    }
    return crc;
}

size_t fw_cobs_encode(const uint8_t *in, size_t n, uint8_t *out) {
    size_t o = 1, code_at = 0;
    uint8_t code = 1;
    for (size_t i = 0; i < n; i++) {
        if (in[i]) {
            out[o++] = in[i];
            code++;
        }
        if (!in[i] || code == 0xFF) {
            out[code_at] = code;
            code_at = o++;
            code = 1;
        }
    }
    out[code_at] = code;
    return o;
}

size_t fw_cobs_decode(const uint8_t *in, size_t n, uint8_t *out) {
    size_t i = 0, o = 0;
    while (i < n) {
        uint8_t code = in[i++];
        if (!code || i + code - 1 > n) return 0;
        for (uint8_t k = 1; k < code; k++) out[o++] = in[i++];
        if (code != 0xFF && i < n) out[o++] = 0;
    }
    return o;
}

size_t fw_wire_frame(const uint8_t *payload, size_t n, uint8_t *out) {
    uint8_t raw[FW_WIRE_MAX];
    memcpy(raw, payload, n);
    uint16_t crc = fw_crc16(payload, n);
    raw[n] = (uint8_t)crc;
    raw[n + 1] = (uint8_t)(crc >> 8);
    size_t k = fw_cobs_encode(raw, n + 2, out);
    out[k++] = 0;
    return k;
}

void fw_deframer_init(fw_deframer *d) { memset(d, 0, sizeof *d); }

size_t fw_deframer_push(fw_deframer *d, uint8_t b) {
    if (b) {
        if (d->n < sizeof d->buf) d->buf[d->n++] = b;
        else d->overflow = true;
        return 0;
    }
    size_t n = d->n;
    bool bad = d->overflow;
    d->n = 0;
    d->overflow = false;
    if (!n && !bad) return 0; /* two delimiters in a row */
    uint8_t raw[FW_WIRE_MAX + 8];
    size_t m = bad ? 0 : fw_cobs_decode(d->buf, n, raw);
    if (m < 3 || m - 2 > FW_WIRE_MAX || fw_crc16(raw, m - 2) != (uint16_t)(raw[m - 2] | raw[m - 1] << 8)) {
        d->bad++;
        return 0;
    }
    memcpy(d->payload, raw, m - 2);
    d->frames++;
    return m - 2;
}

/* ---- little-endian field helpers ---- */
static uint8_t *put(uint8_t *p, const void *v, size_t n) { memcpy(p, v, n); return p + n; }
static uint8_t *u8(uint8_t *p, unsigned v) { *p = (uint8_t)v; return p + 1; }
static uint8_t *u16(uint8_t *p, unsigned v) { uint16_t x = (uint16_t)v; return put(p, &x, 2); }
static uint8_t *u32(uint8_t *p, uint32_t v) { return put(p, &v, 4); }
static uint8_t *f64(uint8_t *p, double v) { return put(p, &v, 8); }
static uint8_t *f64s(uint8_t *p, const double *v) { return put(p, v, 8 * FW_N); }

size_t fw_msg_status(const fw_status_t *s, uint8_t flags, uint16_t host_seq, uint16_t host_lost, uint32_t fw_id, uint8_t *out) {
    uint8_t *p = out;
    p = u8(p, MSG_STATUS); p = u8(p, (unsigned)s->state); p = u8(p, flags); p = u8(p, FW_N);
    p = f64(p, s->now); p = f64(p, s->off);
    for (int i = 0; i < FW_N; i++) p = u8(p, (unsigned)s->drive[i]);
    p = u16(p, host_seq); p = u16(p, host_lost);
    p = f64s(p, s->t); p = f64s(p, s->q); p = u32(p, fw_id);
    return (size_t)(p - out);
}

size_t fw_msg_text(int kind, const char *text, uint8_t *out) {
    size_t n = strlen(text);
    if (n > 200) n = 200;
    out[0] = MSG_TEXT; out[1] = (uint8_t)kind; out[2] = (uint8_t)n;
    memcpy(out + 3, text, n);
    return n + 3;
}

size_t fw_msg_alarm(int bus, uint32_t alerts, uint32_t t_us, uint32_t tx_us, uint32_t rx_us, int outstanding, uint8_t *out) {
    uint8_t *p = u8(out, MSG_ALARM);
    p = u8(p, (unsigned)bus); p = u32(p, alerts); p = u32(p, t_us); p = u32(p, tx_us); p = u32(p, rx_us);
    p = u8(p, (unsigned)outstanding);
    return (size_t)(p - out);
}

size_t fw_msg_giveup(int leg, uint32_t t_us, int n, uint8_t *out) {
    uint8_t *p = u8(out, MSG_GIVEUP);
    p = u8(p, (unsigned)leg); p = u32(p, t_us); p = u8(p, (unsigned)n);
    return (size_t)(p - out);
}

size_t fw_msg_busstat(int bus, int state, int tec, int rec, uint32_t rx_missed, uint32_t bus_err, uint32_t arb_lost,
                      uint32_t tx_failed, uint8_t *out) {
    uint8_t *p = u8(out, MSG_BUSSTAT);
    p = u8(p, (unsigned)bus); p = u8(p, (unsigned)state); p = u8(p, (unsigned)tec); p = u8(p, (unsigned)rec);
    p = u32(p, rx_missed); p = u32(p, bus_err); p = u32(p, arb_lost); p = u32(p, tx_failed);
    return (size_t)(p - out);
}

size_t fw_msg_hello(int reset_cause, uint32_t fw_id, uint8_t *out) {
    uint8_t *p = u8(out, MSG_HELLO);
    p = u8(p, FW_WIRE_VERSION); p = u8(p, (unsigned)reset_cause); p = u8(p, 0); p = u32(p, fw_id);
    return (size_t)(p - out);
}

bool fw_msg_parse_down(const uint8_t *p, size_t n, fw_down *m) {
    memset(m, 0, sizeof *m);
    if (!n) return false;
    m->type = p[0];
    if (p[0] == MSG_HOST && n == 60) {
        m->tagged = p[1] & 1;
        memcpy(&m->seq, p + 2, 2);
        memcpy(&m->tag, p + 4, 8);
        memcpy(m->q, p + 12, 8 * FW_N);
        return true;
    }
    if (p[0] == MSG_POWER && n == 4 && p[1] <= 3) {
        m->action = p[1];
        memcpy(&m->seq, p + 2, 2);
        return true;
    }
    if (p[0] == MSG_CAL && n == 100) {
        memcpy(m->abs_zero, p + 4, 8 * FW_N);
        memcpy(m->land, p + 4 + 8 * FW_N, 8 * FW_N);
        return true;
    }
    return p[0] == MSG_HELLO_REQ && n == 1;
}
