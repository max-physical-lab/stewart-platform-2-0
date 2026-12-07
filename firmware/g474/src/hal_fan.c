/* The cooling fan's PWM (firmware/g474/core/fw_fan.c owns the window and the kick; the core gives this the duty per mille through fw_app_port.fan_pwm): PC7 -> the LR7843
 * low-side MOSFET gate (gate high = fan on) driven by TIM8 CH2 at BOARD_FAN_PWM_HZ.
 *
 * The pin: PC7 is TIM8_CH2 on AF4 (DS12288 Rev 6, Table 13 "Alternate function", port C, row PC7: AF2 TIM3_CH2, AF3 HRTIM1_FLT5, AF4 TIM8_CH2). It is TIM8 and not TIM3's AF2 because
 * TIM3 is the FDCAN's external timestamp source (hal_time.c: a free-running 16-bit counter at the tick rate, which hal_ts_to_s() reads; a 25 kHz period would wrap it
 * every 40 us): this file never names TIM2 or TIM3 (firmware/g474/test/ut_fan_hal.c runs it against mock register blocks and checks they are untouched).
 *
 * Start-up order, so a reset or a boot never leaves the gate high: the pin is an output driven LOW first; the timer is then set up with a duty of 0 and started, its main
 * output enabled (TIM8 is an advanced timer: BDTR.MOE gates every output); only then does the pin go to AF4, where the timer drives it low until the first duty. */
#ifdef HAL_FAN_HOST_TEST
#include "mock_stm32.h"
#else
#include "hal_port.h"
#endif
#include "board.h"

#define FAN_STEPS (BOARD_SYSCLK_HZ / BOARD_FAN_PWM_HZ) /* the timer's counts a period: TIM8 sits on APB2, undivided (hal_clock.c), counting SYSCLK */
#define FAN_PM_MAX 1000

void hal_fan_init(void) {
    BOARD_FAN_CLK_ENABLE();
    GPIO_InitTypeDef g = {0};
    g.Pin = BOARD_FAN_PIN;
    g.Mode = GPIO_MODE_OUTPUT_PP;
    g.Pull = GPIO_NOPULL;
    g.Speed = GPIO_SPEED_FREQ_LOW;
    HAL_GPIO_WritePin(BOARD_FAN_PORT, BOARD_FAN_PIN, GPIO_PIN_RESET); /* (the output latch low before the pin is an output: no glitch) */
    HAL_GPIO_Init(BOARD_FAN_PORT, &g);
    HAL_GPIO_WritePin(BOARD_FAN_PORT, BOARD_FAN_PIN, GPIO_PIN_RESET);
    __HAL_RCC_TIM8_CLK_ENABLE();
    BOARD_FAN_TIM->PSC = 0;
    BOARD_FAN_TIM->ARR = FAN_STEPS - 1U;
    BOARD_FAN_TIM->CCR2 = 0;
    BOARD_FAN_TIM->CCMR1 = TIM_CCMR1_OC2M_1 | TIM_CCMR1_OC2M_2 | TIM_CCMR1_OC2PE; /* CH2: PWM mode 1 (high while the count is under CCR2), CCR2 preloaded */
    BOARD_FAN_TIM->CCER = TIM_CCER_CC2E;                                          /* active high, enabled */
    BOARD_FAN_TIM->CR1 = TIM_CR1_ARPE;
    BOARD_FAN_TIM->EGR = TIM_EGR_UG;
    BOARD_FAN_TIM->BDTR = TIM_BDTR_MOE;
    BOARD_FAN_TIM->CR1 |= TIM_CR1_CEN;
    g.Mode = GPIO_MODE_AF_PP;
    g.Alternate = BOARD_FAN_AF;
    HAL_GPIO_Init(BOARD_FAN_PORT, &g); /* the timer owns the pin from here, low (CCR2 = 0) */
}

void hal_fan_pwm(void *ctx, int pm) {
    (void)ctx;
    if (pm < 0) pm = 0;
    if (pm > FAN_PM_MAX) pm = FAN_PM_MAX;
    BOARD_FAN_TIM->CCR2 = (uint32_t)pm * FAN_STEPS / FAN_PM_MAX; /* (at the next update: within one period, 40 us) */
}
