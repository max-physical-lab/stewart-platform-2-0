/* The byte-level pieces on known values: the checksums, COBS, the SERVO42D frames (a captured F5 among them), the
 * bit-timing chooser. The Python parity tests (tests/test_g474c_*.py) compare these to the model on thousands more. */
#include <string.h>

#include "fw_bittime.h"
#include "fw_can42d.h"
#include "fw_log.h"
#include "fw_wire.h"
#include "ut.h"
#include "vectors.h"

static void checksums_and_cobs(void) {
    CHECK(fw_crc16((const uint8_t *)"123456789", 9) == 0x29B1);
    CHECK(fw_crc32((const uint8_t *)"123456789", 9) == 0xCBF43926u);
    uint8_t out[600], back[600];
    bool ok;
    const uint8_t a[] = {0x00}, b[] = {0x00, 0x00}, c[] = {1, 2, 0, 3};
    CHECK(fw_cobs_encode(a, 1, out) == 2 && out[0] == 1 && out[1] == 1);
    CHECK(fw_cobs_encode(b, 2, out) == 3 && out[0] == 1 && out[1] == 1 && out[2] == 1);
    const uint8_t want_c[] = {3, 1, 2, 2, 3};
    CHECK(fw_cobs_encode(c, 4, out) == 5 && memcmp(out, want_c, 5) == 0);
    uint8_t run[600];
    for (size_t n = 0; n < 600; n++) { /* every length around the 254-byte block edge round-trips */
        for (size_t i = 0; i < n; i++) run[i] = (uint8_t)(i % 7 == 3 ? 0 : 1 + i % 250);
        size_t k = fw_cobs_encode(run, n, out);
        size_t m = fw_cobs_decode(out, k, back, &ok);
        CHECK(ok && m == n && memcmp(back, run, n) == 0);
        for (size_t i = 0; i < k; i++) CHECK(out[i] != 0);
    }
    /* the fixture's vectors: canonical COBS (a 254-byte run is 0xFF + the run, no 0x01 after it); the old form still reads */
    CHECK(fw_cobs_encode(COBS_254_NONZERO_DATA, sizeof COBS_254_NONZERO_DATA, out) == sizeof COBS_254_NONZERO_ENC &&
          memcmp(out, COBS_254_NONZERO_ENC, sizeof COBS_254_NONZERO_ENC) == 0);
    CHECK(fw_cobs_encode(COBS_255_NONZERO_DATA, sizeof COBS_255_NONZERO_DATA, out) == sizeof COBS_255_NONZERO_ENC &&
          memcmp(out, COBS_255_NONZERO_ENC, sizeof COBS_255_NONZERO_ENC) == 0);
    CHECK(fw_cobs_decode(COBS_254_NONZERO_ENC, sizeof COBS_254_NONZERO_ENC, back, &ok) == 254 && ok &&
          memcmp(back, COBS_254_NONZERO_DATA, 254) == 0);
    memcpy(out, COBS_254_NONZERO_ENC, sizeof COBS_254_NONZERO_ENC);
    out[sizeof COBS_254_NONZERO_ENC] = 1; /* the earlier encoder's trailing 0x01 */
    CHECK(fw_cobs_decode(out, sizeof COBS_254_NONZERO_ENC + 1, back, &ok) == 254 && ok);
    const uint8_t bad1[] = {0}, bad2[] = {5, 'a', 'b'};
    fw_cobs_decode(bad1, 1, back, &ok);
    CHECK(!ok);
    fw_cobs_decode(bad2, 3, back, &ok);
    CHECK(!ok);
}

static void servo42d_frames(void) {
    fw_frame f;
    const uint8_t real[] = {0xF5, 0x01, 0x2C, 0xF0, 0x01, 0x40, 0x00, 0x56}; /* a captured F5 to address 3 (tests/test_g474c_dsp.py) */
    CHECK(!can42d_f5(&f, 3, 300, 240, 81920) && f.dlc == 8 && memcmp(f.d, real, 8) == 0);
    CHECK(can42d_f5(&f, 1, 3000, 0, 9000000) && f.d[4] == 0x7F && f.d[5] == 0xFF && f.d[6] == 0xFF); /* int24 saturates, and says so */
    CHECK(can42d_f5(&f, 1, 3000, 0, -9000000) && f.d[4] == 0x80 && f.d[5] == 0 && f.d[6] == 1); /* -8388607: the symmetric clip the Python model has */
    can42d_cmd(&f, 2, 0x92);
    CHECK(f.dlc == 2 && f.d[0] == 0x92 && f.d[1] == 0x94);
    can42d_silence(&f, 1, 300);
    const uint8_t sil[] = {0x98, 0x00, 0x00, 0x01, 0x2C, 0xC6};
    CHECK(f.dlc == 6 && memcmp(f.d, sil, 6) == 0);
    CHECK(can42d_quant(1.0) == 2608 && can42d_quant(-1.0) == -2608 && can42d_quant(0.0) == 0); /* rad -> counts of 16384 a turn, nearest */
    fw_reply r;
    const uint8_t rep[] = {0x31, 0, 0, 0, 0, 0x40, 0x00, 0x72}; /* id 1: 0x31 + 6 bytes + crc */
    fw_frame g;
    uint8_t body[7] = {0x31, 0, 0, 0, 0, 0x40, 0x00};
    can42d_make(&g, 1, body, 7);
    CHECK(g.d[7] == rep[7] && can42d_parse(1, g.d, 8, &r) && r.code == 0x31 && r.val == 0x4000);
    g.d[3] ^= 1;
    CHECK(!can42d_parse(1, g.d, 8, &r)); /* a flipped bit fails the checksum */
    CHECK(!can42d_parse(2, (const uint8_t[]){0x31, 0, 0, 0, 0, 0x40, 0x00, 0x72}, 8, &r)); /* another address' checksum */
}

static void bit_timing(void) {
    fw_bittime t;
    CHECK(fw_bittime_choose(40000000, 500000, 0.8, &t) && t.presc == 4 && t.seg1 == 15 && t.seg2 == 4 && t.sjw == 4 && t.tq == 20);
    CHECK(fw_bittime_choose(24000000, 500000, 0.8, &t) && t.presc == 2 && t.seg1 == 18 && t.seg2 == 5 && t.tq == 24);
    CHECK(fw_bittime_choose(8000000, 500000, 0.8, &t) && t.presc == 1 && t.seg1 == 12 && t.seg2 == 3 && t.sjw == 3 && t.tq == 16); /* the DRG ST-10: 81.25 % */
    CHECK(fw_bittime_choose(170000000, 500000, 0.8, &t) && t.presc == 17 && t.tq == 20); /* the PLL would do, too */
    CHECK(!fw_bittime_choose(25000001, 500000, 0.8, &t));
}

static void console_lines(void) {
    char s[96];
    fw_log_alert(s, sizeof s, 1, 0x1A0, 123456, 123000, 122900, 2);
    CHECK(strcmp(s, "A 1 1a0 123456 123000 122900 2\n") == 0); /* the bridge's "A", the bus after the letter */
    fw_log_giveup(s, sizeof s, 2, 1.5000004, 1);
    CHECK(strcmp(s, "X 2 1500000 1\n") == 0);
    fw_log_status(s, sizeof s, 0, "RUNNING", 0, 0, 1, 2, 3, 4);
    CHECK(strcmp(s, "S 0 RUNNING 0 0 1 2 3 4\n") == 0);
}

void ut_codec(void) {
    checksums_and_cobs();
    servo42d_frames();
    bit_timing();
    console_lines();
}
