/* The diagnosis words' text (fw_diag.h). Plain C99: the board's usb_link.c and the emulator's sim_app.c call it. */
#include "fw_diag.h"

#include <math.h>
#include <stdarg.h>
#include <stdbool.h>
#include <stdio.h>
#include <string.h>

void fw_hist_put(fw_hist *h, const char *s, size_t n) {
    for (size_t i = 0; i < n; i++) h->buf[(h->n + i) % FW_HIST_N] = s[i];
    h->n += n;
}

int fw_word_feed(fw_word *w, uint8_t c) {
    w->at = (uint8_t)(c == (uint8_t)w->word[w->at] ? w->at + 1 : (c == (uint8_t)w->word[0] ? 1 : 0));
    if (w->at == w->n) {
        w->at = 0;
        return 1;
    }
    return 0;
}

size_t fw_hist_read(const fw_hist *h, char *out, size_t max) {
    if (!h || !out || max == 0) return 0; /* no room: nothing is read or written */
    size_t n = h->n < FW_HIST_N ? h->n : FW_HIST_N, from = h->n - n;
    if (n > max) { from += n - max; n = max; }
    for (size_t i = 0; i < n; i++) out[i] = h->buf[(from + i) % FW_HIST_N];
    return n;
}

/* the interrupts' queue: a byte ring with one slot kept empty, so head (written by the interrupts only) and tail (by the thread only) are
 * never written by both; the line's bytes are stored before head moves past them, and the compiler is told not to move them after it */
bool fw_irq_put(fw_irq_q *q, const char *s, size_t n) {
    if (n == 0) return false;
    if (n > FW_IRQ_LINE_MAX) n = FW_IRQ_LINE_MAX;
    size_t h = q->head, used = (h + FW_IRQ_Q_N - q->tail) % FW_IRQ_Q_N;
    if (n + 1 > FW_IRQ_Q_N - 1 - used) {
        q->dropped++;
        return false;
    }
    q->buf[h] = (char)n;
    for (size_t i = 0; i < n; i++) q->buf[(h + 1 + i) % FW_IRQ_Q_N] = s[i];
    __atomic_signal_fence(__ATOMIC_SEQ_CST);
    q->head = (h + 1 + n) % FW_IRQ_Q_N;
    return true;
}

size_t fw_irq_get(fw_irq_q *q, char *out, size_t max) {
    size_t t = q->tail;
    if (t == q->head) return 0;
    size_t n = (unsigned char)q->buf[t];
    size_t k = n < max ? n : max; /* (max is FW_IRQ_LINE_MAX at the one caller: a whole line) */
    for (size_t i = 0; i < k; i++) out[i] = q->buf[(t + 1 + i) % FW_IRQ_Q_N];
    __atomic_signal_fence(__ATOMIC_SEQ_CST);
    q->tail = (t + 1 + n) % FW_IRQ_Q_N;
    return k;
}

void fw_console_put(fw_hist *h, fw_irq_q *q, fw_out_fn out, void *ctx, const char *s, size_t n) {
    char line[FW_IRQ_LINE_MAX];
    size_t k;
    while ((k = fw_irq_get(q, line, sizeof line)) > 0) { /* the interrupts' lines first: they were said before s */
        fw_hist_put(h, line, k);
        out(ctx, line, k);
    }
    if (n) {
        fw_hist_put(h, s, n);
        out(ctx, s, n);
    }
}

/* the terminator: every LOG! text ends with it, so a host reading the link stops here (rtcore/crates/sp2-daemon/src/serial_handshake/console.rs read_diag_log) */
#define FW_LOG_END "LOG end\n"
#define FW_LOG_END_N (sizeof FW_LOG_END - 1)

/* Appends the formatted text at *m when it fits in out[0 .. lim): false, and *m unchanged, when it does not. vsnprintf gets the room left
 * plus one byte for its NUL, so it writes nothing past lim. */
static bool log_put(char *out, size_t lim, size_t *m, const char *fmt, ...) {
    if (*m >= lim) return false;
    va_list ap;
    va_start(ap, fmt);
    int k = vsnprintf(out + *m, lim - *m + 1, fmt, ap);
    va_end(ap);
    if (k < 0 || (size_t)k > lim - *m) return false;
    *m += (size_t)k;
    return true;
}

