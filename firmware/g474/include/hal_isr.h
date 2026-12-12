/* What each interrupt costs the CPU, for the sources that are not the core's own timer event (hal_core.c `prof` has that one): count, worst, and the sum of the
 * cycles one handler took from entry to return (DWT->CYCCNT, 170 MHz), nested SysTick included. A CAN count is the vector's runs and the tick event's poll of both
 * buses (hal_can_poll, #755), which runs before the tick event's own bracket (hal_core.c t0), so its cycles are in no other count. #796/#632: the G474 spends 92 % of its ON time in interrupt
 * handlers and nothing said which. LOG! prints them (firmware/g474/core/fw_diag.c "I" line); the stall note keeps the sums and the worst in the backup registers. No HAL
 * here, so the host's unit tests (firmware/g474/test/ut_isr.c) run the same arithmetic. */
#ifndef HAL_ISR_H
#define HAL_ISR_H
#include <stdint.h>

enum { ISR_CAN1, ISR_CAN2, ISR_USB, ISR_N };

typedef struct {
    uint32_t n, max;
    uint64_t sum; /* 64-bit: 2^32 cycles is 25 s of handler time */
} isr_stat;

static inline void isr_add(isr_stat *s, uint32_t cycles) {
    s->n++;
    s->sum += cycles;
    if (cycles > s->max) s->max = cycles;
}

/* the sum in 256-cycle units, as the stall note keeps it (32 bits wrap after about 1.8 h of handler time) */
static inline uint32_t isr_sum256(const isr_stat *s) { return (uint32_t)(s->sum >> 8); }

/* the three worst cases in one register: 10 bits each, 256-cycle units (1.5 us; a worst past 1023 units, 1.5 ms, reads 1023) */
static inline uint32_t isr_pack_max(const isr_stat st[ISR_N]) {
    uint32_t r = 0;
    for (int k = 0; k < ISR_N; k++) {
        uint32_t m = st[k].max >> 8;
        r |= (m > 1023U ? 1023U : m) << (10 * k);
    }
    return r;
}

#endif
