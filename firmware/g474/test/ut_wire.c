/* The USB framing on the golden frames of tests/fixtures/wire_frames.json (vectors.h): what we send is those bytes, what
 * we receive is read as those values, and a stream joined late or damaged costs frames, never a wrong message. The
 * values below are the fixture's "fields". */
#include "fw_cfg.h"
#include "ut.h"
#if FW_N == 6
#include <math.h>
#include <string.h>

#include "fw_wire.h"
#include "ut.h"
#include "vectors.h"

static int feed(fw_deframer *d, const uint8_t *p, size_t n, fw_down *m) {
    int t = 0;
    for (size_t i = 0; i < n; i++) {
        int r = fw_deframer_push(d, p[i], m);
        if (r) t = r;
    }
    return t;
}

static void status_full(void) {
    fw_status_t s;
    memset(&s, 0, sizeof s);
    const double t[] = {1.5, 1.500125, NAN, 2.0, 2.5, 3.0}, q[] = {0.5, -0.25, NAN, 0.125, 0.0, 1.0};
    const int drive[] = {DV_ON, DV_OFF, DV_TRIPPED, DV_CLEARING, DV_ON, DV_ON};
    for (int i = 0; i < FW_N; i++) { s.t[i] = t[i]; s.q[i] = q[i]; s.drive[i] = drive[i]; }
    s.state = FW_ON; s.clearable = true; s.has_fault = true; s.now = 12.345678; s.off = -3.25; s.qok = 0x2F;
    snprintf(s.fault, sizeof s.fault, "%s", "a; b \xc3\xbc");
    uint8_t out[FW_WIRE_OUT];
    size_t n = fw_wire_status(out, 65535, &s, 0xDEADBEEF, 0x12345678, 43981, 258);
    CHECK(n == sizeof V_STATUS_FULL && memcmp(out, V_STATUS_FULL, n) == 0);
}

static void status_booting_nothing_read(void) {
    fw_status_t s;
    memset(&s, 0, sizeof s);
    for (int i = 0; i < FW_N; i++) { s.t[i] = NAN; s.q[i] = NAN; s.drive[i] = DV_OFF; }
    s.state = FW_BOOTING; s.now = NAN; s.off = NAN; s.qok = 0;
    uint8_t out[FW_WIRE_OUT];
    size_t n = fw_wire_status(out, 0, &s, 4660, 0, 65535, 0);
    CHECK(n == sizeof V_STATUS_BOOTING_NOTHING_READ && memcmp(out, V_STATUS_BOOTING_NOTHING_READ, n) == 0);
    s.has_fault = true; /* a fault text that is empty, or none: the same bytes */
    s.fault[0] = 0;
    n = fw_wire_status(out, 0, &s, 4660, 0, 65535, 0);
    CHECK(n == sizeof V_STATUS_BOOTING_NOTHING_READ && memcmp(out, V_STATUS_BOOTING_NOTHING_READ, n) == 0);
}

