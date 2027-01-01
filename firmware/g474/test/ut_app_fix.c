/* The mock port of fw_app (ut_app_fix.h): the link's callbacks, the rig's start, the bodies the PC sends and their framing, and the chip's
 * frames as the PC reads them. The tests read and drive the one rig r. No checks of its own (ut_app.c and ut_app_health.c make them). */
#include <stdio.h>
#include <string.h>

#include "ut_app_fix.h"

rig r;

static bool can_tx(void *ctx, int bus, const fw_frame *f) {
    (void)ctx; (void)bus; (void)f;
    return true;
}

static bool usb_write(void *ctx, const uint8_t *p, size_t n, bool droppable) {
    rig *x = ctx;
    if (x->nout < OUT_MAX) {
        up_frame *u = &x->out[x->nout];
        memcpy(u->b, p, n);
        u->n = n;
        u->droppable = droppable;
    }
    x->nout++;
    return x->accept;
}

static void console(void *ctx, const char *line) {
    rig *x = ctx;
    if (x->nlines < 8) snprintf(x->lines[x->nlines], sizeof x->lines[0], "%s", line);
    x->nlines++;
}

static void can_ec(void *ctx, int bus, uint8_t *tec, uint8_t *rec) {
    rig *x = ctx;
    x->ec_calls++;
    *tec = x->tec[bus];
    *rec = x->rec[bus];
}

static bool aux_write(void *ctx, const char *p, size_t n) {
    rig *x = ctx;
    if (x->aux_full) return false;
    if (n < sizeof x->aux) memcpy(x->aux, p, n), x->aux[n] = 0;
    x->naux++;
    return true;
}

void ua_start_link(fw_reset reset, bool with_console, bool with_esp) {
    memset(&r, 0, sizeof r);
    r.accept = true;
    fw_cfg_t cfg;
    fw_cfg_default(&cfg);
    cfg.fw_id = TEST_FW_ID;
    fw_app_port io = {&r, can_tx, usb_write, with_console ? console : NULL, can_ec, with_esp ? aux_write : NULL, NULL, NULL, NULL};
    fw_app_init(&r.a, &cfg, &io, reset, 10.0); /* booted at t = 10 s */
}

void ua_start(fw_reset reset, bool with_console) { ua_start_link(reset, with_console, true); }

/* ---- the PC's side: bodies (type first) and their framing, as host/link/wire.py sends them ---- */

void ua_put16(uint8_t *p, uint16_t v) { p[0] = (uint8_t)v; p[1] = (uint8_t)(v >> 8); }

size_t ua_body_target(uint8_t *b, int64_t tag_us) {
    float q[FW_N] = {0};
    b[0] = WT_TARGET;
    memcpy(b + 1, &tag_us, 8);
    memcpy(b + 9, q, sizeof q);
    return 9 + sizeof q;
}

size_t ua_body_power(uint8_t *b, uint16_t seq, int action, int leg) {
    size_t n = 0;
    b[n++] = WT_POWER;
    ua_put16(b + n, seq);
    n += 2;
    b[n++] = (uint8_t)(action + 1); /* the wire's action is 1-5: enable, release, stop, clear, reboot */
    if (action == FW_POWER_REBOOT) b[n++] = (uint8_t)leg;
    return n;
}

size_t ua_body_config(uint8_t *b, uint16_t seq, const uint8_t *addr) {
    size_t n = 0;
    b[n++] = WT_CONFIG;
    ua_put16(b + n, seq);
    n += 2;
    for (int i = 0; i < FW_N; i++) b[n++] = addr[i];
    for (int i = 0; i < FW_N; i++) b[n++] = 1; /* sign +1 */
    for (int i = 0; i < FW_N; i++, n += 2) ua_put16(b + n, 0); /* turns */
    for (int i = 0; i < FW_N; i++, n += 2) ua_put16(b + n, 1000); /* working current, mA */
    return n;
}

size_t ua_body_aux(uint8_t *b, uint16_t seq, const char *text) {
    size_t n = 0, k = strlen(text);
    b[n++] = WT_AUX;
    ua_put16(b + n, seq);
    n += 2;
    b[n++] = (uint8_t)k;
    memcpy(b + n, text, k);
    return n + k;
}

size_t ua_body_origin(uint8_t *b, uint16_t seq) {
    size_t n = 0;
    b[n++] = WT_ORIGIN;
    ua_put16(b + n, seq);
    n += 2;
    for (int i = 0; i < FW_N; i++, n += 2) ua_put16(b + n, 0);
    return n;
}

size_t ua_body_motion(uint8_t *b, uint16_t seq, uint32_t epoch) {
    size_t n = 0;
    b[n++] = WT_MOTION;
    ua_put16(b + n, seq);
    n += 2;
    ua_put16(b + n, (uint16_t)epoch);
    ua_put16(b + n + 2, (uint16_t)(epoch >> 16));
    return n + 4;
}

/* the frame for a body: its CRC-16 (wrong when bad_crc), COBS-coded, closed by 0x00 */
size_t ua_host_frame(uint8_t *out, const uint8_t *body, size_t n, bool bad_crc) {
    uint8_t buf[96];
    memcpy(buf, body, n);
    uint16_t crc = fw_crc16(body, n);
    buf[n] = (uint8_t)crc ^ (bad_crc ? 0xA5 : 0);
    buf[n + 1] = (uint8_t)(crc >> 8);
    size_t k = fw_cobs_encode(buf, n + 2, out);
    out[k++] = 0;
    return k;
}

void ua_send(double now, const uint8_t *body, size_t n, bool bad_crc) {
    uint8_t f[128];
    size_t k = ua_host_frame(f, body, n, bad_crc);
    fw_app_rx(&r.a, now, f, k);
}

/* ---- the chip's side: frame i the app wrote, unframed; false if it is not a good frame ---- */

bool ua_up(int i, uint8_t *body, size_t *len) {
    if (i < 0 || i >= r.nout || i >= OUT_MAX) return false;
    const up_frame *u = &r.out[i];
    uint8_t raw[FW_WIRE_OUT];
    bool ok = false;
    if (u->n < 2 || u->b[u->n - 1] != 0) return false;
    size_t m = fw_cobs_decode(u->b, u->n - 1, raw, &ok);
    if (!ok || m < 3) return false;
    if (fw_crc16(raw, m - 2) != (uint16_t)(raw[m - 2] | raw[m - 1] << 8)) return false;
    memcpy(body, raw, m - 2);
    *len = m - 2;
    return true;
}

uint16_t ua_rd16(const uint8_t *p) { uint16_t v; memcpy(&v, p, 2); return v; }
uint32_t ua_rd32(const uint8_t *p) { uint32_t v; memcpy(&v, p, 4); return v; }

bool ua_reply_is(int i, uint16_t seq, bool ok, const char *text) {
    uint8_t b[FW_WIRE_OUT];
    size_t n;
    if (!ua_up(i, b, &n) || b[0] != WT_REPLY || ua_rd16(b + RP_SEQ) != seq || b[RP_OK] != (ok ? 1 : 0)) return false;
    size_t len = strlen(text);
    return b[RP_LEN] == len && memcmp(b + RP_TEXT, text, len) == 0;
}

/* ---- tests ---- */


#if FW_ESP
void ua_esp_line(double now, uint32_t seq) {
    char body[32], line[80];
    snprintf(body, sizeof body, "ESP,%lu,%lu", (unsigned long)seq, (unsigned long)(seq * 20U));
    size_t n = nmea_format(line, sizeof line, body);
    fw_app_aux_rx(&r.a, now, (const uint8_t *)line, n, 0);
}
#endif

