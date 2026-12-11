/* fw_app (firmware/g474/core/fw_app.c) over a mock port: the PC's commands reach the core and each gets its REPLY (the core's refusal text
 * included), the ack and TARGET counts reach STATUS, STATUS and HEALTH carry the chip's identity and state, and a host session that
 * ended mid-frame does not glue its half to the next session's first command. The frames are built and checked with the wire's own
 * CRC and COBS, and the layouts below are fw_wire.c's (the Python parity tests pin the bytes). The core is kept off ON here (that needs
 * the scripted drives, ut_stop.c); the admission and power rules have their own tests. */
#include <string.h>

#include "fw_app.h"
#include "ut.h"

#define TEST_FW_ID 0x1234ABCDu

/* STATUS body offsets (fw_wire_status): type, seq, state, clearable, fw_id, cfg_crc, now, off, t[6], q[6], drive[6], tgt, ack, qok, text */
#define ST_SEQ 1
#define ST_STATE 3
#define ST_FWID 5
#define ST_CRC 9
#define ST_TGT 107
#define ST_ACK 109
/* REPLY body offsets: type, seq, ok, text (a length byte, then the text) */
#define RP_SEQ 1
#define RP_OK 3
#define RP_LEN 4
#define RP_TEXT 5
/* HEALTH body offsets (fw_wire_health): type, seq, five u32 counters, six x five per-leg u32 arrays, tec[2], rec[2], reset, up_ms, turns[6], turns_crc,
 * then the ESP link's seven u32 (bytes, good, bad, uart_err, gaps, last_seq, age_ms) */
#define HE_SEQ 1
#define HE_TEC 143
#define HE_REC 145
#define HE_RESET 147
#define HE_UP 148
#define HE_AUX 168
#define HE_AMB 210 /* the ambiguity tail (wire rev 3, after the motor's): the mask u8, then six Δ int16 in tenths (fw_app.c copies them from the legs) */
#define HE_LEN 223 /* with the fan's tail (level, pm, duty u16, kick u8), the motor supply's (on u8, ms u32, dwell_ms u16) and the ambiguity's (mask, six int16) */

#define OUT_MAX 256

typedef struct {
    uint8_t b[FW_WIRE_OUT];
    size_t n;
    bool droppable;
} up_frame;

typedef struct {
    fw_app a;
    up_frame out[OUT_MAX];
    int nout;                       /* every write, the ones past OUT_MAX included */
    bool accept;                    /* what usb_write answers */
    uint8_t tec[FW_BUSES], rec[FW_BUSES];
    int ec_calls;
    char lines[8][64];
    int nlines;
    char aux[80];                   /* the last line written to the ESP */
    int naux;
    bool aux_full;                  /* aux_write refuses (its transmit buffer is full) */
} rig;

static rig r;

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

static void start_link(fw_reset reset, bool with_console, bool with_esp) {
    memset(&r, 0, sizeof r);
    r.accept = true;
    fw_cfg_t cfg;
    fw_cfg_default(&cfg);
    cfg.fw_id = TEST_FW_ID;
    fw_app_port io = {&r, can_tx, usb_write, with_console ? console : NULL, can_ec, with_esp ? aux_write : NULL, NULL, NULL};
    fw_app_init(&r.a, &cfg, &io, reset, 10.0); /* booted at t = 10 s */
}

static void start(fw_reset reset, bool with_console) { start_link(reset, with_console, true); }

/* ---- the PC's side: bodies (type first) and their framing, as host/link/wire.py sends them ---- */

static void put16(uint8_t *p, uint16_t v) { p[0] = (uint8_t)v; p[1] = (uint8_t)(v >> 8); }

static size_t body_target(uint8_t *b, int64_t tag_us) {
    float q[FW_N] = {0};
    b[0] = WT_TARGET;
    memcpy(b + 1, &tag_us, 8);
    memcpy(b + 9, q, sizeof q);
    return 9 + sizeof q;
}

static size_t body_power(uint8_t *b, uint16_t seq, int action, int leg) {
    size_t n = 0;
    b[n++] = WT_POWER;
    put16(b + n, seq);
    n += 2;
    b[n++] = (uint8_t)(action + 1); /* the wire's action is 1-5: enable, release, stop, clear, reboot */
    if (action == FW_POWER_REBOOT) b[n++] = (uint8_t)leg;
    return n;
}