static void health_golden(void) {
    /* the golden HEALTH frame: the same counts and turns the fixture's "health" entry was framed from */
    static const uint32_t c[] = {1, 2, 3, 4, 5, 10, 11, 12, 13, 14, 15, 20, 21, 22, 23, 24, 25, 30, 31, 32, 33, 34, 35,
                                 40, 41, 42, 43, 44, 45, 50, 51, 52, 53, 54, 55};
    static const uint8_t ec[] = {37, 200, 5, 127};
    static const int16_t turns[] = {0, -1, -1, 0, 40, -40};
    fw_health_t h;
    memset(&h, 0, sizeof h);
    h.f5_deferred = c[0]; h.f5_clipped = c[1]; h.stray = c[2]; h.bad_crc = c[3]; h.tx_refused = c[4];
    for (int i = 0; i < FW_N; i++) {
        h.asks[i] = c[5 + i]; h.misses[i] = c[11 + i]; h.skips[i] = c[17 + i]; h.slips[i] = c[23 + i]; h.giveups[i] = c[29 + i];
    }
    h.tec[0] = ec[0]; h.tec[1] = ec[1]; h.rec[0] = ec[2]; h.rec[1] = ec[3];
    h.reset = 3; h.up_ms = 123456;
    for (int i = 0; i < FW_N; i++) h.turns[i] = turns[i];
    h.turns_crc = 0xDEADBEEF;
    h.aux_bytes = 61; h.aux_good = 62; h.aux_bad = 63; h.aux_uart_err = 64; h.aux_gaps = 65; h.aux_last_seq = 66; h.aux_age_ms = 0xFFFFFFFFU;
    h.fan.level = 500; h.fan.pm = 145; h.fan.duty = 160; h.fan.kick = 1;
    h.mpwr.on = 0; h.mpwr.ms = 4000000000U; h.mpwr.dwell_ms = 2500; /* the motor tail: off, saturated below u32 max, 2.5 s of dwell left */
    h.amb_mask = 0x12; h.amb_tenths[1] = -90; h.amb_tenths[4] = 80; /* the ambiguity tail (wire rev 3): legs 1 and 4 refused, Δ -9.0 and +8.0 deg */
    h.down_cobs = 7; h.down_crc = 8; h.down_overrun = 9; h.down_other = 10; /* the downlink tail: the frames dropped, by cause */
    h.quiet_n = 3; h.quiet_now = 1; h.quiet_max_ms = 450; /* the host-silence tail (#945): episodes, quiet now, the longest ms */
    h.tgt_late = 21; h.tgt_rejected = 22; h.tgt_slewed = 23; /* the TARGET-drops tail (#1158) */
    uint8_t out[FW_WIRE_OUT];
    size_t n = fw_wire_health(out, 9, &h);
    CHECK(n == sizeof V_HEALTH && memcmp(out, V_HEALTH, n) == 0);
}

static void replies(void) {
    uint8_t out[FW_WIRE_OUT];
    size_t n = fw_wire_reply(out, 3, true, "");
    CHECK(n == sizeof V_REPLY_OK && memcmp(out, V_REPLY_OK, n) == 0);
    n = fw_wire_reply(out, 4, false, "config: not while on");
    CHECK(n == sizeof V_REPLY_REFUSED && memcmp(out, V_REPLY_REFUSED, n) == 0);
}

