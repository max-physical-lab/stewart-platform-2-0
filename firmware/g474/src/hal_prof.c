/* The statistical profile of the ON state (bench diagnosis, HAL_PRF: the trace env and drg_st10_prof): SysTick calls prof_sample with the
 * pc it interrupted; `PRF!` over the link (usb_link.c) has prof_step print the bins from the main loop. */
#include <stdio.h>

#include "app_priv.h"
#include "hal_port.h"

#ifdef HAL_PRF
/* a statistical profile of the ON state (bench diagnosis): the pc SysTick interrupts, 1 kHz, in 16-byte bins of the RAM image and 32-byte bins of the flash one; `PRF!` over the link prints the non-empty bins */
#define PRF_RAM_BINS 3328U /* 16 B bins from 0x20000000: up to 0x2000D000 (the RAM image is 0xB918 now: the window must cover _edata, else its samples fall off the profile, #796 12-13: 55% did) */
#define PRF_FL_BINS 2816U  /* 32 B bins from 0x08000000: up to 0x08016000 (_etext is 0x08015420 now) */
extern uint32_t _edata, _etext; /* link.ld: the end of the RAM image (.data, where the hot code runs) and of the flash code */
static uint16_t prof_ram[PRF_RAM_BINS], prof_fl[PRF_FL_BINS];
static uint32_t prof_out; /* samples whose pc fell outside both windows: PRFOUT says it, so a too-small window shows up instead of being read as "the rest" */
/* (pc bin, lr bin) pairs, sparse: a soft-double routine's caller is its lr, so "which code is paying for the arithmetic" is read from here */
#define PRF_PAIRS 2048U /* a power of two: the trace image's RAM budget (#521) leaves room for 2048 pairs, 4096 overflowed RAM by 9.4 KB */
static struct { uint32_t key; uint16_t n; } prof_pair[PRF_PAIRS];
static uint32_t prof_id(uint32_t a) { /* a code address as one 16-bit bin id: RAM image in 16 B bins (0..PRF_RAM_BINS-1), flash image in 32 B bins (PRF_RAM_BINS..) */
    if (a - 0x20000000U < PRF_RAM_BINS * 16U) return (a - 0x20000000U) >> 4;
    if (a - 0x08000000U < PRF_FL_BINS * 32U) return PRF_RAM_BINS + ((a - 0x08000000U) >> 5);
    return 0xFFFFU;
}
static bool prof_ret(uint32_t v) { /* v is the address after a call instruction (bl, or blx register) of the code image? */
    if (!(v & 1U)) return false;
    uint32_t a = v - 1U;
    if (!(a - 0x20000004U < (uint32_t)&_edata - 0x20000004U || a - 0x08000004U < (uint32_t)&_etext - 0x08000004U)) return false;
    uint16_t h2 = *(const uint16_t *)(a - 2U), h1 = *(const uint16_t *)(a - 4U);
    return ((h1 & 0xF800U) == 0xF000U && (h2 & 0xD000U) == 0xD000U) || (h2 & 0xFF87U) == 0x4780U;
}
static uint32_t prof_addr(uint32_t id) { return id < PRF_RAM_BINS ? 0x20000000U + id * 16U : 0x08000000U + (id - PRF_RAM_BINS) * 32U; }
void prof_sample(const uint32_t *sp, uint32_t exc) {
    uint32_t pc = sp[6];
    if (pc - 0x20000000U < sizeof prof_ram / sizeof prof_ram[0] * 16U) prof_ram[(pc - 0x20000000U) >> 4]++;
    else if (pc - 0x08000000U < sizeof prof_fl / sizeof prof_fl[0] * 32U) prof_fl[(pc - 0x08000000U) >> 5]++;
    else prof_out++;
    uint32_t who = sp[5]; /* the caller: lr, or, where the routine used lr as a scratch register (libgcc's soft doubles do), the first return address on the stack it interrupted */
    if (!prof_ret(who)) {
        const uint32_t *u = sp + ((exc & 0x10U) ? 8 : 26) + ((sp[7] >> 9) & 1U);
        who = 0;
        for (int k = 0; k < 16; k++)
            if (prof_ret(u[k])) {
                who = u[k];
                break;
            }
    }
    uint32_t key = prof_id(pc) << 16 | prof_id(who);
    for (unsigned h = (key * 2654435761U) >> 21, k = 0; k < 32U; k++, h = (h + 1U) & (PRF_PAIRS - 1U)) { /* >> 21: the top 11 bits, 2048 slots */
        if (prof_pair[h].n == 0U) prof_pair[h].key = key;
        if (prof_pair[h].key == key) {
            prof_pair[h].n++;
            break;
        }
    }
}

