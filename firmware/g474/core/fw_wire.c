#include "fw_wire.h"

#include <math.h>
#include <string.h>

#if !defined(__BYTE_ORDER__) || __BYTE_ORDER__ != __ORDER_LITTLE_ENDIAN__
#error "the wire is little-endian and this copies host memory: port the put/get helpers"
#endif

/* CRC-16/CCITT (poly 0x1021): a table, one lookup a byte: the bitwise loop was a third of the status frame's cost on the G474 (every tick) */
static const uint16_t CRC_T[256] = {
    0x0000, 0x1021, 0x2042, 0x3063, 0x4084, 0x50A5, 0x60C6, 0x70E7,
    0x8108, 0x9129, 0xA14A, 0xB16B, 0xC18C, 0xD1AD, 0xE1CE, 0xF1EF,
    0x1231, 0x0210, 0x3273, 0x2252, 0x52B5, 0x4294, 0x72F7, 0x62D6,
    0x9339, 0x8318, 0xB37B, 0xA35A, 0xD3BD, 0xC39C, 0xF3FF, 0xE3DE,
    0x2462, 0x3443, 0x0420, 0x1401, 0x64E6, 0x74C7, 0x44A4, 0x5485,
    0xA56A, 0xB54B, 0x8528, 0x9509, 0xE5EE, 0xF5CF, 0xC5AC, 0xD58D,
    0x3653, 0x2672, 0x1611, 0x0630, 0x76D7, 0x66F6, 0x5695, 0x46B4,
    0xB75B, 0xA77A, 0x9719, 0x8738, 0xF7DF, 0xE7FE, 0xD79D, 0xC7BC,
    0x48C4, 0x58E5, 0x6886, 0x78A7, 0x0840, 0x1861, 0x2802, 0x3823,
    0xC9CC, 0xD9ED, 0xE98E, 0xF9AF, 0x8948, 0x9969, 0xA90A, 0xB92B,
    0x5AF5, 0x4AD4, 0x7AB7, 0x6A96, 0x1A71, 0x0A50, 0x3A33, 0x2A12,
    0xDBFD, 0xCBDC, 0xFBBF, 0xEB9E, 0x9B79, 0x8B58, 0xBB3B, 0xAB1A,
    0x6CA6, 0x7C87, 0x4CE4, 0x5CC5, 0x2C22, 0x3C03, 0x0C60, 0x1C41,
    0xEDAE, 0xFD8F, 0xCDEC, 0xDDCD, 0xAD2A, 0xBD0B, 0x8D68, 0x9D49,
    0x7E97, 0x6EB6, 0x5ED5, 0x4EF4, 0x3E13, 0x2E32, 0x1E51, 0x0E70,
    0xFF9F, 0xEFBE, 0xDFDD, 0xCFFC, 0xBF1B, 0xAF3A, 0x9F59, 0x8F78,
    0x9188, 0x81A9, 0xB1CA, 0xA1EB, 0xD10C, 0xC12D, 0xF14E, 0xE16F,
    0x1080, 0x00A1, 0x30C2, 0x20E3, 0x5004, 0x4025, 0x7046, 0x6067,
    0x83B9, 0x9398, 0xA3FB, 0xB3DA, 0xC33D, 0xD31C, 0xE37F, 0xF35E,
    0x02B1, 0x1290, 0x22F3, 0x32D2, 0x4235, 0x5214, 0x6277, 0x7256,
    0xB5EA, 0xA5CB, 0x95A8, 0x8589, 0xF56E, 0xE54F, 0xD52C, 0xC50D,
    0x34E2, 0x24C3, 0x14A0, 0x0481, 0x7466, 0x6447, 0x5424, 0x4405,
    0xA7DB, 0xB7FA, 0x8799, 0x97B8, 0xE75F, 0xF77E, 0xC71D, 0xD73C,
    0x26D3, 0x36F2, 0x0691, 0x16B0, 0x6657, 0x7676, 0x4615, 0x5634,
    0xD94C, 0xC96D, 0xF90E, 0xE92F, 0x99C8, 0x89E9, 0xB98A, 0xA9AB,
    0x5844, 0x4865, 0x7806, 0x6827, 0x18C0, 0x08E1, 0x3882, 0x28A3,
    0xCB7D, 0xDB5C, 0xEB3F, 0xFB1E, 0x8BF9, 0x9BD8, 0xABBB, 0xBB9A,
    0x4A75, 0x5A54, 0x6A37, 0x7A16, 0x0AF1, 0x1AD0, 0x2AB3, 0x3A92,
    0xFD2E, 0xED0F, 0xDD6C, 0xCD4D, 0xBDAA, 0xAD8B, 0x9DE8, 0x8DC9,
    0x7C26, 0x6C07, 0x5C64, 0x4C45, 0x3CA2, 0x2C83, 0x1CE0, 0x0CC1,
    0xEF1F, 0xFF3E, 0xCF5D, 0xDF7C, 0xAF9B, 0xBFBA, 0x8FD9, 0x9FF8,
    0x6E17, 0x7E36, 0x4E55, 0x5E74, 0x2E93, 0x3EB2, 0x0ED1, 0x1EF0};

