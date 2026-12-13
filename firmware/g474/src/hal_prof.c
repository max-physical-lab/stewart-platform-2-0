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

static bool prf_on;
static unsigned prf_i;
void prof_dump(void) { prf_on = true; prf_i = 0; }
/* thread level, a few lines a turn (the link's queue drains on interrupts): "R <addr> <count>" / "F <addr> <count>" per non-empty bin, then "PRF <samples> <of them in an interrupt>" and "PRFOUT <samples outside both windows> <_edata> <_etext>" */
void prof_step(void) {
    if (!prf_on) return;
    const unsigned nr = sizeof prof_ram / sizeof prof_ram[0], nf = sizeof prof_fl / sizeof prof_fl[0];
    const unsigned np = sizeof prof_pair / sizeof prof_pair[0];
    for (int budget = 24; budget > 0 && prf_i < nr + nf + np + 2; budget--) {
        char line[40];
        int m = 0;
        if (prf_i < nr) {
            if (prof_ram[prf_i]) m = snprintf(line, sizeof line, "R %08x %u\n", 0x20000000U + prf_i * 16U, (unsigned)prof_ram[prf_i]);
        } else if (prf_i < nr + nf) {
            unsigned k = prf_i - nr;
            if (prof_fl[k]) m = snprintf(line, sizeof line, "F %08x %u\n", 0x08000000U + k * 32U, (unsigned)prof_fl[k]);
        } else if (prf_i < nr + nf + np) {
            unsigned k = prf_i - nr - nf;
            if (prof_pair[k].n) m = snprintf(line, sizeof line, "Q %08x %08x %u\n", (unsigned)prof_addr(prof_pair[k].key >> 16), (unsigned)prof_addr(prof_pair[k].key & 0xFFFFU), (unsigned)prof_pair[k].n);
        } else if (prf_i == nr + nf + np) {
            m = snprintf(line, sizeof line, "PRF %u %u\n", (unsigned)prof_total, (unsigned)prof_irq);
        } else {
            m = snprintf(line, sizeof line, "PRFOUT %u %08x %08x\n", (unsigned)prof_out, (unsigned)&_edata, (unsigned)&_etext);
        }
        if (m) {
            __disable_irq();
            bool room = hal_usb_space() > 256U;
            if (room) hal_usb_write(NULL, (const uint8_t *)line, (size_t)m, false);
            __enable_irq();
            if (!room) return;
        }
        prf_i++;
    }
    if (prf_i >= nr + nf + np + 2) prf_on = false;
}
#endif