static void what_we_receive(void) {
    fw_deframer d;
    fw_down m;
    fw_deframer_init(&d);
    const float want[] = {0.5f, -0.25f, 0.125f, 0.0f, -1.5f, 2.0f};
    CHECK(feed(&d, V_TARGET, sizeof V_TARGET, &m) == WT_TARGET && m.tag_us == 1250000 && memcmp(m.q, want, sizeof want) == 0);
    CHECK(feed(&d, V_TARGET_NO_TAG, sizeof V_TARGET_NO_TAG, &m) == WT_TARGET && m.tag_us == FW_NONE_US && memcmp(m.q, want, sizeof want) == 0);
    CHECK(feed(&d, V_POWER_ENABLE, sizeof V_POWER_ENABLE, &m) == WT_POWER && m.seq == 7 && m.action == FW_POWER_ENABLE);
    CHECK(feed(&d, V_POWER_RELEASE, sizeof V_POWER_RELEASE, &m) == WT_POWER && m.seq == 8 && m.action == FW_POWER_RELEASE);
    CHECK(feed(&d, V_POWER_STOP, sizeof V_POWER_STOP, &m) == WT_POWER && m.seq == 9 && m.action == FW_POWER_STOP);
    CHECK(feed(&d, V_POWER_CLEAR, sizeof V_POWER_CLEAR, &m) == WT_POWER && m.seq == 10 && m.action == FW_POWER_CLEAR);
    CHECK(feed(&d, V_POWER_REBOOT, sizeof V_POWER_REBOOT, &m) == WT_POWER && m.seq == 11 && m.action == FW_POWER_REBOOT && m.leg == 3);
    CHECK(feed(&d, V_CONFIG, sizeof V_CONFIG, &m) == WT_CONFIG && m.seq == 9);
    const uint8_t addr[] = {3, 1, 2, 4, 5, 6};
    const int8_t sign[] = {1, -1, 1, -1, 1, -1};
    const int16_t turns[] = {0, -3, 5, 0, 1, 40};
    CHECK(memcmp(m.addr, addr, 6) == 0 && memcmp(m.sign, sign, 6) == 0 && memcmp(m.turns, turns, sizeof turns) == 0);
    const uint16_t current[] = {3000, 1000, 100, 2500, 1500, 3000};
    CHECK(memcmp(m.current, current, sizeof current) == 0);
    CHECK(m.ref_mask == 0); /* the legacy frame: no tail */
    const float all[] = {0.5f, -0.25f, 1.0f, 0.125f, -1.5f, 2.0f}, some[] = {0.0f, 0.5f, 0.0f, 0.0f, 0.0f, -0.5f};
    CHECK(feed(&d, V_CONFIG_REF_ALL, sizeof V_CONFIG_REF_ALL, &m) == WT_CONFIG && m.seq == 12 && m.ref_mask == 0x3F && memcmp(m.q_ref, all, sizeof all) == 0);
    CHECK(memcmp(m.addr, addr, 6) == 0 && memcmp(m.turns, turns, sizeof turns) == 0 && memcmp(m.current, current, sizeof current) == 0); /* the wiring is the same frame's */
    CHECK(feed(&d, V_CONFIG_REF_SOME, sizeof V_CONFIG_REF_SOME, &m) == WT_CONFIG && m.ref_mask == 0x22 && memcmp(m.q_ref, some, sizeof some) == 0);
    CHECK(feed(&d, V_ORIGIN, sizeof V_ORIGIN, &m) == WT_ORIGIN && m.seq == 5 && m.turns[0] == 2 && m.turns[1] == FW_NO_TURN);
    CHECK(m.turns[2] == -7 && m.turns[3] == 40 && m.turns[4] == FW_NO_TURN && m.turns[5] == 0);
    CHECK(d.frames == 11 && d.bad == 0);
    CHECK(feed(&d, V_REPLY_OK, sizeof V_REPLY_OK, &m) == WT_NONE && d.bad == 1); /* an uplink frame is not ours to take */
}

static void a_damaged_stream(void) {
    fw_deframer d;
    fw_down m;
    fw_deframer_init(&d);
    uint8_t blob[400];
    size_t n = 0;
    blob[n++] = 0x13; blob[n++] = 0x37; blob[n++] = 0; /* joined mid-frame */
    memcpy(blob + n, V_POWER_STOP, sizeof V_POWER_STOP);
    n += sizeof V_POWER_STOP;
    uint8_t flipped[sizeof V_TARGET];
    memcpy(flipped, V_TARGET, sizeof flipped);
    flipped[9] ^= 0x10; /* one bit in a TARGET */
    memcpy(blob + n, flipped, sizeof flipped);
    n += sizeof flipped;
    memcpy(blob + n, V_TARGET, sizeof V_TARGET);
    n += sizeof V_TARGET;
    int got = 0, last = 0;
    for (size_t i = 0; i < n; i++)
        if ((last = fw_deframer_push(&d, blob[i], &m))) got++;
    CHECK(got == 2 && last == WT_TARGET && d.frames == 2 && d.bad == 2); /* the junk and the flipped one dropped, counted */
    for (int i = 0; i < 3000; i++) fw_deframer_push(&d, 1, &m); /* noise with no delimiter: dropped, not buffered forever */
    CHECK(d.n < sizeof d.buf && d.bad > 2);
    CHECK(fw_deframer_push(&d, 0, &m) == WT_NONE);
    CHECK(feed(&d, V_TARGET, sizeof V_TARGET, &m) == WT_TARGET); /* and back in step at the next frame */
}

