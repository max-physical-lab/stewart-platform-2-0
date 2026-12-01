/* LOG! (core/fw_diag.c) with the largest counters the fields hold (ten digits) and six legs. Every buffer is malloc'd at exactly the size
 * given, so AddressSanitizer (CFLAGS=-fsanitize=address,undefined make test) reports any byte written past it. At every size the text stays
 * inside the buffer and the terminator "LOG end\n" ends it; at the board's size all six legs are whole. */
#include <stdlib.h>
#include <string.h>

#include "fw_diag.h"
#include "ut.h"

static fw_leg legs[FW_N];
static fw_hist hist;
static fw_diag d;

static void ten_digit_counters(void) {
    const long big = 9999999999L;
    const uint32_t biggest = 4294967295u; /* the largest uint32_t, ten digits */
    memset(legs, 0, sizeof legs);
    for (int q = 0; q < FW_N; q++) {
        fw_leg *lg = &legs[q];
        lg->skips = lg->slips = lg->st_n = lg->st_asks = lg->st_ep = lg->st_unl = lg->unl_ticks = lg->on_ticks = big;
        lg->tick.epoch = biggest;
        lg->slot_t = 1.0;
        lg->st_gap = lg->st_wait = lg->st_rt = 99999.9;
        for (int k = 0; k < 12; k++) lg->old_n[k] = big;
        lg->tick.st_n = biggest;
        for (int k = 0; k < 6; k++) lg->tick.st_h[k] = biggest;
    }
    memset(&d, 0, sizeof d);
    d.usb_n = d.usb_max = d.prof_irq = d.prof_total = d.starve_n = d.starve_max = biggest;
    d.iwdg_pr = d.iwdg_rlr = biggest;
    d.boot_reset = 255;
    d.boot_note = "a crash's place";
    d.boot_note2 = "the detail line";
    for (int k = 0; k < 2; k++) d.prof_n[k] = d.prof_sum[k] = d.prof_max[k] = biggest;
    for (size_t i = 0; i < FW_HIST_N; i++) hist.buf[i] = i % 40 == 39 ? '\n' : (char)('a' + i % 26);
    hist.n = 3 * FW_HIST_N; /* the ring has wrapped */
    d.hist = &hist;
}

/* the report into a buffer of exactly cap bytes; returns its length */
static size_t log_into(size_t cap, char **out_p) {
    char *out = malloc(cap);
    *out_p = out;
    if (!out) return 0;
    return fw_diag_log(&d, legs, FW_N, out, cap);
}

void ut_diag(void) {
    ten_digit_counters();
    for (size_t cap = 1; cap <= FW_DIAG_TEXT_N; cap++) {
        char *out;
        size_t m = log_into(cap, &out);
        CHECK(out != NULL);
        CHECK(m <= cap);
        if (out && cap >= 8) CHECK(m >= 8 && memcmp(out + m - 8, "LOG end\n", 8) == 0);
        free(out);
    }

    char *out;
    size_t m = log_into(FW_DIAG_TEXT_N, &out);
    CHECK(m <= FW_DIAG_TEXT_N);
    CHECK(out != NULL && strstr(out, "\nL 0 ") != NULL && strstr(out, "\nL 5 ") != NULL);
    free(out);

    /* the console history with no room: nothing written, nothing read past the buffer */
    char *none = malloc(1);
    CHECK(fw_hist_read(&hist, none, 0) == 0);
    CHECK(fw_hist_read(NULL, none, 1) == 0);
    free(none);
    char *some = malloc(10);
    CHECK(fw_hist_read(&hist, some, 10) == 10);
    free(some);
}
