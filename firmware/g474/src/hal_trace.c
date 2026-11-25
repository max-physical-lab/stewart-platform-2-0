/* A flight recorder for the wire (bench diagnosis, no part of the core; only in the env drg_st10_trace, which also opens the RX filter to every ID): every frame queued (Q), sent (T, its SOF) and taken (R, its SOF),
 * in a ring; E is an FDCAN protocol error (id = the last error code LEC, d0 = TEC, d1 = REC, d2 = the HAL's error bits >> 16). The first line the console says that starts with X (a request unanswered 150 ms, given up on) freezes it, so the ring
 * then holds what the wire did up to the silence. `TRC!` over the link (no host session running) dumps the last TRC_DUMP records as text
 *   <t in 0.1 us, 32 bit> <bus><Q|T|R><id> <d0> <d1> <d2>
 * and arms it again. The time base is hal_now()'s (TIM2), so a record lines up with the STATUS's `now` after the host's clock fit. */
#include <stdio.h>
#include <string.h>

#include "hal_port.h"

#ifdef HAL_TRACE

#if defined(HAL_TRACE_F5) || defined(HAL_TRACE_CTL) || defined(HAL_TRACE_STALL) /* only the F5 frames on the wire (T) and the protocol errors: the ring then spans seconds of a quiet link and, once the host stops streaming, keeps the last F5s to every drive */
#define TRN 1024U /* (the RAM the code in RAM leaves: 8 KB) */
#else
#define TRN 4096U
#endif
#define TRC_DUMP TRN

typedef struct {
    uint32_t t;
    uint8_t kb, id, d0, d1, d2, pad[3];
} trec;

#define TRC_MAGIC 0x7AC3B00BU
static trec ring[TRN] __attribute__((section(".noinit"))); /* not cleared by a reset: a stall's watchdog reset leaves what led to it */
static volatile uint32_t n_rec __attribute__((section(".noinit")));
static volatile uint32_t magic __attribute__((section(".noinit")));
static volatile bool frozen;
static uint32_t dump_at, dump_end;
static bool dumping;

void hal_trace(int bus, char kind, uint32_t id, uint8_t dlc, const uint8_t *d, uint32_t t) {
    if (frozen) return;
#ifdef HAL_TRACE_STALL /* HAL_TRACE_STALL: the frames sent (T) and taken (R) and the errors, not the queueing: 1024 records reach ~0.25 s back */
    if (kind == 'Q') return;
#endif
#ifdef HAL_TRACE_CTL /* HAL_TRACE_CTL: every frame but F5 and the position/enable/trip/lag reads and their answers (the control frames of Enable, Release, Stop; the protocol errors of the two used buses) */
    if (kind == 'E') {
        if (bus > 1) return;
    } else if (dlc == 0 || d[0] == 0xF5 || d[0] == 0x31 || d[0] == 0x3A || d[0] == 0x3E || d[0] == 0x39) {
        return;
    }
#endif
#ifdef HAL_TRACE_F5
    if (kind != 'E' && !(kind == 'T' && dlc > 0 && d[0] == 0xF5)) return;
#endif
    trec *r = &ring[n_rec % TRN];
    r->t = t;
    r->kb = (uint8_t)((kind == 'Q' ? 0 : kind == 'T' ? 1 : kind == 'R' ? 2 : 3) | bus << 2 | (dlc & 15U) << 4);
    r->id = (uint8_t)id;
    r->d0 = dlc > 0 ? d[0] : 0;
    r->d1 = dlc > 1 ? d[1] : 0;
    r->d2 = dlc > 2 ? d[2] : 0;
    n_rec++;
}

void hal_trace_freeze(void) {
#ifndef HAL_TRACE_LIVE /* HAL_TRACE_LIVE: only the dump freezes the ring (a bench hunt that Releases and Enables many times keeps the last records, not the first run's) */
    frozen = true;
#endif
}

/* at boot: after a stall or a crash (keep) the ring of the run before it is kept and frozen until `TRC!` dumps it; else it starts empty */
void hal_trace_boot(bool keep) {
    if (keep && magic == TRC_MAGIC && n_rec) {
        frozen = true;
        return;
    }
    n_rec = 0;
    magic = TRC_MAGIC;
}

void hal_trace_dump_start(void) {
    frozen = true;
    uint32_t n = n_rec;
    uint32_t keep = n < TRC_DUMP ? n : TRC_DUMP;
    dump_end = n;
    dump_at = n - keep;
    dumping = true;
}

void hal_trace_step(void) {
    if (!dumping) return;
    char line[48];
    for (int budget = 24; budget > 0; budget--) { /* (a few lines a turn: the main loop must refresh the watchdog) thread level: the link's queue is written by interrupts too (the core's pump), so each write is its own critical section */
        __disable_irq();
        bool room = hal_usb_space() > 256U;
        if (room && dump_at == dump_end) {
            const char done[] = "TRC end\n";
            hal_usb_write(NULL, (const uint8_t *)done, sizeof done - 1, false);
            dumping = false;
            n_rec = 0;
            frozen = false;
            __enable_irq();
            return;
        }
        if (room) {
            const trec *r = &ring[dump_at % TRN];
            int m = snprintf(line, sizeof line, "%lu %d%c%u %02x %02x %02x\n", (unsigned long)r->t, (r->kb >> 2) & 3, "QTRE"[r->kb & 3], (unsigned)r->id, r->d0, r->d1, r->d2);
            hal_usb_write(NULL, (const uint8_t *)line, (size_t)m, false);
            dump_at++;
        }
        __enable_irq();
        if (!room) return;
    }
}
#endif /* HAL_TRACE */