uint16_t fw_crc16(const uint8_t *p, size_t n) { /* binascii.crc_hqx(data, 0xFFFF) */
    uint16_t crc = 0xFFFF;
    while (n--) crc = (uint16_t)((crc << 8) ^ CRC_T[(crc >> 8) ^ *p++]);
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

static uint8_t *text(uint8_t *p, const char *s) { /* host/link/wire.py _text: UTF-8, at most 200 bytes, a cut character dropped whole */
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
    static const uint8_t drive_code[] = {1, 0, 2, 3}; /* fw_dv (off on tripped clearing) -> host/link/wire.py DRIVES (on off tripped clearing) */
    uint8_t body[FW_MAX_FRAME], *p = body;
    p = u8(p, WT_STATUS);
    p = u16(p, seq);
    p = u8(p, (unsigned)s->state);
    p = u8(p, (s->clearable ? FW_ST_CLEARABLE : 0) | (s->pings ? FW_ST_PINGS | (s->back & FW_ALL_LEGS) << FW_ST_BACK_SHIFT : 0));
    p = u32(p, fw_id);
    p = u32(p, cfg_crc);
    p = i64(p, us(s->now));
    p = i64(p, us(s->off));
    for (int i = 0; i < FW_N; i++) p = i64(p, us(s->t[i]));
#if FW_ENDLESS
    for (int i = 0; i < FW_N; i++) p = f32(p, s->q[i] - FW_TWO_PI * ceil((s->q[i] - FW_TWO_PI / 2) / FW_TWO_PI)); /* (-pi, pi] */
#else
    for (int i = 0; i < FW_N; i++) p = f32(p, s->q[i]);
#endif
    for (int i = 0; i < FW_N; i++) p = u8(p, drive_code[s->drive[i]]);
    p = u16(p, tgt);
    p = u16(p, ack);
    p = u8(p, s->qok);
    p = text(p, s->has_fault ? s->fault : "");
    return frame(body, (size_t)(p - body), out);
}

/* the tails of what only some machines have; a tail's presence is the capability */
static uint8_t *machine_tails(uint8_t *p, const fw_health_t *h) {
#if FW_ESP
    p = u32(p, h->aux_bytes);
    p = u32(p, h->aux_good);
    p = u32(p, h->aux_bad);
    p = u32(p, h->aux_uart_err);
    p = u32(p, h->aux_gaps);
    p = u32(p, h->aux_last_seq);
    p = u32(p, h->aux_age_ms);
#endif
#if FW_FAN
    p = u16(p, h->fan.level); /* the fan's tail: its presence is the capability */
    p = u16(p, h->fan.pm);
    p = u16(p, h->fan.duty);
    p = u8(p, h->fan.kick);
#endif
    p = u8(p, h->mpwr.on); /* the motor tail: after the fan's, so each older layout still decodes */
    p = u32(p, h->mpwr.ms);
    p = u16(p, h->mpwr.dwell_ms);
    (void)h;
    return p;
}

size_t fw_wire_health(uint8_t *out, uint16_t seq, const fw_health_t *h) {
    uint8_t body[FW_MAX_FRAME], *p = body;
    p = u8(p, WT_HEALTH);
    p = u16(p, seq);
    p = u32(p, h->f5_deferred);
    p = u32(p, h->f5_clipped);
    p = u32(p, h->stray);
    p = u32(p, h->bad_crc);
    p = u32(p, h->tx_refused);
    for (int i = 0; i < FW_N; i++) p = u32(p, h->asks[i]);
    for (int i = 0; i < FW_N; i++) p = u32(p, h->misses[i]);
    for (int i = 0; i < FW_N; i++) p = u32(p, h->skips[i]);
    for (int i = 0; i < FW_N; i++) p = u32(p, h->slips[i]);
    for (int i = 0; i < FW_N; i++) p = u32(p, h->giveups[i]);
    for (int b = 0; b < FW_BUSES; b++) p = u8(p, h->tec[b]);
    for (int b = 0; b < FW_BUSES; b++) p = u8(p, h->rec[b]);
    p = u8(p, h->reset);
    p = u32(p, h->up_ms);
    for (int i = 0; i < FW_N; i++) p = u16(p, (uint16_t)h->turns[i]);
    p = u32(p, h->turns_crc);
    p = machine_tails(p, h);
    p = u8(p, h->amb_mask); /* the ambiguity tail (wire rev 3): after the motor's, so each older layout still decodes; the host names the legs from it, not from the text */
    for (int i = 0; i < FW_N; i++) p = u16(p, (uint16_t)h->amb_tenths[i]);
    p = u32(p, h->down_cobs); /* the downlink tail: the frames the G474 dropped, by cause (#519): after the ambiguity tail, so each older layout still decodes */
    p = u32(p, h->down_crc);
    p = u32(p, h->down_overrun);
    p = u32(p, h->down_other);
    p = u32(p, h->quiet_n); /* the host-silence tail (#945): after the downlink's, so each older layout still decodes */
    p = u8(p, h->quiet_now);
    p = u16(p, h->quiet_max_ms);
    p = u32(p, h->tgt_late); /* the TARGET-drops tail (#1158): after the silences', so each older layout still decodes */
    p = u32(p, h->tgt_rejected);
    p = u32(p, h->tgt_slewed);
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

size_t fw_wire_auxline(uint8_t *out, uint16_t seq, const char *body) {
    uint8_t buf[FW_MAX_FRAME], *p = buf;
    size_t n = strlen(body);
    if (n > FW_AUX_TEXT) n = FW_AUX_TEXT;
    p = u8(p, WT_AUXLINE);
    p = u16(p, seq);
    p = u8(p, (unsigned)n);
    p = put(p, body, n);
    return frame(buf, (size_t)(p - buf), out);
}

size_t fw_wire_fanst(uint8_t *out, uint16_t seq, const fw_fan_state *f) {
    uint8_t body[FW_MAX_FRAME], *p = body;
    p = u8(p, WT_FANST);
    p = u16(p, seq);
    p = u16(p, f->level);
    p = u16(p, f->pm);
    p = u16(p, f->duty);
    p = u8(p, f->kick);
    return frame(body, (size_t)(p - body), out);
}

size_t fw_wire_lightst(uint8_t *out, uint16_t seq, uint16_t level) {
    uint8_t body[FW_MAX_FRAME], *p = body;
    p = u8(p, WT_LIGHTST);
    p = u16(p, seq);
    p = u16(p, level);
    return frame(body, (size_t)(p - body), out);
}

size_t fw_wire_mpwrst(uint8_t *out, uint16_t seq, const fw_mpwr_state *m) {
    uint8_t body[FW_MAX_FRAME], *p = body;
    p = u8(p, WT_MPWRST);
    p = u16(p, seq);
    p = u8(p, m->on);
    p = u32(p, m->ms);
    p = u16(p, m->dwell_ms);
    return frame(body, (size_t)(p - body), out);
}

size_t fw_wire_fdiag(uint8_t *out, const fw_diagrec *d) {
    uint8_t body[FW_MAX_FRAME], *p = body;
    p = u8(p, WT_FDIAG);
    p = u16(p, d->n);
    p = u8(p, d->leg);
    p = u8(p, d->end);
    p = u8(p, d->hold);
    p = i64(p, us(d->t));
    p = i64(p, us(d->done));
    p = f32(p, d->cmd);
    p = f32(p, d->read);
    p = f32(p, d->origin);
    p = u8(p, DG_END - 1);
    for (int k = 0; k < DG_END - 1; k++) {
        const fw_dread *x = &d->rd[k];
        p = u8(p, x->code);
        p = i64(p, us(x->asked));
        p = i64(p, us(x->answered));
        p = u8(p, x->n);
        p = put(p, x->data, sizeof x->data);
    }
    return frame(body, (size_t)(p - body), out);
}

/* ---- down ---- */
void fw_deframer_init(fw_deframer *d) { memset(d, 0, sizeof *d); }

enum { CONFIG_LEN = 2 + FW_N + FW_N + 2 * FW_N + 2 * FW_N }; /* CONFIG's payload without the tail: seq, addr, sign, turns, current */

static int parse(const uint8_t *b, size_t n, fw_down *m) { /* b: type + payload (the CRC cut); host/link/wire.py _decode */
    const uint8_t *p = b + 1;
    size_t len = n - 1;
    memset(m, 0, sizeof *m);
    if (b[0] == WT_TARGET && len == 8 + 4 * FW_N) {
        memcpy(&m->tag_us, p, 8);
        memcpy(m->q, p + 8, 4 * FW_N);
    } else if (b[0] == WT_POWER && len >= 3 && p[2] >= 1 && p[2] <= FW_POWER_INJECT + 1 &&
               len == (p[2] == FW_POWER_REBOOT + 1 ? 4u : 3u) && (p[2] != FW_POWER_REBOOT + 1 || p[3] < FW_N)) {
        /* 3 bytes of payload, or 4 for reboot (the leg, 0-5): any other length, or a leg > 5, is not a frame */
        memcpy(&m->seq, p, 2);
        m->action = p[2] - 1;
        m->leg = p[2] == FW_POWER_REBOOT + 1 ? p[3] : 0;
    } else if (b[0] == WT_CONFIG && (len == CONFIG_LEN || (len == CONFIG_LEN + 1 + 4 * FW_N && p[CONFIG_LEN] < (1u << FW_N)))) {
        memcpy(&m->seq, p, 2);
        memcpy(m->addr, p + 2, FW_N);
        memcpy(m->sign, p + 2 + FW_N, FW_N);
        memcpy(m->turns, p + 2 + 2 * FW_N, 2 * FW_N);
        memcpy(m->current, p + 2 + 4 * FW_N, 2 * FW_N);
        if (len > CONFIG_LEN) { /* the optional tail (wire rev 2): a mask, then q_ref for the legs it names */
            m->ref_mask = p[CONFIG_LEN];
            memcpy(m->q_ref, p + CONFIG_LEN + 1, 4 * FW_N);
        }
    } else if (b[0] == WT_ORIGIN && len == 2 + 2 * FW_N) {
        memcpy(&m->seq, p, 2);
        memcpy(m->turns, p + 2, 2 * FW_N);
    } else if (b[0] == WT_AUX && len >= 3 && p[2] <= FW_AUX_TEXT && len == 3u + p[2]) { /* seq, the body's length, the body */
        memcpy(&m->seq, p, 2);
        memcpy(m->aux, p + 3, p[2]);
        m->aux[p[2]] = 0;
    } else if (b[0] == WT_FAN && len == 4) { /* seq, level */
        memcpy(&m->seq, p, 2);
        memcpy(&m->fan_level, p + 2, 2);
    } else if (b[0] == WT_MPWR && len == 3) { /* seq, level */
        memcpy(&m->seq, p, 2);
        m->mpwr_level = p[2];
    } else if (b[0] == WT_MOTION && len == 6) { /* seq, the hold it ends */
        memcpy(&m->seq, p, 2);
        memcpy(&m->epoch, p + 2, 4);
    } else if (b[0] == WT_LIGHT && len == 4) { /* seq, level */
        memcpy(&m->seq, p, 2);
        memcpy(&m->light_level, p + 2, 2);
    } else {
        return WT_NONE;
    }
    m->type = b[0];
    return m->type;
}

/* a frame dropped for `cause` (the counters are lifetime; `bad` is their sum) */
static void drop(fw_deframer *d, uint32_t *cause) {
    (*cause)++;
    d->bad++;
}

void fw_deframer_cut(fw_deframer *d) {
    d->n = 0;
    drop(d, &d->other);
}

int fw_deframer_push(fw_deframer *d, uint8_t b, fw_down *m) {
    if (b) {
        if (d->n < sizeof d->buf) {
            d->buf[d->n++] = b;
        } else { /* no delimiter in a frame's length: noise, dropped */
            d->n = 0;
            drop(d, &d->overrun);
        }
        return WT_NONE;
    }
    size_t n = d->n;
    d->n = 0;
    if (!n) return WT_NONE; /* back-to-back delimiters */
    uint8_t raw[2 * FW_MAX_FRAME + 8];
    bool ok;
    size_t m_len = fw_cobs_decode(d->buf, n, raw, &ok);
    if (!ok) {
        drop(d, &d->cobs);
        return WT_NONE;
    }
    if (m_len > FW_MAX_FRAME) {
        drop(d, &d->overrun);
        return WT_NONE;
    }
    if (m_len < 3) {
        drop(d, &d->other);
        return WT_NONE;
    }
    if (fw_crc16(raw, m_len - 2) != (uint16_t)(raw[m_len - 2] | raw[m_len - 1] << 8)) {
        drop(d, &d->crc);
        return WT_NONE;
    }
    int t = parse(raw, m_len - 2, m);
    if (t == WT_NONE) drop(d, &d->other);
    else d->frames++;
    return t;
}
