/* The USB framing on frames host/wire.py made (vectors.h): what we send is those bytes, what we receive is read as
 * those values, and a stream joined late or damaged costs frames, never a wrong message. */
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

static void what_we_send(void) {
    fw_status_t s;
    memset(&s, 0, sizeof s);
    const double t[] = {1.5, 1.5001, NAN, 2.0, 2.5, 3.0}, q[] = {0.1, -0.2, NAN, 0.3, 0.0, 1.0};
    const int drive[] = {DV_ON, DV_OFF, DV_TRIPPED, DV_CLEARING, DV_ON, DV_ON};
    for (int i = 0; i < FW_N; i++) { s.t[i] = t[i]; s.q[i] = q[i]; s.drive[i] = drive[i]; }
    s.state = FW_ON; s.clearable = true; s.has_fault = true; s.now = 12.345678; s.off = -3.25;
    snprintf(s.fault, sizeof s.fault, "%s", "a; b \xc3\xbc \xc3\x97");
    uint8_t out[FW_WIRE_OUT];
    size_t n = fw_wire_status(out, 65535, &s, 0xDEADBEEF, 0x12345678);
    CHECK(n == sizeof V_STATUS && memcmp(out, V_STATUS, n) == 0);
    n = fw_wire_reply(out, 3, true, "");
    CHECK(n == sizeof V_REPLY_OK && memcmp(out, V_REPLY_OK, n) == 0);
    n = fw_wire_reply(out, 4, false, "enable: legs [2] are tripped (0x3E): Clear first");
    CHECK(n == sizeof V_REPLY_NO && memcmp(out, V_REPLY_NO, n) == 0);
    s.has_fault = false; /* no fault: an empty text, whatever the buffer holds */
    n = fw_wire_status(out, 1, &s, 0, 0);
    CHECK(n > 100 && out[n - 2] != 0 && n < 140);
}

static void what_we_receive(void) {
    fw_deframer d;
    fw_down m;
    fw_deframer_init(&d);
    CHECK(feed(&d, V_TARGET, sizeof V_TARGET, &m) == WT_TARGET && m.tag_us == 123456789);
    const float want[] = {0.1f, -0.2f, 0.3f, 0.4f, -0.5f, 0.6f};
    CHECK(memcmp(m.q, want, sizeof want) == 0);
    CHECK(feed(&d, V_POWER_STOP, sizeof V_POWER_STOP, &m) == WT_POWER && m.seq == 7 && m.action == FW_POWER_STOP);
    CHECK(feed(&d, V_CONFIG, sizeof V_CONFIG, &m) == WT_CONFIG && m.seq == 9);
    const uint8_t addr[] = {3, 1, 2, 4, 5, 6};
    const int8_t sign[] = {1, -1, 1, -1, 1, -1};
    const int16_t turns[] = {0, -3, 5, 0, 1, 40};
    CHECK(memcmp(m.addr, addr, 6) == 0 && memcmp(m.sign, sign, 6) == 0 && memcmp(m.turns, turns, sizeof turns) == 0);
    CHECK(d.frames == 3 && d.bad == 0);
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

void ut_wire(void) {
    what_we_send();
    what_we_receive();
    a_damaged_stream();
    long_text_is_cut_on_a_character();
}
