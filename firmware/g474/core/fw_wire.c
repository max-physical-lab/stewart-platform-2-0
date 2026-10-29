#include "fw_wire.h"

#include <string.h>

#if !defined(__BYTE_ORDER__) || __BYTE_ORDER__ != __ORDER_LITTLE_ENDIAN__
#error "the wire is little-endian and this copies host memory: port the put/get helpers"
#endif

uint16_t fw_crc16(const uint8_t *p, size_t n) { /* binascii.crc_hqx(data, 0xFFFF) */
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
            if (code == 0xFF && i + 1 == n) return o; /* canonical: a full run that ends the data has no 0x01 after it */
            code_at = o++;
            code = 1;
        }
    }
    out[code_at] = code;
    return o;
}

size_t fw_cobs_decode(const uint8_t *in, size_t n, uint8_t *out, bool *ok) {
    size_t i = 0, o = 0;
    *ok = true;
    while (i < n) {
        uint8_t code = in[i];
        if (code == 0 || i + code > n) {
            *ok = false;
            return 0;
        }
        memcpy(out + o, in + i + 1, (size_t)code - 1);
        o += (size_t)code - 1;
        i += code;
        if (code != 0xFF && i < n) out[o++] = 0;
    }
    return o;
}

/* ---- little-endian fields ---- */
static uint8_t *put(uint8_t *p, const void *v, size_t n) { memcpy(p, v, n); return p + n; }
static uint8_t *u8(uint8_t *p, unsigned v) { *p = (uint8_t)v; return p + 1; }
static uint8_t *u16(uint8_t *p, uint16_t v) { return put(p, &v, 2); }
static uint8_t *u32(uint8_t *p, uint32_t v) { return put(p, &v, 4); }
static uint8_t *i64(uint8_t *p, int64_t v) { return put(p, &v, 8); }
static uint8_t *f32(uint8_t *p, double v) {
    float x = (float)v;
    if (v != v) x = __builtin_nanf(""); /* one NaN on the wire, whatever sign the arithmetic left it */
    return put(p, &x, 4);
}
static int64_t us(double t) { return isfinite(t) ? (int64_t)nearbyint(t * 1e6) : FW_NONE_US; }

static size_t whole_chars(const char *s, size_t n) { /* n bytes of UTF-8 less a trailing partial character */
    for (size_t i = n, back = 0; i > 0 && back < 4; back++) {
        uint8_t c = (uint8_t)s[--i];
        if ((c & 0xC0) == 0x80) continue; /* a continuation: its lead is further back */
        size_t need = c >= 0xF0 ? 4 : c >= 0xE0 ? 3 : c >= 0xC0 ? 2 : 1;
        return n - i >= need ? n : i;
    }
    return n;
}

static uint8_t *text(uint8_t *p, const char *s) { /* host/wire.py _text: UTF-8, at most 200 bytes, a cut character dropped whole */
    size_t n = strlen(s);
    if (n > FW_MAX_TEXT) n = FW_MAX_TEXT;
    n = whole_chars(s, n);
    *p++ = (uint8_t)n;
    memcpy(p, s, n);
    return p + n;
}

static size_t frame(uint8_t *body, size_t n, uint8_t *out) { /* body: type + payload; appends the CRC, codes, ends */
    uint16_t crc = fw_crc16(body, n);
    body[n] = (uint8_t)crc;
    body[n + 1] = (uint8_t)(crc >> 8);
    size_t k = fw_cobs_encode(body, n + 2, out);
    out[k++] = 0;
    return k;
}

