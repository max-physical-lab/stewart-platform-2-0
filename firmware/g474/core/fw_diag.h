/* The diagnosis words' text, as a function of the chip's own state (plain C99, no HAL: the board and the emulator build it alike).
 *
 * LOG! (the console's last lines, the load and delivery counters, the watchdog's registers) is assembled here from a fw_diag the caller
 * fills: the board from its counters (firmware/g474/src/hal_core.c, hal_stall.c, usb_link.c, the IWDG registers), the emulator from its own models
 * (firmware/g474/test/sim_app.c). A field the caller does not model is 0; nothing here invents a value. The console history is the ring of the lines the
 * core's console said (fw_hist), written by one writer: the thread, through fw_console_put (the board's hal_uart.c, the emulator's sim_app.c).
 */
#ifndef FW_DIAG_H
#define FW_DIAG_H

#include <stdbool.h>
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

/* One writer for the history and the UART ring (#518). The thread writes them (fw_console_put: the main loop and the core's lines at thread
 * level). A line an interrupt says waits in fw_irq_q, a small queue of its own, and the thread's next write (or the main loop's drain) puts it
 * in the history and out first, in the order it was said: the history never has two writers in one line. The queue is single-producer per
 * line: every interrupt that says a line runs at HAL_PRIO_CORE and never preempts another (hal_port.h), and the thread is its one reader. */
#define FW_IRQ_Q_N 512       /* bytes: a line is one length byte and its text */
#define FW_IRQ_LINE_MAX 127  /* a longer line is cut to this */
typedef struct {
    volatile size_t head;      /* the next byte to write (the interrupts') */
    volatile size_t tail;      /* the next byte to read (the thread's); head == tail: empty */
    volatile unsigned dropped; /* lines the queue had no room for */
    char buf[FW_IRQ_Q_N];
} fw_irq_q;

/* an interrupt's line: false (and counted in dropped) when there is no room for it; an empty line is ignored */
bool fw_irq_put(fw_irq_q *q, const char *s, size_t n);
/* the thread's side: the oldest whole line into out (not NUL-terminated; out holds FW_IRQ_LINE_MAX bytes); returns its length, 0 when empty */
size_t fw_irq_get(fw_irq_q *q, char *out, size_t max);

/* where a written line goes besides the history (the board's UART ring, the emulator's console) */
typedef void (*fw_out_fn)(void *ctx, const char *s, size_t n);
/* the thread's writer: the queued lines first (each into the history and out), then s (n bytes; n 0: the drain alone) */
void fw_console_put(fw_hist *h, fw_irq_q *q, fw_out_fn out, void *ctx, const char *s, size_t n);

/* The size of the LOG! text: six legs with ten-digit counters and the longest boot notes (about 3.9 KB), then the console history in what is left. */
#define FW_DIAG_TEXT_N 4736

/* The chip's own counters as LOG! reports them. */
typedef struct {
    uint32_t usb_n, usb_max;                       /* USB packets in, and the worst one's cycles */
    uint32_t prof_n[2], prof_max[2];               /* [0] the tick event, [1] a CAN rx: count, worst (cycles) */
    uint64_t prof_sum[2];                          /* the cycles summed (64-bit: 2^32 cycles is about 25 s of handler time at 170 MHz) */
    uint32_t isr_n[3], isr_max[3];                 /* [0] FDCAN1, [1] FDCAN2, [2] USB: interrupts taken, worst handler (cycles); hal_isr.h */
    uint64_t isr_sum[3];                           /* their handler cycles summed */
    uint32_t prof_irq, prof_total;                 /* CPU load while ON: samples in an interrupt handler, all samples */
    uint32_t starve_n, starve_max;                 /* main-loop starvations of 30 ms or more, and the longest (ms) */
    uint32_t iwdg_pr, iwdg_rlr;                    /* the watchdog's prescaler and reload registers */
    int boot_reset;                                /* why the chip reset (the reset's code) */
    const char *boot_note, *boot_note2;            /* this boot's reason and its detail lines */
    const fw_hist *hist;                           /* the console history (NULL: none) */
} fw_diag;

/* A long text on a link whose queue holds less than the text (#518: the 3.4 KB LOG! written in one burst into the 2 KB USB ring lost whole 128-byte pieces
 * and still ended with "LOG end"). The thread takes it a piece at a time and only while the queue has room to spare, so nothing is dropped and the STATUS
 * frames keep their room. */
#define FW_PIECES_SIZE 128U   /* bytes a turn takes at most from the text, per piece */
#define FW_PIECES_RESERVE 256U /* the queue's room that is left alone (a piece is taken only above it) */
typedef struct {
    const char *text;
    size_t n, at; /* the text's length, and how much of it has been taken */
} fw_pieces;
void fw_pieces_start(fw_pieces *s, const char *text, size_t n);
/* the next piece for a queue that takes `space` bytes now: its length (0: none now, or the text is all taken) and where it is in *p; the piece counts as taken */
size_t fw_pieces_take(fw_pieces *s, size_t space, const char **p);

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