static size_t body_config(uint8_t *b, uint16_t seq, const uint8_t *addr) {
    size_t n = 0;
    b[n++] = WT_CONFIG;
    put16(b + n, seq);
    n += 2;
    for (int i = 0; i < FW_N; i++) b[n++] = addr[i];
    for (int i = 0; i < FW_N; i++) b[n++] = 1; /* sign +1 */
    for (int i = 0; i < FW_N; i++, n += 2) put16(b + n, 0); /* turns */
    for (int i = 0; i < FW_N; i++, n += 2) put16(b + n, 1000); /* working current, mA */
    return n;
}

static size_t body_aux(uint8_t *b, uint16_t seq, const char *text) {
    size_t n = 0, k = strlen(text);
    b[n++] = WT_AUX;
    put16(b + n, seq);
    n += 2;
    b[n++] = (uint8_t)k;
    memcpy(b + n, text, k);
    return n + k;
}

static size_t body_origin(uint8_t *b, uint16_t seq) {
    size_t n = 0;
    b[n++] = WT_ORIGIN;
    put16(b + n, seq);
    n += 2;
    for (int i = 0; i < FW_N; i++, n += 2) put16(b + n, 0);
    return n;
}

/* the frame for a body: its CRC-16 (wrong when bad_crc), COBS-coded, closed by 0x00 */
static size_t host_frame(uint8_t *out, const uint8_t *body, size_t n, bool bad_crc) {
    uint8_t buf[96];
    memcpy(buf, body, n);
    uint16_t crc = fw_crc16(body, n);
    buf[n] = (uint8_t)crc ^ (bad_crc ? 0xA5 : 0);
    buf[n + 1] = (uint8_t)(crc >> 8);
    size_t k = fw_cobs_encode(buf, n + 2, out);
    out[k++] = 0;
    return k;
}

static void send(double now, const uint8_t *body, size_t n, bool bad_crc) {
    uint8_t f[128];
    size_t k = host_frame(f, body, n, bad_crc);
    fw_app_rx(&r.a, now, f, k);
}

/* ---- the chip's side: frame i the app wrote, unframed; false if it is not a good frame ---- */