size_t fw_wire_status(uint8_t *out, uint16_t seq, const fw_status_t *s, uint32_t fw_id, uint32_t cfg_crc, uint16_t tgt, uint16_t ack) {
    static const uint8_t drive_code[] = {1, 0, 2, 3}; /* fw_dv (off on tripped clearing) -> host/wire.py DRIVES (on off tripped clearing) */
    uint8_t body[FW_MAX_FRAME], *p = body;
    p = u8(p, WT_STATUS);
    p = u16(p, seq);
    p = u8(p, (unsigned)s->state);
    p = u8(p, s->clearable ? 1 : 0);
    p = u32(p, fw_id);
    p = u32(p, cfg_crc);
    p = i64(p, us(s->now));
    p = i64(p, us(s->off));
    for (int i = 0; i < FW_N; i++) p = i64(p, us(s->t[i]));
    for (int i = 0; i < FW_N; i++) p = f32(p, s->q[i]);
    for (int i = 0; i < FW_N; i++) p = u8(p, drive_code[s->drive[i]]);
    p = u16(p, tgt);
    p = u16(p, ack);
    p = u8(p, s->qok);
    p = text(p, s->has_fault ? s->fault : "");
    return frame(body, (size_t)(p - body), out);
}

size_t fw_wire_reply(uint8_t *out, uint16_t seq, bool ok, const char *msg) {
    uint8_t body[FW_MAX_FRAME], *p = body;
    p = u8(p, WT_REPLY);
    p = u16(p, seq);
    p = u8(p, ok ? 1 : 0);
    p = text(p, msg);
    return frame(body, (size_t)(p - body), out);
}

/* ---- down ---- */
void fw_deframer_init(fw_deframer *d) { memset(d, 0, sizeof *d); }

static int parse(const uint8_t *b, size_t n, fw_down *m) { /* b: type + payload (the CRC cut); host/wire.py _decode */
    const uint8_t *p = b + 1;
    size_t len = n - 1;
    memset(m, 0, sizeof *m);
    if (b[0] == WT_TARGET && len == 8 + 4 * FW_N) {
        memcpy(&m->tag_us, p, 8);
        memcpy(m->q, p + 8, 4 * FW_N);
    } else if (b[0] == WT_POWER && len >= 3 && p[2] >= 1 && p[2] <= 5 &&
               len == (p[2] == FW_POWER_REBOOT + 1 ? 4u : 3u) && (p[2] != FW_POWER_REBOOT + 1 || p[3] < FW_N)) {
        /* 3 bytes of payload, or 4 for reboot (the leg, 0-5): any other length, or a leg > 5, is not a frame */
        memcpy(&m->seq, p, 2);
        m->action = p[2] - 1;
        m->leg = p[2] == FW_POWER_REBOOT + 1 ? p[3] : 0;
    } else if (b[0] == WT_CONFIG && len == 2 + FW_N + FW_N + 2 * FW_N) {
        memcpy(&m->seq, p, 2);
        memcpy(m->addr, p + 2, FW_N);
        memcpy(m->sign, p + 2 + FW_N, FW_N);
        memcpy(m->turns, p + 2 + 2 * FW_N, 2 * FW_N);
    } else {
        return WT_NONE;
    }
    m->type = b[0];
    return m->type;
}

int fw_deframer_push(fw_deframer *d, uint8_t b, fw_down *m) {
    if (b) {
        if (d->n < sizeof d->buf) {
            d->buf[d->n++] = b;
        } else { /* no delimiter in a frame's length: noise, dropped */
            d->n = 0;
            d->bad++;
        }
        return WT_NONE;
    }
    size_t n = d->n;
    d->n = 0;
    if (!n) return WT_NONE; /* back-to-back delimiters */
    uint8_t raw[2 * FW_MAX_FRAME + 8];
    bool ok;
    size_t m_len = fw_cobs_decode(d->buf, n, raw, &ok);
    if (!ok || m_len < 3 || m_len > FW_MAX_FRAME ||
        fw_crc16(raw, m_len - 2) != (uint16_t)(raw[m_len - 2] | raw[m_len - 1] << 8)) {
        d->bad++;
        return WT_NONE;
    }
    int t = parse(raw, m_len - 2, m);
    if (t == WT_NONE) d->bad++;
    else d->frames++;
    return t;
}