#ifdef HAL_PROF
/* #796 (skips vs the long handlers): per tick event, how late it ran against the wake that was armed for it, and the skips (F5 slots whose deadline had passed, fw_slots.c) that this event counted.
 * Lateness in buckets (50, 100, 200, 400, 800, 1250 us), and, where the lateness began at a handler that ended after the wake was due (the handlers all share one priority: a tick event waits for the one running), which
 * handler it was and how long it ran: "SKL" per lateness bucket, "SKB" per blocker x its duration, "SKO" the totals. */
volatile uint32_t isr_last_end, isr_last_cyc, isr_last_k;
#define SK_LATE 7U
#define SK_DUR 5U
static const uint16_t sk_late_us[SK_LATE - 1] = {50, 100, 200, 400, 800, 1250};
static const uint16_t sk_dur_us[SK_DUR - 1] = {100, 200, 400, 800};
static struct { uint32_t ev, ev_skip, skips; } sk_late[SK_LATE], sk_blk[ISR_N + 1U][SK_DUR];
static uint32_t sk_in_tick;
void prof_event(uint32_t late_ticks, uint32_t isr_end, uint32_t isr_cyc, uint32_t isr_k, uint32_t cyc_now, uint32_t dskips) {
    uint32_t late_us = (int32_t)late_ticks < 0 ? 0U : late_ticks / (BOARD_TICK_HZ / 1000000U); /* TIM2 counts at BOARD_TICK_HZ */
    unsigned b = 0;
    while (b < SK_LATE - 1U && late_us >= sk_late_us[b]) b++;
    sk_late[b].ev++;
    sk_late[b].skips += dskips;
    if (dskips) sk_late[b].ev_skip++;
    sk_in_tick += dskips;
    if (late_us < sk_late_us[0]) return; /* on time: nothing delayed it */
    uint32_t due_cyc = cyc_now - late_ticks * (BOARD_SYSCLK_HZ / BOARD_TICK_HZ); /* the cycle count at which the wake was due */
    unsigned k = ISR_N, d = 0;
    if ((int32_t)(isr_end - due_cyc) >= 0 && isr_k < ISR_N) { /* a handler ended after the wake was due: it was running when it came due */
        k = isr_k;
        uint32_t cus = isr_cyc / (BOARD_SYSCLK_HZ / 1000000U);
        while (d < SK_DUR - 1U && cus >= sk_dur_us[d]) d++;
    }
    sk_blk[k][d].ev++;
    sk_blk[k][d].skips += dskips;
    if (dskips) sk_blk[k][d].ev_skip++;
}
/* the x-th statistics line of the skip histogram (0 chars when its bucket is empty) */
static int sk_line(unsigned x, char *line, size_t n) {
    if (x < SK_LATE) { /* SKL <bucket> <upper us> <events> <events with a skip> <skips> */
        if (!sk_late[x].ev) return 0;
        return snprintf(line, n, "SKL %u %u %u %u %u\n", x, x < SK_LATE - 1U ? (unsigned)sk_late_us[x] : 0U, (unsigned)sk_late[x].ev, (unsigned)sk_late[x].ev_skip, (unsigned)sk_late[x].skips);
    }
    if (x < SK_LATE + (ISR_N + 1U) * SK_DUR) { /* SKB <blocker: 0 can1 1 can2 2 usb 3 none> <duration bucket> <upper us> <events> <events with a skip> <skips> */
        unsigned y = x - SK_LATE, k = y / SK_DUR, d = y % SK_DUR;
        if (!sk_blk[k][d].ev) return 0;
        return snprintf(line, n, "SKB %u %u %u %u %u %u\n", k, d, d < SK_DUR - 1U ? (unsigned)sk_dur_us[d] : 0U, (unsigned)sk_blk[k][d].ev, (unsigned)sk_blk[k][d].ev_skip, (unsigned)sk_blk[k][d].skips);
    }
    int64_t all = 0; /* SKO <skips counted in a tick event> <the legs' skips in all> */
    for (int i = 0; i < FW_N; i++) all += g_app.core.leg[i].skips;
    return snprintf(line, n, "SKO %u %u\n", (unsigned)sk_in_tick, (unsigned)all);
}
#define SK_LINES (SK_LATE + (ISR_N + 1U) * SK_DUR + 1U)
#else
#define SK_LINES 0U
#endif

