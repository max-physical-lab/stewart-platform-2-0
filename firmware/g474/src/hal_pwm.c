/* The two PWM outputs (the core gives each a duty per mille through fw_app_port): the cooling fan (firmware/g474/core/fw_fan.c owns its window and kick; .fan_pwm) on PC7, TIM8 CH2, and
 * the lamp (.light_pwm) on PE3, TIM20 CH2. Each pin drives a low-side MOSFET gate, high = on (board.h BOARD_FAN_*, BOARD_LIGHT_*: the pins' alternate functions and why these timers).
 * Neither is TIM3, the FDCAN's external timestamp source, or TIM2, the clock (hal_time.c): this file never names them (firmware/g474/test/ut_pwm_hal.c runs it against mock register
 * blocks and checks they are untouched).
 *
 * Start-up order, so a reset or a boot never leaves a gate high: the pin is an output driven LOW first; the timer is then set up with a duty of 0 and started, its main output enabled
 * (TIM8 and TIM20 are advanced timers: BDTR.MOE gates every output); only then does the pin go to the alternate function, where the timer drives it low until the first duty. */
#ifdef HAL_PWM_HOST_TEST
#include "mock_stm32.h"
#else
#include "hal_port.h"
#endif
#include "board.h"

#define PWM_PM_MAX 1000
#define FAN_STEPS (BOARD_SYSCLK_HZ / BOARD_FAN_PWM_HZ) /* the timer's counts a period: TIM8 and TIM20 sit on APB2, undivided (hal_clock.c), counting SYSCLK */
#define LIGHT_PSC 9U                                   /* 17 MHz into TIM20: its 16-bit ARR holds the lamp's slower period */
#define LIGHT_STEPS (BOARD_SYSCLK_HZ / (LIGHT_PSC + 1U) / BOARD_LIGHT_PWM_HZ)

/* channel 2 of an advanced timer (its clock already on) on `pin` (its port's clock already on), low from the first write */
static void pwm2_init(GPIO_TypeDef *port, uint16_t pin, uint8_t af, TIM_TypeDef *tim, uint32_t psc, uint32_t steps) {
    GPIO_InitTypeDef g = {0};
    g.Pin = pin;
    g.Mode = GPIO_MODE_OUTPUT_PP;
    g.Pull = GPIO_NOPULL;
    g.Speed = GPIO_SPEED_FREQ_LOW;
    HAL_GPIO_WritePin(port, pin, GPIO_PIN_RESET); /* (the output latch low before the pin is an output: no glitch) */
    HAL_GPIO_Init(port, &g);
    HAL_GPIO_WritePin(port, pin, GPIO_PIN_RESET);
    tim->PSC = psc;
    tim->ARR = steps - 1U;
    tim->CCR2 = 0;
    tim->CCMR1 = TIM_CCMR1_OC2M_1 | TIM_CCMR1_OC2M_2 | TIM_CCMR1_OC2PE; /* CH2: PWM mode 1 (high while the count is under CCR2), CCR2 preloaded */
    tim->CCER = TIM_CCER_CC2E;                                          /* active high, enabled */
    tim->CR1 = TIM_CR1_ARPE;
    tim->EGR = TIM_EGR_UG;
    tim->BDTR = TIM_BDTR_MOE;
    tim->CR1 |= TIM_CR1_CEN;
    g.Mode = GPIO_MODE_AF_PP;
    g.Alternate = af;
    HAL_GPIO_Init(port, &g); /* the timer owns the pin from here, low (CCR2 = 0) */
}

static void pwm2_set(TIM_TypeDef *tim, uint32_t steps, int pm) {
    if (pm < 0) pm = 0;
    if (pm > PWM_PM_MAX) pm = PWM_PM_MAX;
    tim->CCR2 = (uint32_t)pm * steps / PWM_PM_MAX; /* (at the next update: within one period) */
}

void hal_fan_init(void) {
    BOARD_FAN_CLK_ENABLE();
    __HAL_RCC_TIM8_CLK_ENABLE();
    pwm2_init(BOARD_FAN_PORT, BOARD_FAN_PIN, BOARD_FAN_AF, BOARD_FAN_TIM, 0, FAN_STEPS);
}

void hal_fan_pwm(void *ctx, int pm) {
    (void)ctx;
    pwm2_set(BOARD_FAN_TIM, FAN_STEPS, pm);
}

void hal_light_init(void) {
    BOARD_LIGHT_CLK_ENABLE();
    __HAL_RCC_TIM20_CLK_ENABLE();
    pwm2_init(BOARD_LIGHT_PORT, BOARD_LIGHT_PIN, BOARD_LIGHT_AF, BOARD_LIGHT_TIM, LIGHT_PSC, LIGHT_STEPS);
}

void hal_light_pwm(void *ctx, int pm) {
    (void)ctx;
    pwm2_set(BOARD_LIGHT_TIM, LIGHT_STEPS, pm);
}
