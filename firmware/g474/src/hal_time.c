/* The G474's clock: TIM2, 32 bits at BOARD_TICK_HZ (10 MHz), extended to 64 bits in software, is every time the core
 * sees (seconds since reset). TIM3 counts the same ticks, 16 bits: it is the FDCAN's external timestamp source, and a
 * CAN frame's SOF/TX time comes back as TIM3's value, which hal_ts_to_s() lifts into TIM2's timeline. TIM2's
 * compare is the one wake the core asks for (fw_next_wake). All of it runs at the core's interrupt priority. */
#include "hal_port.h"

static uint32_t last_lo, hi;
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

uint64_t hal_ticks(void) {
    uint32_t lo = TIM2->CNT;
    if (lo < last_lo) hi++; /* (read at least every 214 s: the 800 Hz wake does) */
    last_lo = lo;
    return ((uint64_t)hi << 32) | lo;
}

double hal_now(void) { return (double)hal_ticks() * (1.0 / (double)BOARD_TICK_HZ); }

double hal_ts_to_s(uint16_t ts16, uint64_t ref_ticks) {
    uint16_t in_tim2 = (uint16_t)(ts16 + ts_off);
    uint16_t ago = (uint16_t)((uint16_t)ref_ticks - in_tim2);
    return (double)(ref_ticks - ago) * (1.0 / (double)BOARD_TICK_HZ);
}

void hal_wake_arm(double t) {
    uint64_t now = hal_ticks();
    double dt = (t - (double)now * (1.0 / (double)BOARD_TICK_HZ)) * (double)BOARD_TICK_HZ;
    if (!(dt > 4.0)) { /* due (or NaN): now, in the interrupt */
        TIM2->DIER &= ~TIM_DIER_CC1IE;
        HAL_NVIC_SetPendingIRQ(TIM2_IRQn);
        return;
    }
    if (dt > 1e6) dt = 1e6; /* never further than 100 ms: the compare is 32-bit */
    uint32_t target = (uint32_t)now + (uint32_t)dt;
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
