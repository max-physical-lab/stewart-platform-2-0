/* The G474's clock: TIM2, 32 bits at BOARD_TICK_HZ (10 MHz), extended to 64 bits in software, is every time the core
 * sees (seconds since reset). TIM3 counts the same ticks, 16 bits: it is the FDCAN's external timestamp source, and a
 * CAN frame's SOF/TX time comes back as TIM3's value, which hal_ts_to_s() lifts into TIM2's timeline. TIM2's
 * compare is the one wake the core asks for (fw_next_wake). All of it runs at the core's interrupt priority. */
#include "hal_port.h"

static uint32_t last_lo, hi;
static double hi_d; /* hi * 2^32 as a double, updated when hi is: a tick count as a double is then one small conversion and one add, not a 64-bit one */
static uint16_t ts_off; /* TIM2's low 16 bits minus TIM3, read back to back at start: 0-1 tick */

void hal_time_init(void) {
    __HAL_RCC_TIM2_CLK_ENABLE();
    __HAL_RCC_TIM3_CLK_ENABLE();
    uint32_t psc = BOARD_SYSCLK_HZ / BOARD_TICK_HZ - 1U;
    TIM2->PSC = psc;
    TIM2->ARR = 0xFFFFFFFFU;
    TIM3->PSC = psc;
    TIM3->ARR = 0xFFFFU;
    TIM2->EGR = TIM_EGR_UG;
    TIM3->EGR = TIM_EGR_UG;
    TIM2->SR = 0;
    __disable_irq();
    TIM2->CR1 |= TIM_CR1_CEN;
    TIM3->CR1 |= TIM_CR1_CEN;
    uint32_t a = TIM2->CNT, b = TIM3->CNT;
    __enable_irq();
    ts_off = (uint16_t)(a - b);
    HAL_NVIC_SetPriority(TIM2_IRQn, HAL_PRIO_CORE, 0);
    HAL_NVIC_EnableIRQ(TIM2_IRQn);
}

static uint32_t read_lo(void) {
    uint32_t lo = TIM2->CNT;
    if (lo < last_lo) { /* (read at least every 214 s: the 800 Hz wake does) */
        hi++;
        hi_d = (double)hi * 4294967296.0;
    }
    last_lo = lo;
    return lo;
}

uint64_t hal_ticks(void) {
    uint32_t lo = read_lo();
    return ((uint64_t)hi << 32) | lo;
}

double hal_ticks_d(uint32_t *lo_out) {
    uint32_t lo = read_lo();
    if (lo_out) *lo_out = lo;
    return hi_d + (double)lo;
}

uint64_t hal_ticks_both(double *d) {
    uint32_t lo = read_lo();
    *d = hi_d + (double)lo;
    return ((uint64_t)hi << 32) | lo;
}

double hal_now(void) { return hal_ticks_d(NULL) * (1.0 / (double)BOARD_TICK_HZ); }

uint64_t hal_ts_to_ticks(uint16_t ts16, uint64_t ref_ticks) {
    uint16_t in_tim2 = (uint16_t)(ts16 + ts_off);
    uint16_t ago = (uint16_t)((uint16_t)ref_ticks - in_tim2);
    return ref_ticks - ago;
}

double hal_ts_to_s(uint16_t ts16, uint64_t ref_ticks) { return (double)hal_ts_to_ticks(ts16, ref_ticks) * (1.0 / (double)BOARD_TICK_HZ); }

#ifdef HAL_PROF
volatile uint32_t wake_tick; /* TIM2 count the armed wake is due at */
volatile uint32_t wake_arm_at; /* TIM2 count when it was armed (#939: hal_prof.c prof_wake) */
volatile uint8_t wake_arm_due;  /* 1: by the due-now path */
volatile uint8_t wake_arm_ipsr; /* the IPSR the arming ran at */
#endif
void hal_wake_arm(double t) {
    uint32_t now;
    double dd = t * (double)BOARD_TICK_HZ - hal_ticks_d(&now); /* ticks from now to the wake: a multiply, a subtract, and a 32-bit conversion once it is in range (this runs at every event) */
    int32_t dt;
    if (dd != dd) dt = 0; /* NaN: due now */
    else if (!(dd < 1000000.0)) dt = 1000000; /* never further than 100 ms (and +inf): the compare is 32-bit */
    else if (dd <= 4.0) dt = 0;
    else dt = (int32_t)dd;
    if (dt <= 4) { /* due: now, in the interrupt */
#ifdef HAL_PROF
        wake_tick = now; /* (the profile image: the tick the event was due at, hal_prof.c prof_event) */
        wake_arm_at = now;
        wake_arm_due = 1;
        wake_arm_ipsr = (uint8_t)__get_IPSR();
#endif
        TIM2->DIER &= ~TIM_DIER_CC1IE;
        HAL_NVIC_SetPendingIRQ(TIM2_IRQn);
        return;
    }
    uint32_t target = now + (uint32_t)dt;
#ifdef HAL_PROF
    wake_tick = target;
    wake_arm_at = now;
    wake_arm_due = 0;
    wake_arm_ipsr = (uint8_t)__get_IPSR();
#endif
    TIM2->CCR1 = target;
    TIM2->SR = ~TIM_SR_CC1IF;
    TIM2->DIER |= TIM_DIER_CC1IE;
    if ((int32_t)(target - TIM2->CNT) <= 1) HAL_NVIC_SetPendingIRQ(TIM2_IRQn); /* the counter got past it meanwhile: it would not match again for 7 minutes */
}

void TIM2_IRQHandler(void) {
    TIM2->DIER &= ~TIM_DIER_CC1IE;
    TIM2->SR = ~TIM_SR_CC1IF;
    hal_tick_event(); /* re-arms */
}
