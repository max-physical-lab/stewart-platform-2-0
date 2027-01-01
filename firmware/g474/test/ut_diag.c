/* LOG! (firmware/g474/core/fw_diag.c) with the largest counters the fields hold (ten digits) and six legs. Every buffer is malloc'd at exactly the size
 * given, so AddressSanitizer (CFLAGS=-fsanitize=address,undefined make test) reports any byte written past it. At every size the text stays
 * inside the buffer and the terminator "LOG end\n" ends it; at the board's size all six legs are whole. */
#include "fw_cfg.h"
#include "ut.h"
#if FW_N == 6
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
    for (int k = 0; k < 2; k++) d.prof_n[k] = d.prof_max[k] = biggest;
    d.prof_sum[0] = d.prof_sum[1] = biggest;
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

/* the console word matcher: a byte that breaks a partial match restarts it at a lead L, and the word completes on its last byte only */
static void console_words_match_byte_by_byte(void) {
    fw_word w = {"LOG!\n", 5, 0};
    const char *s = "LOLOG!\nLOG!X";
    int hits = 0, at = -1;
    for (size_t i = 0; s[i]; i++)
        if (fw_word_feed(&w, (uint8_t)s[i])) { hits++; at = (int)i; }
    CHECK(hits == 1 && at == 6);
    CHECK(w.at == 0); /* the X after the unfinished "LOG!" breaks the match: the matcher starts over */
}

/* the console history: a read gives the newest bytes that fit, and a wrapped ring keeps the last FW_HIST_N bytes put */
static void console_history_keeps_the_newest_bytes(void) {
    static fw_hist h;
    static char all[FW_HIST_N], big[FW_HIST_N + 3];
    char out[16];
    CHECK(fw_hist_read(&h, out, sizeof out) == 0); /* nothing put yet */
    fw_hist_put(&h, "abcdef", 6);
    CHECK(fw_hist_read(&h, out, 4) == 4 && memcmp(out, "cdef", 4) == 0);
    CHECK(fw_hist_read(&h, out, 16) == 6 && memcmp(out, "abcdef", 6) == 0);
    for (size_t i = 0; i < sizeof big; i++) big[i] = (char)('a' + i % 26);
    fw_hist_put(&h, big, sizeof big); /* wraps the ring */
    CHECK(fw_hist_read(&h, all, FW_HIST_N) == FW_HIST_N);
    CHECK(all[0] == big[3] && all[FW_HIST_N - 1] == big[sizeof big - 1]);
}

/* a chip with no traffic and no console history: zero rates (no divide by zero), no history text, the terminator last */
static void quiet_chip_reports_zero_rates_and_no_history(void) {
    static fw_leg legs[FW_N];
    static char out[FW_DIAG_TEXT_N];
    fw_diag z;
    memset(&z, 0, sizeof z);
    z.boot_note = "";
    z.boot_note2 = "";
    size_t m = fw_diag_log(&z, legs, FW_N, out, sizeof out);
    CHECK(m > 8 && m <= sizeof out && memcmp(out + m - 8, "LOG end\n", 8) == 0);
    CHECK(strstr(out, "P tick n=0 avg=0 max=0 rx n=0 avg=0 max=0") != NULL);
    CHECK(strstr(out, "\nL 5 ") != NULL && out[m - 9] == '\n'); /* the last leg line, then straight to the terminator */
}

/* the console's one writer (#518): a line an interrupt said is written by the thread's next put (or drain), whole and in the order it was said */
static char out_got[2048];
static size_t out_n;
static void out_take(void *ctx, const char *s, size_t n) {
    (void)ctx;
    memcpy(out_got + out_n, s, n);
    out_n += n;
}