static void long_text_is_cut_on_a_character(void) {
    uint8_t out[FW_WIRE_OUT];
    char t[300];
    memset(t, 'a', 198);
    memcpy(t + 198, "\xc3\x97\xc3\x97\xc3\x97", 7); /* the 200th byte falls inside the second character... */
    size_t n = fw_wire_reply(out, 1, false, t);
    uint8_t raw[FW_WIRE_OUT];
    bool ok;
    size_t m = fw_cobs_decode(out, n - 1, raw, &ok);
    CHECK(ok && raw[4] == 200 && m == 1 + 2 + 1 + 1 + 200 + 2); /* type seq ok len text crc: the first character fits whole */
    memset(t, 'a', 199);
    memcpy(t + 199, "\xc3\x97", 3);
    n = fw_wire_reply(out, 1, false, t);
    m = fw_cobs_decode(out, n - 1, raw, &ok);
    CHECK(ok && raw[4] == 199); /* the second does not fit: dropped whole */
}

static void the_longest_status_fits_the_output_buffer(void) {
    fw_status_t s;
    memset(&s, 0, sizeof s);
    s.has_fault = true;
    memset(s.fault, 'x', 190);
    uint8_t out[FW_WIRE_OUT];
    size_t n = fw_wire_status(out, 1, &s, 0, 0, 0, 0);
    CHECK(n <= FW_WIRE_OUT && out[n - 1] == 0);
}

/* the lamp's frames (LIGHT down, LIGHTST up): what the PC sends is read to the same fields, the answer is those bytes */
static void lamp_frames(void) {
    fw_deframer d;
    fw_down m;
    fw_deframer_init(&d);
    CHECK(feed(&d, V_LIGHT, sizeof V_LIGHT, &m) == WT_LIGHT && m.seq == 24 && m.light_level == 500);
    CHECK(feed(&d, V_LIGHT_QUERY, sizeof V_LIGHT_QUERY, &m) == WT_LIGHT && m.seq == 25 && m.light_level == FW_LIGHT_QUERY);
    CHECK(d.frames == 2 && d.bad == 0);
    uint8_t out[FW_WIRE_OUT];
    size_t n = fw_wire_lightst(out, 24, 500);
    CHECK(n == sizeof V_LIGHTSTATE && memcmp(out, V_LIGHTSTATE, n) == 0);
}

/* a follow fault's diagnosis (#1866): four registers answered, one asked and not answered, one never sent */
static void follow_diag_golden(void) {
    static const struct { uint8_t code, n, data[6]; double asked, took; } R[DG_END - 1] = {
        {0x39, 4, {0xFF, 0xFF, 0xEC, 0x00}, 0.004, 0.0011}, {0x35, 6, {0, 0, 0, 0, 0x12, 0x34}, 0.014, 0.0012}, {0x32, 2, {0xFF, 0xF9}, 0.024, 0.00105},
        {0x3E, 1, {0x01}, 0.034, 0.001}, {0x34, 0, {0}, 0.044, NAN}, {0x90, 0, {0}, NAN, NAN}};
    const double t = 12.345678;
    fw_diagrec d = {.n = 2, .leg = 4, .end = DE_CAP, .hold = DH_HELD, .t = t, .done = t + 0.08, .cmd = 12.5, .read = 10.25, .origin = 10.125};
    for (int k = 0; k < DG_END - 1; k++) {
        fw_dread *x = &d.rd[k];
        x->code = R[k].code;
        x->n = R[k].n;
        memcpy(x->data, R[k].data, sizeof x->data);
        x->asked = t + R[k].asked;
        x->answered = x->asked + R[k].took;
    }
    uint8_t out[FW_WIRE_OUT];
    size_t n = fw_wire_fdiag(out, &d);
    CHECK(n == sizeof V_FOLLOWDIAG && memcmp(out, V_FOLLOWDIAG, n) == 0);
}

/* MOTION (SC3, #1199): what the PC sends is read to the same fields */
static void motion_frame(void) {
    fw_deframer d;
    fw_down m;
    fw_deframer_init(&d);
    CHECK(feed(&d, V_MOTION, sizeof V_MOTION, &m) == WT_MOTION && m.seq == 26 && m.epoch == 3);
    CHECK(d.frames == 1 && d.bad == 0);
}