size_t fw_diag_log(const fw_diag *d, const fw_leg *legs, int nlegs, char *out, size_t cap) {
    if (!out || cap < FW_LOG_END_N) return 0; /* not even the terminator fits */
    const size_t lim = cap - FW_LOG_END_N; /* the text goes in out[0 .. lim): the terminator after it always fits */
    size_t m = 0;
    log_put(out, lim, &m, "N %s|reset=%d\nM %s\nP tick n=%lu avg=%lu max=%lu rx n=%lu avg=%lu max=%lu usb n=%lu max=%lu (cycles; 170 MHz) cpu: %lu of %lu ON samples (1 kHz) in an interrupt handler, main loop starved 30 ms or more: %lu times, longest %lu ms, iwdg pr=%lu rlr=%lu\n", d->boot_note, (int)d->boot_reset, d->boot_note2,
                                    (unsigned long)d->prof_n[0], (unsigned long)(d->prof_sum[0] / (d->prof_n[0] ? d->prof_n[0] : 1)), (unsigned long)d->prof_max[0],
                                    (unsigned long)d->prof_n[1], (unsigned long)(d->prof_sum[1] / (d->prof_n[1] ? d->prof_n[1] : 1)), (unsigned long)d->prof_max[1], (unsigned long)d->usb_n, (unsigned long)d->usb_max, (unsigned long)d->prof_irq, (unsigned long)d->prof_total, (unsigned long)d->starve_n, (unsigned long)d->starve_max, (unsigned long)d->iwdg_pr, (unsigned long)d->iwdg_rlr);
    /* what each interrupt that is not the tick event cost (hal_isr.h): count, mean, worst (cycles), and the sum in 1024-cycle units (a 32-bit count of them is 7 hours of handler time) */
#define ISR_AVG(k) (d->isr_n[k] ? (unsigned long)(d->isr_sum[k] / d->isr_n[k]) : 0UL)
    log_put(out, lim, &m, "I can1 n=%lu avg=%lu max=%lu sum_k=%lu can2 n=%lu avg=%lu max=%lu sum_k=%lu usb n=%lu avg=%lu max=%lu sum_k=%lu (cycles; sum_k in 1024s)\n",
            (unsigned long)d->isr_n[0], ISR_AVG(0), (unsigned long)d->isr_max[0], (unsigned long)(d->isr_sum[0] >> 10),
            (unsigned long)d->isr_n[1], ISR_AVG(1), (unsigned long)d->isr_max[1], (unsigned long)(d->isr_sum[1] >> 10),
            (unsigned long)d->isr_n[2], ISR_AVG(2), (unsigned long)d->isr_max[2], (unsigned long)(d->isr_sum[2] >> 10));
#undef ISR_AVG
    for (int q = 0; q < nlegs; q++) { /* the delivery's health per leg: slots skipped / read slips since boot, the tick fit's restarts, locked now (a drive that is not has its reads carried by its partners' gaps); the legs stop at the first one that does not fit */
                const fw_leg *lg = &legs[q];
                if (!log_put(out, lim, &m, "L %d skips=%ld slips=%ld epoch=%lu locked=%d stalls=%ld worst=%.1f wait=%.1f rt=%.1f asks=%ld ms restart=%ld unlocked=%ld unl_ticks=%ld/%ld old=%ld,%ld,%ld,%ld,%ld,%ld,%ld,%ld ref=%ld,%ld,%ld,%ld tick n=%lu err_us<10,20,50,100,200,more=%lu,%lu,%lu,%lu,%lu,%lu\n", q, (long)lg->skips, (long)lg->slips, (unsigned long)lg->tick.epoch, isfinite(lg->slot_t), (long)lg->st_n, lg->st_gap * 1e3, lg->st_wait * 1e3, lg->st_rt * 1e3, (long)lg->st_asks, (long)lg->st_ep, (long)lg->st_unl, (long)lg->unl_ticks, (long)lg->on_ticks, (long)lg->old_n[0], (long)lg->old_n[1], (long)lg->old_n[2], (long)lg->old_n[3], (long)lg->old_n[4], (long)lg->old_n[5], (long)lg->old_n[6], (long)lg->old_n[7], (long)lg->old_n[8], (long)lg->old_n[9], (long)lg->old_n[10], (long)lg->old_n[11], (unsigned long)lg->tick.st_n, (unsigned long)lg->tick.st_h[0], (unsigned long)lg->tick.st_h[1], (unsigned long)lg->tick.st_h[2], (unsigned long)lg->tick.st_h[3], (unsigned long)lg->tick.st_h[4], (unsigned long)lg->tick.st_h[5])) break;
    }
    m += fw_hist_read(d->hist, out + m, lim - m); /* the console history: the newest bytes that are left room for */
    memcpy(out + m, FW_LOG_END, FW_LOG_END_N);
    return m + FW_LOG_END_N;
}

void fw_pieces_start(fw_pieces *s, const char *text, size_t n) {
    s->text = text;
    s->n = n;
    s->at = 0;
}

size_t fw_pieces_take(fw_pieces *s, size_t space, const char **p) {
    if (s->at >= s->n || space <= FW_PIECES_RESERVE) return 0;
    size_t k = s->n - s->at < FW_PIECES_SIZE ? s->n - s->at : FW_PIECES_SIZE;
    *p = s->text + s->at;
    s->at += k;
    return k;
}