static void interrupt_lines_wait_for_the_thread_and_come_out_whole_and_in_order(void) {
    static fw_hist h;
    static fw_irq_q q;
    char got[FW_HIST_N];
    memset(&h, 0, sizeof h);
    memset(&q, 0, sizeof q);
    out_n = 0;
    fw_console_put(&h, &q, out_take, NULL, "L1 thread\n", 10);
    CHECK(fw_irq_put(&q, "A 1 interrupt\n", 14));
    size_t n = fw_hist_read(&h, got, sizeof got);
    CHECK(n == 10 && memcmp(got, "L1 thread\n", 10) == 0); /* the interrupt's line is not in the history: only the thread writes it */
    CHECK(fw_irq_put(&q, "E 2 interrupt\n", 14));
    fw_console_put(&h, &q, out_take, NULL, NULL, 0); /* the main loop's drain alone */
    const char *drained = "L1 thread\nA 1 interrupt\nE 2 interrupt\n";
    n = fw_hist_read(&h, got, sizeof got);
    CHECK(n == strlen(drained) && memcmp(got, drained, n) == 0);
    fw_console_put(&h, &q, out_take, NULL, "L3 thread\n", 10);
    const char *want = "L1 thread\nA 1 interrupt\nE 2 interrupt\nL3 thread\n";
    n = fw_hist_read(&h, got, sizeof got);
    CHECK(n == strlen(want) && memcmp(got, want, n) == 0); /* the thread's own line comes after the ones said before it */
    CHECK(out_n == strlen(want) && memcmp(out_got, want, out_n) == 0); /* and out the same way */
    CHECK(fw_irq_get(&q, got, sizeof got) == 0); /* drained: nothing is left to write twice */
    CHECK(!fw_irq_put(&q, "", 0) && q.dropped == 0); /* an empty line is nothing */
}

static void the_interrupts_queue_drops_what_has_no_room_and_wraps_around_whole_lines(void) {
    static fw_irq_q q;
    char got[FW_IRQ_LINE_MAX + 1], line[100];
    memset(&q, 0, sizeof q);
    memset(line, 'x', sizeof line);
    int put = 0;
    while (fw_irq_put(&q, line, sizeof line)) put++;
    CHECK(put == (FW_IRQ_Q_N - 1) / (sizeof line + 1)); /* each line is its length byte and its text; one slot stays free */
    CHECK(q.dropped == 1); /* the first that had no room: counted, not written */
    int read = 0;
    size_t k;
    while ((k = fw_irq_get(&q, got, sizeof got)) > 0) {
        CHECK(k == sizeof line && memcmp(got, line, k) == 0); /* whole, as put */
        read++;
    }
    CHECK(read == put);
    for (int i = 0; i < 2000; i++) { /* lines of many lengths go round the ring's end many times */
        char s[40];
        size_t len = 1 + (size_t)(i % 37);
        memset(s, 'a' + i % 26, sizeof s);
        CHECK(fw_irq_put(&q, s, len));
        size_t g = fw_irq_get(&q, got, sizeof got);
        CHECK(g == len && memcmp(got, s, len) == 0);
    }
    char longl[300];
    memset(longl, 'z', sizeof longl);
    CHECK(fw_irq_put(&q, longl, sizeof longl));
    CHECK(fw_irq_get(&q, got, sizeof got) == FW_IRQ_LINE_MAX); /* a longer line is cut to the line's maximum */
}


/* LOG!'s averages past 2^32 cycles (#551): the cycle sum is 64-bit, so a run of many events averages right (a 32-bit sum wrapped) */
static void the_averages_are_right_past_2_32_cycles(void) {
    static fw_leg none[FW_N];
    static char out[FW_DIAG_TEXT_N];
    fw_diag z;
    memset(&z, 0, sizeof z);
    z.boot_note = "";
    z.boot_note2 = "";
    z.prof_n[0] = 1000000u;
    z.prof_sum[0] = 7000000000ull; /* 7000 cycles a tick over a million ticks: the sum is past 2^32 */
    z.prof_max[0] = 9000u;
    z.prof_n[1] = 4u;
    z.prof_sum[1] = 3ull * 4294967296ull + 2000u; /* 3 * 2^32 + 2000 over four frames: the average is 3221225972 */
    z.prof_max[1] = 600u;
    size_t m = fw_diag_log(&z, none, FW_N, out, sizeof out);
    CHECK(m > 8 && m <= sizeof out);
    CHECK(strstr(out, "P tick n=1000000 avg=7000 max=9000 rx n=4 avg=3221225972 max=600 usb") != NULL);
}