static bool prf_on;
static unsigned prf_i;
void prof_dump(void) { prf_on = true; prf_i = 0; }
/* thread level, a few lines a turn (the link's queue drains on interrupts): "R <addr> <count>" / "F <addr> <count>" per non-empty bin, then "PRF <samples> <of them in an interrupt>" and "PRFOUT <samples outside both windows> <_edata> <_etext>" */
#define PRF_NR (sizeof prof_ram / sizeof prof_ram[0])
#define PRF_NF (sizeof prof_fl / sizeof prof_fl[0])
#define PRF_NP (sizeof prof_pair / sizeof prof_pair[0])
#define PRF_END (PRF_NR + PRF_NF + PRF_NP + 2 + SK_LINES)
/* the i-th line of the dump (0 chars: an empty bin, nothing to say) */
static int prf_line(unsigned i, char *line, size_t n) {
    const unsigned nr = PRF_NR, nf = PRF_NF, np = PRF_NP;
    if (i < nr) return prof_ram[i] ? snprintf(line, n, "R %08x %u\n", 0x20000000U + i * 16U, (unsigned)prof_ram[i]) : 0;
    if (i < nr + nf) return prof_fl[i - nr] ? snprintf(line, n, "F %08x %u\n", 0x08000000U + (i - nr) * 32U, (unsigned)prof_fl[i - nr]) : 0;
    if (i < nr + nf + np) {
        unsigned k = i - nr - nf;
        return prof_pair[k].n ? snprintf(line, n, "Q %08x %08x %u\n", (unsigned)prof_addr(prof_pair[k].key >> 16), (unsigned)prof_addr(prof_pair[k].key & 0xFFFFU), (unsigned)prof_pair[k].n) : 0;
    }
    if (i == nr + nf + np) return snprintf(line, n, "PRF %u %u\n", (unsigned)prof_total, (unsigned)prof_irq);
    if (i == nr + nf + np + 1) return snprintf(line, n, "PRFOUT %u %08x %08x\n", (unsigned)prof_out, (unsigned)&_edata, (unsigned)&_etext);
#ifdef HAL_PROF
    return sk_line(i - (nr + nf + np + 2), line, n);
#else
    return 0;
#endif
}
void prof_step(void) {
    if (!prf_on) return;
    for (int budget = 24; budget > 0 && prf_i < PRF_END; budget--) {
        char line[64];
        int m = prf_line(prf_i, line, sizeof line);
        if (m) {
            __disable_irq();
            bool room = hal_usb_space() > 256U;
            if (room) hal_usb_write(NULL, (const uint8_t *)line, (size_t)m, false);
            __enable_irq();
            if (!room) return;
        }
        prf_i++;
    }
    if (prf_i >= PRF_END) prf_on = false;
}
#endif
