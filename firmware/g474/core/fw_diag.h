/* The diagnosis words' text, as a function of the chip's own state (plain C99, no HAL: the board and the emulator build it alike).
 *
 * LOG! (the console's last lines, the load and delivery counters, the watchdog's registers) is assembled here from a fw_diag the caller
 * fills: the board from its counters (firmware/g474/src/hal_core.c, hal_stall.c, usb_link.c, the IWDG registers), the emulator from its own models
 * (firmware/g474/test/sim_app.c). A field the caller does not model is 0; nothing here invents a value. The console history is the ring of the lines the
 * core's console said (fw_hist), kept by whoever emits them: the board's hal_uart.c, the emulator's sim_app.c.
 */
#ifndef FW_DIAG_H
#define FW_DIAG_H

#include <stddef.h>
#include <stdint.h>

#include "fw_core.h"

/* The console history: the last lines, whatever the UART did; a full ring keeps the newest bytes. */
#define FW_HIST_N 1536
typedef struct {
    char buf[FW_HIST_N];
    size_t n; /* bytes ever put (the ring holds the last FW_HIST_N of them) */
} fw_hist;

void fw_hist_put(fw_hist *h, const char *s, size_t n);
/* the oldest first, up to max bytes (the newest of them); returns the length written */
size_t fw_hist_read(const fw_hist *h, char *out, size_t max);

/* The size of the LOG! text: six legs with ten-digit counters and the longest boot notes (about 3.9 KB), then the console history in what is left. */
#define FW_DIAG_TEXT_N 4736

/* The chip's own counters as LOG! reports them. */
typedef struct {
    uint32_t usb_n, usb_max;                       /* USB packets in, and the worst one's cycles */
    uint32_t prof_n[2], prof_sum[2], prof_max[2];  /* [0] the tick event, [1] a CAN rx: count, cycles sum, worst (cycles) */
    uint32_t prof_irq, prof_total;                 /* CPU load while ON: samples in an interrupt handler, all samples */
    uint32_t starve_n, starve_max;                 /* main-loop starvations of 30 ms or more, and the longest (ms) */
    uint32_t iwdg_pr, iwdg_rlr;                    /* the watchdog's prescaler and reload registers */
    int boot_reset;                                /* why the chip reset (the reset's code) */
    const char *boot_note, *boot_note2;            /* this boot's reason and its detail lines */
    const fw_hist *hist;                           /* the console history (NULL: none) */
} fw_diag;

/* A console word on the USB link ("LOG!\n", "TRC!\n"), matched byte by byte in the link's stream before the bytes go on to the core. */
typedef struct {
    const char *word;
    uint8_t n;   /* its length, the newline included */
    uint8_t at;  /* the bytes of it matched so far */
} fw_word;

/* feed one byte: true on the byte that completes the word (the matcher starts over) */
int fw_word_feed(fw_word *w, uint8_t c);

/* LOG!: the text into out (cap bytes), the N, M, P and per-leg L lines, then the console history, then "LOG end\n". The legs are cut at the
 * first that does not fit, the history takes the room left, and "LOG end\n" always ends the text: nothing is written past cap. Returns the
 * length, which is at most cap; the board writes it in 128-byte chunks. legs: the core's fw_leg array of nlegs (FW_N) legs. */
size_t fw_diag_log(const fw_diag *d, const fw_leg *legs, int nlegs, char *out, size_t cap);

#endif