/* what each interrupt cost (hal_isr.h) is the I line, between P and the legs: count, mean, worst, the sum in 1024s, per source, and past 2^32 cycles */
static void the_interrupt_costs_are_the_i_line(void) {
    static fw_leg none[FW_N];
    static char out[FW_DIAG_TEXT_N];
    fw_diag z;
    memset(&z, 0, sizeof z);
    z.boot_note = "";
    z.boot_note2 = "";
    z.isr_n[0] = 1000u;
    z.isr_sum[0] = 5000000000ull; /* past 2^32: the mean is 5000000, the sum in 1024s 4882812 */
    z.isr_max[0] = 90000u;
    z.isr_n[2] = 3u;
    z.isr_sum[2] = 900u;
    z.isr_max[2] = 500u;
    size_t m = fw_diag_log(&z, none, FW_N, out, sizeof out);
    CHECK(m > 8 && m <= sizeof out);
    CHECK(strstr(out, "\nI can1 n=1000 avg=5000000 max=90000 sum_k=4882812 can2 n=0 avg=0 max=0 sum_k=0 usb n=3 avg=300 max=500 sum_k=0 (cycles; sum_k in 1024s)\nL 0 ") != NULL);
}

/* the USB queue the board has (firmware/g474/src/usb_cdc.c: 2047 bytes, a write that does not fit is refused whole) and a host that takes bytes out of it */
#define SIM_RING 2047U
static size_t sim_used;
static char sim_got[2 * FW_DIAG_TEXT_N];
static size_t sim_got_n, sim_lost;
static size_t sim_space(void) { return SIM_RING - sim_used; }
static void sim_write(const char *p, size_t n) { /* hal_usb_write */
    if (SIM_RING - sim_used < n) {
        sim_lost += n;
        return;
    }
    memcpy(sim_got + sim_got_n, p, n);
    sim_got_n += n;
    sim_used += n;
}
static void sim_drain(size_t n) { sim_used = sim_used < n ? 0 : sim_used - n; }

static void a_text_longer_than_the_queue_is_not_lost_when_it_goes_out_by_pieces(void) {
    static char text[FW_DIAG_TEXT_N];
    for (size_t i = 0; i < sizeof text; i++) text[i] = i % 64 == 63 ? '\n' : (char)('A' + i % 26);
    const size_t sizes[] = {1, 127, 128, 129, 3233, 3400, FW_DIAG_TEXT_N}; /* (3233: the board's text of 12-13, whose last piece was 33 bytes) */
    for (size_t t = 0; t < sizeof sizes / sizeof sizes[0]; t++)
        for (size_t busy = 0; busy <= 1700; busy += 300) { /* the queue's bytes already waiting: the STATUS frames, a transfer in flight */
            fw_pieces s;
            fw_pieces_start(&s, text, sizes[t]);
            sim_used = busy;
            sim_got_n = sim_lost = 0;
            for (int turn = 0; turn < 100000 && s.at < s.n; turn++) {
                const char *p;
                for (int k = 0; k < 4; k++) { /* the main loop's turn (log_step) */
                    size_t n = fw_pieces_take(&s, sim_space(), &p);
                    if (!n) break;
                    sim_write(p, n);
                }
                sim_drain(64); /* the host takes one USB packet a turn */
            }
            CHECK(s.at == s.n && sim_lost == 0);
            CHECK(sim_got_n == sizes[t] && memcmp(sim_got, text, sizes[t]) == 0);
        }
    /* the burst it replaces: every 128 bytes written at once into the same queue, nobody draining (the 2 KB ring refuses what does not fit) */
    sim_used = 0;
    sim_got_n = sim_lost = 0;
    for (size_t o = 0; o < 3233; o += 128) sim_write(text + o, 3233 - o < 128 ? 3233 - o : 128);
    CHECK(sim_lost > 0 && sim_got_n < 3233);
    /* a queue with no room to spare gives nothing, and the text waits */
    fw_pieces s;
    const char *p = NULL;
    fw_pieces_start(&s, text, 500);
    CHECK(fw_pieces_take(&s, FW_PIECES_RESERVE, &p) == 0 && s.at == 0);
    CHECK(fw_pieces_take(&s, FW_PIECES_RESERVE + 1U, &p) == FW_PIECES_SIZE && p == text && s.at == FW_PIECES_SIZE);
}

void ut_diag(void) {
    the_interrupt_costs_are_the_i_line();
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
    console_words_match_byte_by_byte();
    console_history_keeps_the_newest_bytes();
    quiet_chip_reports_zero_rates_and_no_history();
    interrupt_lines_wait_for_the_thread_and_come_out_whole_and_in_order();
    the_interrupts_queue_drops_what_has_no_room_and_wraps_around_whole_lines();
    the_averages_are_right_past_2_32_cycles();
    a_text_longer_than_the_queue_is_not_lost_when_it_goes_out_by_pieces();
}
#else
UT_NOT_RUN(ut_diag, "six legs (the Stewart's numbers)")
#endif