/* the motor supply's frames (fw_mpwr.c's levels, fw_wire.c's MPWR down and MPWRST up): what the PC sends is read to the same fields, the answer is those bytes */
static void motor_supply_frames(void) {
    fw_deframer d;
    fw_down m;
    fw_deframer_init(&d);
    CHECK(feed(&d, V_MPWR, sizeof V_MPWR, &m) == WT_MPWR && m.seq == 21 && m.mpwr_level == FW_MPWR_ON);
    CHECK(feed(&d, V_MPWR_OFF, sizeof V_MPWR_OFF, &m) == WT_MPWR && m.seq == 22 && m.mpwr_level == FW_MPWR_OFF);
    CHECK(feed(&d, V_MPWR_QUERY, sizeof V_MPWR_QUERY, &m) == WT_MPWR && m.seq == 23 && m.mpwr_level == FW_MPWR_QUERY);
    CHECK(d.frames == 3 && d.bad == 0);
    uint8_t out[FW_WIRE_OUT];
    fw_mpwr_state s = {1, 1500, 0};
    size_t n = fw_wire_mpwrst(out, 21, &s);
    CHECK(n == sizeof V_MPWRSTATE && memcmp(out, V_MPWRSTATE, n) == 0);
    s = (fw_mpwr_state){0, 4294967295U, 2500};
    n = fw_wire_mpwrst(out, 22, &s);
    CHECK(n == sizeof V_MPWRSTATE_OFF && memcmp(out, V_MPWRSTATE_OFF, n) == 0);
}

/* the downlink drops by cause (#519): one frame per cause, each on a deframer of its own so the counts are exact; bad is their sum */
static void downlink_drops_are_counted_by_their_cause(void) {
    fw_down m;
    fw_deframer d;
    fw_deframer_init(&d);
    const uint8_t not_cobs[] = {0x09, 0x01, 0x02, 0x00}; /* a code byte that runs past the frame */
    CHECK(feed(&d, not_cobs, sizeof not_cobs, &m) == WT_NONE && d.cobs == 1 && d.crc + d.overrun + d.other == 0 && d.bad == 1);
    fw_deframer_init(&d);
    uint8_t flipped[sizeof V_TARGET];
    memcpy(flipped, V_TARGET, sizeof flipped);
    flipped[9] ^= 0x10; /* one bit in a TARGET */
    CHECK(feed(&d, flipped, sizeof flipped, &m) == WT_NONE && d.crc == 1 && d.cobs + d.overrun + d.other == 0 && d.bad == 1);
    fw_deframer_init(&d);
    for (int i = 0; i < 2 * FW_MAX_FRAME + 9; i++) fw_deframer_push(&d, 0x11, &m); /* one byte more than the buffer, no delimiter: the frame is too long */
    CHECK(d.overrun == 1 && d.cobs + d.crc + d.other == 0 && d.bad == 1 && d.n == 0);
    fw_deframer_init(&d);
    const uint8_t one_byte_body[] = {0xEE}; /* a type no frame has: the CRC is right, the parse is not */
    uint16_t crc = fw_crc16(one_byte_body, 1);
    uint8_t raw[3] = {0xEE, (uint8_t)crc, (uint8_t)(crc >> 8)}, enc[8];
    size_t k = fw_cobs_encode(raw, 3, enc);
    enc[k++] = 0;
    CHECK(feed(&d, enc, k, &m) == WT_NONE && d.other == 1 && d.cobs + d.crc + d.overrun == 0 && d.bad == 1);
    fw_deframer_init(&d);
    const uint8_t half[] = {0x13, 0x37}; /* a session's frame, cut before its delimiter */
    CHECK(feed(&d, half, sizeof half, &m) == WT_NONE);
    fw_deframer_cut(&d);
    CHECK(d.other == 1 && d.n == 0 && d.bad == 1 && d.frames == 0);
}


void ut_wire(void) {
    motor_supply_frames();
    lamp_frames();
    follow_diag_golden();
    motion_frame();
    status_full();
    status_booting_nothing_read();
    health_golden();
    replies();
    what_we_receive();
    a_damaged_stream();
    long_text_is_cut_on_a_character();
    the_longest_status_fits_the_output_buffer();
    downlink_drops_are_counted_by_their_cause();
}
#else
UT_NOT_RUN(ut_wire, "six legs (the Stewart's numbers)")
#endif