static bool up(int i, uint8_t *body, size_t *len) {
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

static uint16_t rd16(const uint8_t *p) { uint16_t v; memcpy(&v, p, 2); return v; }
static uint32_t rd32(const uint8_t *p) { uint32_t v; memcpy(&v, p, 4); return v; }

static bool reply_is(int i, uint16_t seq, bool ok, const char *text) {
    uint8_t b[FW_WIRE_OUT];
    size_t n;
    if (!up(i, b, &n) || b[0] != WT_REPLY || rd16(b + RP_SEQ) != seq || b[RP_OK] != (ok ? 1 : 0)) return false;
    size_t len = strlen(text);
    return b[RP_LEN] == len && memcmp(b + RP_TEXT, text, len) == 0;
}

/* ---- tests ---- */

static void a_non_power_reset_is_said_on_the_console_and_a_power_up_is_not(void) {
    start(FW_RESET_POWER, true);
    CHECK(r.nlines == 0);
    start(FW_RESET_PIN, true);
    CHECK(r.nlines == 1 && strcmp(r.lines[0], "E reset by the NRST pin\n") == 0);
    start(FW_RESET_WATCHDOG, true);
    CHECK(r.nlines == 1 && strcmp(r.lines[0], "E watchdog reset\n") == 0);
    start(FW_RESET_SOFTWARE, false); /* the console is optional: no line, no crash */
    CHECK(r.nlines == 0 && r.a.reset == FW_RESET_SOFTWARE);
}

static void status_carries_the_identity_and_the_state_of_the_chip(void) {
    uint8_t b[FW_WIRE_OUT];
    size_t n;
    start(FW_RESET_POWER, false);
    fw_app_report(&r.a);
    CHECK(up(0, b, &n) && b[0] == WT_STATUS && rd16(b + ST_SEQ) == 1);
    CHECK(r.out[0].droppable);                   /* a STATUS may be dropped: the next tick says it again */
    CHECK(b[ST_STATE] == FW_BOOTING);            /* a fresh chip is booting */
    CHECK(rd32(b + ST_FWID) == TEST_FW_ID);      /* the host checks the firmware it runs */
    CHECK(rd32(b + ST_CRC) == 0 && rd16(b + ST_TGT) == 0 && rd16(b + ST_ACK) == 0);
    fw_app_report(&r.a);
    CHECK(up(1, b, &n) && rd16(b + ST_SEQ) == 2); /* the sequence counts up: a gap is a lost frame */
    CHECK(r.a.status_sent == 2 && r.a.status_dropped == 0);
}

static void status_the_port_refuses_is_counted_as_dropped(void) {
    start(FW_RESET_POWER, false);
    r.accept = false;
    fw_app_report(&r.a);
    CHECK(r.a.status_dropped == 1 && r.a.status_sent == 0);
    r.accept = true;
    fw_app_report(&r.a);
    CHECK(r.a.status_sent == 1 && r.a.status_dropped == 1);
}

static void health_goes_out_every_80_status_ticks_and_is_not_droppable(void) {
    uint8_t b[FW_WIRE_OUT];
    size_t n;
    start(FW_RESET_LOWPOWER, false);
    r.tec[0] = 7; r.tec[1] = 9; r.rec[0] = 3; r.rec[1] = 4;
    for (int i = 0; i < FW_HEALTH_TICKS - 1; i++) fw_app_report(&r.a);
    CHECK(r.nout == FW_HEALTH_TICKS - 1 && r.ec_calls == 0 && r.a.health_sent == 0);
    fw_app_report(&r.a); /* the 80th tick: its STATUS, then the HEALTH */
    CHECK(r.nout == FW_HEALTH_TICKS + 1 && r.ec_calls == FW_BUSES);
    CHECK(up(FW_HEALTH_TICKS, b, &n) && b[0] == WT_HEALTH && n == HE_LEN && rd16(b + HE_SEQ) == 1);
    CHECK(!r.out[FW_HEALTH_TICKS].droppable);    /* not droppable: the STATUS just written is still in flight */
    CHECK(b[HE_TEC] == 7 && b[HE_TEC + 1] == 9 && b[HE_REC] == 3 && b[HE_REC + 1] == 4); /* the FDCAN error counters, per bus */
    CHECK(b[HE_RESET] == FW_RESET_LOWPOWER);     /* why the chip came up, latched at boot */
    CHECK(r.a.health_sent == 1);
    fw_app_report(&r.a); /* the next tick is a STATUS alone */
    CHECK(up(FW_HEALTH_TICKS + 1, b, &n) && b[0] == WT_STATUS && r.ec_calls == FW_BUSES);
}

static void health_up_ms_counts_from_the_boot_on_the_core_clock(void) {
    uint8_t body[40], b[FW_WIRE_OUT];
    size_t n;
    start(FW_RESET_POWER, false);
    size_t bn = body_target(body, FW_NONE_US);
    send(12.5, body, bn, false); /* a TARGET at t = 12.5 s moves the core's clock there */
    for (int i = 0; i < FW_HEALTH_TICKS; i++) fw_app_report(&r.a);
    CHECK(up(FW_HEALTH_TICKS, b, &n) && b[0] == WT_HEALTH && rd32(b + HE_UP) == 2500);
}

static void esp_line(double now, uint32_t seq) {
    char body[32], line[80];
    snprintf(body, sizeof body, "ESP,%lu,%lu", (unsigned long)seq, (unsigned long)(seq * 20U));
    size_t n = nmea_format(line, sizeof line, body);
    fw_app_aux_rx(&r.a, now, (const uint8_t *)line, n, 0);
}

static void the_esp_link_counts_reach_health_and_the_g474_answers_once_a_second(void) {
    uint8_t b[FW_WIRE_OUT];
    size_t n;
    start(FW_RESET_POWER, false);
    for (int i = 0; i < FW_HEALTH_TICKS; i++) fw_app_report(&r.a);
    CHECK(up(FW_HEALTH_TICKS, b, &n) && n == HE_LEN && rd32(b + HE_AUX) == 0 && rd32(b + HE_AUX + 24) == FW_AUX_NEVER); /* nothing yet: age never */
    esp_line(10.0, 5);
    esp_line(10.02, 6);
    esp_line(10.08, 9);                                            /* 7 and 8 lost: two gaps */
    const char *noise = "$ESP,1,2*00\r\n$G474,3*";              /* a bad checksum, and a line cut short by the next */
    fw_app_aux_rx(&r.a, 10.09, (const uint8_t *)noise, strlen(noise), 2);
    esp_line(10.1, 10);
    uint32_t bytes = r.a.aux.bytes;
    r.a.core.now = 10.35;                                          /* the core's clock: 250 ms after the last good line */
    r.nout = 0;
    for (int i = 0; i < FW_HEALTH_TICKS; i++) fw_app_report(&r.a);
    CHECK(up(FW_HEALTH_TICKS, b, &n) && n == HE_LEN);
    CHECK(rd32(b + HE_AUX) == bytes && rd32(b + HE_AUX + 4) == 4 && rd32(b + HE_AUX + 8) == 2 && rd32(b + HE_AUX + 12) == 2);
    CHECK(rd32(b + HE_AUX + 16) == 2 && rd32(b + HE_AUX + 20) == 10 && rd32(b + HE_AUX + 24) == 250);
    CHECK(r.naux == 0);
    for (int i = 2 * FW_HEALTH_TICKS; i < FW_AUX_TICKS; i++) fw_app_report(&r.a);
    CHECK(r.naux == 1 && strcmp(r.aux, "$G474,0*6C\r\n") == 0);   /* the 800th tick: the G474's first line */
    nmea_rx back = {0};
    int good = 0;
    for (const char *p = r.aux; *p; p++) good += nmea_feed(&back, *p);
    CHECK(good == 1 && strcmp(back.buf, "G474,0") == 0);
}

static void a_host_line_goes_to_the_esp_checksummed_and_is_answered(void) {
    uint8_t body[96];
    start(FW_RESET_POWER, false);
    send(10.0, body, body_aux(body, 21, "ping"), false);
    CHECK(r.naux == 1 && strcmp(r.aux, "$ping*10\r\n") == 0 && r.a.ack == 21 && reply_is(0, 21, true, ""));
    char longest[FW_AUX_TEXT + 1];
    memset(longest, 'x', FW_AUX_TEXT), longest[FW_AUX_TEXT] = 0;
    send(10.0, body, body_aux(body, 22, longest), false);       /* the longest body fits one line */
    CHECK(r.naux == 2 && strlen(r.aux) == FW_AUX_TEXT + 6 && reply_is(1, 22, true, ""));
    send(10.0, body, body_aux(body, 23, "a$b"), false);         /* a $ would start a line inside the line */
    send(10.0, body, body_aux(body, 24, ""), false);
    r.aux_full = true;
    send(10.0, body, body_aux(body, 25, "ping"), false);
    CHECK(r.naux == 2 && r.a.ack == 25);
    CHECK(reply_is(2, 23, false, "a line body is printable ASCII without $ or *") && reply_is(3, 24, false, "an empty line"));
    CHECK(reply_is(4, 25, false, "the ESP link's transmit buffer is full"));
    body[3] = FW_AUX_TEXT + 1;                                    /* a body longer than a line is not a frame */
    uint32_t bad = r.a.de.bad;
    memset(body + 4, 'x', FW_AUX_TEXT + 1);
    send(10.0, body, 4 + FW_AUX_TEXT + 1, false);
    CHECK(r.a.de.bad == bad + 1 && r.nout == 5);
}

static void a_host_line_is_refused_where_there_is_no_esp_link(void) {
    uint8_t body[16];
    start_link(FW_RESET_POWER, false, false);
    send(10.0, body, body_aux(body, 3, "ping"), false);
    CHECK(reply_is(0, 3, false, "no ESP link on this machine"));
}

static void an_esp_line_that_is_not_a_heartbeat_goes_up_with_its_own_count(void) {
    uint8_t b[FW_WIRE_OUT];
    size_t n;
    char line[80];
    start(FW_RESET_POWER, false);
    esp_line(10.0, 1);                                            /* a heartbeat: counted, not sent up */
    CHECK(r.nout == 0);
    size_t k = nmea_format(line, sizeof line, "pong 123");
    r.accept = false;                                              /* the USB refuses the first: its seq is spent, the host sees a gap */
    fw_app_aux_rx(&r.a, 10.01, (const uint8_t *)line, k, 0);
    r.accept = true;
    fw_app_aux_rx(&r.a, 10.02, (const uint8_t *)line, k, 0);
    CHECK(r.nout == 2 && up(1, b, &n) && b[0] == WT_AUXLINE && rd16(b + 1) == 1 && b[3] == 8 && memcmp(b + 4, "pong 123", 8) == 0);
    CHECK(!r.out[1].droppable && r.a.aux.rx.good == 3 && r.a.aux.rx.bad == 0 && r.a.aux.last_seq == 1);
}

static void a_power_command_the_core_refuses_is_answered_with_its_reason_and_acked(void) {
    uint8_t body[8], b[FW_WIRE_OUT];
    size_t n;
    start(FW_RESET_POWER, false);
    send(1.0, body, body_power(body, 7, FW_POWER_ENABLE, 0), false);
    send(1.0, body, body_power(body, 8, FW_POWER_STOP, 0), false);
    send(1.0, body, body_power(body, 9, FW_POWER_REBOOT, 2), false);
    CHECK(r.a.powers == 3);
    CHECK(reply_is(0, 7, false, "enable: not while booting"));
    CHECK(reply_is(1, 8, false, "stop: not while booting"));
    CHECK(up(2, b, &n) && b[0] == WT_REPLY && rd16(b + RP_SEQ) == 9 && b[RP_OK] == 0);
    CHECK(strstr((const char *)(b + RP_TEXT), "reboot: not while booting") != NULL);
    fw_app_report(&r.a);
    CHECK(up(3, b, &n) && rd16(b + ST_ACK) == 9); /* the ack: the last command heard, refused or not */
}

static void config_with_a_duplicate_address_is_refused_and_no_crc_is_set(void) {
    uint8_t body[64], b[FW_WIRE_OUT];
    static const uint8_t dup[FW_N] = {1, 1, 3, 4, 5, 6};
    size_t n;
    start(FW_RESET_POWER, false);
    send(1.0, body, body_config(body, 3, dup), false);
    CHECK(r.a.configs == 1 && r.a.ack == 3);
    CHECK(reply_is(0, 3, false, "config: addresses must be 1-6, each once"));
    fw_app_report(&r.a);
    CHECK(up(1, b, &n) && rd32(b + ST_CRC) == 0); /* the STATUS CRC stays 0 until a CONFIG is taken */
}

static void a_valid_config_is_taken_and_its_crc_reaches_status(void) {
    uint8_t body[64], b[FW_WIRE_OUT];
    static const uint8_t addr[FW_N] = {1, 2, 3, 4, 5, 6};
    size_t n;
    start(FW_RESET_POWER, false);
    send(1.0, body, body_config(body, 4, addr), false);
    CHECK(reply_is(0, 4, true, ""));
    CHECK(r.a.configs == 1 && r.a.core.cfg_crc != 0);
    fw_app_report(&r.a);
    CHECK(up(1, b, &n) && rd32(b + ST_CRC) == r.a.core.cfg_crc && rd16(b + ST_ACK) == 4);
}

static void origin_before_any_config_is_refused_and_acked(void) {
    uint8_t body[16];
    start(FW_RESET_POWER, false);
    send(1.0, body, body_origin(body, 5), false);
    CHECK(r.a.configs == 1 && r.a.ack == 5);
    uint8_t b[FW_WIRE_OUT];
    size_t n;
    CHECK(up(0, b, &n) && b[0] == WT_REPLY && rd16(b + RP_SEQ) == 5 && b[RP_OK] == 0);
    CHECK(strstr((const char *)(b + RP_TEXT), "no CONFIG yet") != NULL);
}

static void a_target_while_not_on_is_counted_as_taken_and_makes_no_reply(void) {
    uint8_t body[40], b[FW_WIRE_OUT];
    size_t n;
    start(FW_RESET_POWER, false);
    send(1.0, body, body_target(body, FW_NONE_US), false);
    send(1.01, body, body_target(body, 5000000), false); /* a tagged one takes the same path while not ON */
    CHECK(r.a.targets == 2 && r.a.core.state == FW_BOOTING && r.nout == 0);
    fw_app_report(&r.a);
    CHECK(up(0, b, &n) && rd16(b + ST_TGT) == 2); /* STATUS tgt: the TARGETs the core took */
}

static void frames_in_one_read_each_get_their_own_reply_in_order(void) {
    uint8_t body[64], stream[128];
    size_t n = 0, k;
    start(FW_RESET_POWER, false);
    k = host_frame(stream, body, body_power(body, 11, FW_POWER_STOP, 0), false);
    n += k;
    k = host_frame(stream + n, body, body_origin(body, 12), false);
    n += k;
    fw_app_rx(&r.a, 1.0, stream, n);
    CHECK(r.nout == 2 && reply_is(0, 11, false, "stop: not while booting") && reply_is(1, 12, false, "config: origin: no CONFIG yet"));
}

static void a_frame_split_across_reads_is_joined_when_the_reads_are_close(void) {
    uint8_t body[16], f[64];
    start(FW_RESET_POWER, false);
    size_t k = host_frame(f, body, body_origin(body, 21), false);
    fw_app_rx(&r.a, 1.00, f, 5);
    fw_app_rx(&r.a, 1.01, f + 5, k - 5); /* 10 ms later: the same session */
    CHECK(r.a.configs == 1 && r.a.bad_frames == 0 && r.nout == 1);
    CHECK(reply_is(0, 21, false, "config: origin: no CONFIG yet"));
}

static void a_partial_frame_of_a_closed_session_is_dropped_so_the_next_command_survives(void) {
    uint8_t body[16], f[64];
    start(FW_RESET_POWER, false);
    size_t k = host_frame(f, body, body_origin(body, 22), false);
    fw_app_rx(&r.a, 1.00, f, 5);          /* the first bytes of a frame, then the session closes */
    k = host_frame(f, body, body_origin(body, 23), false);
    fw_app_rx(&r.a, 1.20, f, k);          /* the next session's whole command, 200 ms later */
    CHECK(r.a.bad_frames == 1 && r.a.configs == 1);
    CHECK(r.nout == 1 && reply_is(0, 23, false, "config: origin: no CONFIG yet"));
}

static void a_frame_with_a_bad_crc_is_dropped_and_the_stream_goes_on(void) {
    uint8_t body[16];
    start(FW_RESET_POWER, false);
    send(1.0, body, body_origin(body, 31), true);
    CHECK(r.a.bad_frames == 1 && r.a.configs == 0 && r.nout == 0);
    send(1.01, body, body_origin(body, 32), false);
    CHECK(r.a.bad_frames == 1 && r.a.configs == 1);
    CHECK(reply_is(0, 32, false, "config: origin: no CONFIG yet"));
}

static void an_ambiguous_leg_is_named_in_the_health_field_the_host_reads(void) {
    uint8_t b[FW_WIRE_OUT];
    size_t n = 0;
    double q = 0.0;
    start(FW_RESET_LOWPOWER, false);
    const double turn = FW_TWO_PI / r.a.core.cfg.ratio;
    r.a.core.leg[2].q_ref = 0.40 * turn; /* 0.40 of a turn from the residue 0: past the window (AMBIGUOUS), so fw_turn_pick refuses leg 2 for real */
    CHECK(!fw_turn_pick(&r.a.core, 2, 0.0, &q) && r.a.core.leg[2].amb);
    r.nout = 0;
    for (int i = 0; i < FW_HEALTH_TICKS; i++) fw_app_report(&r.a); /* the copy loop in fw_app.c runs at the HEALTH tick */
    int i = 0;
    while (i < r.nout && !(up(i, b, &n) && b[0] == WT_HEALTH)) i++;
    CHECK(i < r.nout && n == HE_LEN);
    CHECK(b[HE_AMB] == 0x04);                                /* bit 2 only: the one leg refused */
    CHECK((int16_t)rd16(b + HE_AMB + 1 + 2 * 2) == -90);     /* its Δ: -9.0 deg, the tenths the fault text prints */
    CHECK((int16_t)rd16(b + HE_AMB + 1 + 2 * 0) == 0 && (int16_t)rd16(b + HE_AMB + 1 + 2 * 3) == 0); /* the clear legs carry nothing */
}

void ut_app(void) {
    a_non_power_reset_is_said_on_the_console_and_a_power_up_is_not();
    status_carries_the_identity_and_the_state_of_the_chip();
    status_the_port_refuses_is_counted_as_dropped();
    health_goes_out_every_80_status_ticks_and_is_not_droppable();
    an_ambiguous_leg_is_named_in_the_health_field_the_host_reads();
    health_up_ms_counts_from_the_boot_on_the_core_clock();
    the_esp_link_counts_reach_health_and_the_g474_answers_once_a_second();
    a_host_line_goes_to_the_esp_checksummed_and_is_answered();
    a_host_line_is_refused_where_there_is_no_esp_link();
    an_esp_line_that_is_not_a_heartbeat_goes_up_with_its_own_count();
    a_power_command_the_core_refuses_is_answered_with_its_reason_and_acked();
    config_with_a_duplicate_address_is_refused_and_no_crc_is_set();
    a_valid_config_is_taken_and_its_crc_reaches_status();
    origin_before_any_config_is_refused_and_acked();
    a_target_while_not_on_is_counted_as_taken_and_makes_no_reply();
    frames_in_one_read_each_get_their_own_reply_in_order();
    a_frame_split_across_reads_is_joined_when_the_reads_are_close();
    a_partial_frame_of_a_closed_session_is_dropped_so_the_next_command_survives();
    a_frame_with_a_bad_crc_is_dropped_and_the_stream_goes_on();
}
