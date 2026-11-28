/* The diagnosis words' text (fw_diag.h). Plain C99: the board's usb_link.c and the emulator's sim_app.c call it. */
#include "fw_diag.h"

#include <math.h>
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
    if (!h) return 0;
    size_t n = h->n < FW_HIST_N ? h->n : FW_HIST_N, from = h->n - n;
    if (n > max) { from += n - max; n = max; }
    for (size_t i = 0; i < n; i++) out[i] = h->buf[(from + i) % FW_HIST_N];
    return n;
}

size_t fw_diag_log(const fw_diag *d, const fw_leg *legs, int nlegs, char *out, size_t cap) {
size_t m = (size_t)snprintf(out, cap, "N %s|reset=%d\nM %s\nP tick n=%lu avg=%lu max=%lu rx n=%lu avg=%lu max=%lu usb n=%lu max=%lu (cycles; 170 MHz) cpu: %lu of %lu ON samples (1 kHz) in an interrupt handler, main loop starved 30 ms or more: %lu times, longest %lu ms, iwdg pr=%lu rlr=%lu\n", d->boot_note, (int)d->boot_reset, d->boot_note2,
                                    (unsigned long)d->prof_n[0], (unsigned long)(d->prof_sum[0] / (d->prof_n[0] ? d->prof_n[0] : 1)), (unsigned long)d->prof_max[0],
                                    (unsigned long)d->prof_n[1], (unsigned long)(d->prof_sum[1] / (d->prof_n[1] ? d->prof_n[1] : 1)), (unsigned long)d->prof_max[1], (unsigned long)d->usb_n, (unsigned long)d->usb_max, (unsigned long)d->prof_irq, (unsigned long)d->prof_total, (unsigned long)d->starve_n, (unsigned long)d->starve_max, (unsigned long)d->iwdg_pr, (unsigned long)d->iwdg_rlr);
    for (int q = 0; q < nlegs && m + 80 < cap; q++) { /* the delivery's health per leg: slots skipped / read slips since boot, the tick fit's restarts, locked now (a drive that is not has its reads carried by its partners' gaps) */
                const fw_leg *lg = &legs[q];
                m += (size_t)snprintf(out + m, cap - m, "L %d skips=%ld slips=%ld epoch=%lu locked=%d stalls=%ld worst=%.1f wait=%.1f rt=%.1f asks=%ld ms restart=%ld unlocked=%ld unl_ticks=%ld/%ld old=%ld,%ld,%ld,%ld,%ld,%ld,%ld,%ld ref=%ld,%ld,%ld,%ld tick n=%lu err_us<10,20,50,100,200,more=%lu,%lu,%lu,%lu,%lu,%lu\n", q, (long)lg->skips, (long)lg->slips, (unsigned long)lg->tick.epoch, isfinite(lg->slot_t), (long)lg->st_n, lg->st_gap * 1e3, lg->st_wait * 1e3, lg->st_rt * 1e3, (long)lg->st_asks, (long)lg->st_ep, (long)lg->st_unl, (long)lg->unl_ticks, (long)lg->on_ticks, (long)lg->old_n[0], (long)lg->old_n[1], (long)lg->old_n[2], (long)lg->old_n[3], (long)lg->old_n[4], (long)lg->old_n[5], (long)lg->old_n[6], (long)lg->old_n[7], (long)lg->old_n[8], (long)lg->old_n[9], (long)lg->old_n[10], (long)lg->old_n[11], (unsigned long)lg->tick.st_n, (unsigned long)lg->tick.st_h[0], (unsigned long)lg->tick.st_h[1], (unsigned long)lg->tick.st_h[2], (unsigned long)lg->tick.st_h[3], (unsigned long)lg->tick.st_h[4], (unsigned long)lg->tick.st_h[5]);
    }
    m += fw_hist_read(d->hist, out + m, cap - m);
    if (m + 8 <= cap) m += (size_t)snprintf(out + m, cap - m, "LOG end\n"); /* the terminator: a host reading the link stops here (host/realdiag.py) */
    return m;
}
