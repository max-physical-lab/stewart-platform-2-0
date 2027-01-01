/* firmware/g474/src/hal_pwm.c, the fan's and the lamp's PWM, run on the host against mock register blocks (firmware/g474/test/mock_stm32.h): PC7 is driven low before the timer owns it, TIM8 CH2 makes 25 kHz with
 * the main output enabled, the duty is the core's per mille of the period, and TIM2 and TIM3 (the clock and the FDCAN timestamp counter, hal_time.c) are not touched by a
 * single write: their register blocks are byte-identical before and after. */
#include "fw_cfg.h"
#include "ut.h"
#if FW_FAN
#include <stdio.h>
#include <string.h>

#include "ut.h"

#define HAL_PWM_HOST_TEST
#include "../src/hal_pwm.c"

TIM_TypeDef mock_tim[9], mock_tim20;
GPIO_TypeDef mock_gpioc;
static int light_pin; /* the pin under test is the lamp's (PE3), not the fan's (PC7) */

typedef struct {
    char what[8];
    uint32_t mode, odr, tim8_ccr2, tim8_bdtr, tim8_cr1;
} ev;
static ev log_[16];
static int nlog;

static void note(const char *what, uint32_t mode) {
    if (nlog >= 16) return;
    snprintf(log_[nlog].what, sizeof log_[nlog].what, "%s", what);
    log_[nlog].mode = mode;
    log_[nlog].odr = mock_gpioc.ODR;
    log_[nlog].tim8_ccr2 = TIM8->CCR2;
    log_[nlog].tim8_bdtr = TIM8->BDTR;
    log_[nlog].tim8_cr1 = TIM8->CR1;
    nlog++;
}
void HAL_GPIO_Init(GPIO_TypeDef *port, GPIO_InitTypeDef *init) {
    CHECK(light_pin ? port == GPIOE && init->Pin == GPIO_PIN_3 : port == GPIOC && init->Pin == GPIO_PIN_7);
    if (init->Mode == GPIO_MODE_AF_PP) CHECK(init->Alternate == (light_pin ? 6U : 4U)); /* AF6 = TIM20_CH2 on PE3; AF4 = TIM8_CH2 on PC7 */
    note("init", init->Mode);
}
void HAL_GPIO_WritePin(GPIO_TypeDef *port, uint16_t pin, GPIO_PinState s) {
    CHECK(light_pin ? port == GPIOE && pin == GPIO_PIN_3 : port == GPIOC && pin == GPIO_PIN_7);
    if (s) port->ODR |= pin;
    else port->ODR &= ~(uint32_t)pin;
    note("write", (uint32_t)s);
}
void mock_clock_gpioc(void) { note("clk_c", 0); }
void mock_clock_tim8(void) { note("clk_t8", 0); }
void mock_clock_tim20(void) { note("clk_t20", 0); }

/* TIM2 and TIM3 as hal_time_init leaves them (PSC for 10 MHz, TIM2 32-bit, TIM3 16-bit, both counting), every other register a recognisable pattern; TIM8 never used */
static void seed_timers(void) {
    for (int i = 0; i < 9; i++)
        for (unsigned k = 0; k < sizeof(TIM_TypeDef) / 4; k++) ((uint32_t *)&mock_tim[i])[k] = 0xA5A50000U | (uint32_t)(i << 8) | k;
    for (int i = 2; i <= 3; i++) {
        mock_tim[i].PSC = BOARD_SYSCLK_HZ / 10000000UL - 1U;
        mock_tim[i].CR1 = TIM_CR1_CEN;
    }
    mock_tim[2].ARR = 0xFFFFFFFFU;
    mock_tim[3].ARR = 0xFFFFU;
    memset(&mock_tim[8], 0, sizeof mock_tim[8]);
}

static void the_pin_is_low_before_the_timer_owns_it_and_the_timer_is_set_up_as_25_khz(void) {
    seed_timers();
    nlog = 0;
    mock_gpioc.ODR = GPIO_PIN_7; /* (worst case: the output latch was high) */
    hal_fan_init();
    int w = -1, out = -1, af = -1, n_af = 0;
    for (int i = 0; i < nlog; i++) {
        if (!strcmp(log_[i].what, "write") && w < 0) w = i;
        if (!strcmp(log_[i].what, "init") && log_[i].mode == GPIO_MODE_OUTPUT_PP && out < 0) out = i;
        if (!strcmp(log_[i].what, "init") && log_[i].mode == GPIO_MODE_AF_PP) af = i, n_af++;
    }
    CHECK(w >= 0 && out > w && af > out && n_af == 1 && af == nlog - 1); /* the latch low, then the output, ..., the alternate function last */
    CHECK(log_[w].mode == GPIO_PIN_RESET);
    for (int i = w; i < nlog; i++) CHECK(!(log_[i].odr & GPIO_PIN_7)); /* from the first write on, PC7 is never high */
    CHECK(log_[af].tim8_ccr2 == 0 && (log_[af].tim8_bdtr & TIM_BDTR_MOE) && (log_[af].tim8_cr1 & TIM_CR1_CEN)); /* when the timer takes the pin it runs, enabled, at duty 0 */
    CHECK(TIM8->PSC == 0 && TIM8->ARR == 6799U && BOARD_SYSCLK_HZ / (TIM8->ARR + 1U) == 25000UL && BOARD_FAN_PWM_HZ == 25000UL); /* 25 kHz exactly */
    CHECK(TIM8->CCMR1 == (TIM_CCMR1_OC2M_1 | TIM_CCMR1_OC2M_2 | TIM_CCMR1_OC2PE)); /* CH2 PWM mode 1, preloaded */
    CHECK(TIM8->CCER == TIM_CCER_CC2E && (TIM8->CR1 & TIM_CR1_ARPE) && (TIM8->BDTR & TIM_BDTR_MOE) && TIM8->CCR2 == 0);
}

static void the_duty_is_a_per_mille_of_the_period_and_tim2_tim3_stay_as_they_were(void) {
    seed_timers();
    TIM_TypeDef t2 = mock_tim[2], t3 = mock_tim[3];
    hal_fan_init();
    static const struct { int pm; uint32_t ccr; } c[] = {{0, 0}, {110, 748}, {145, 986}, {160, 1088}, {180, 1224}, {1000, 6800}, {-5, 0}, {2000, 6800}};
    for (unsigned i = 0; i < sizeof c / sizeof c[0]; i++) {
        hal_fan_pwm(NULL, c[i].pm);
        CHECK(TIM8->CCR2 == c[i].ccr);
    }
    CHECK(TIM8->CCR2 > TIM8->ARR); /* (1000 per mille: the compare is past the period, the output stays high) */
    CHECK(!memcmp(&mock_tim[2], &t2, sizeof t2)); /* the clock and the FDCAN timestamp counter: not one register written, by the init or by any duty */
    CHECK(!memcmp(&mock_tim[3], &t3, sizeof t3));
    CHECK(mock_tim[3].PSC == BOARD_SYSCLK_HZ / 10000000UL - 1U && mock_tim[3].ARR == 0xFFFFU && mock_tim[3].CR1 == TIM_CR1_CEN); /* TIM3: 16-bit, the tick rate, counting */
}

static void the_lamp_is_low_first_runs_2_khz_on_tim20_and_takes_a_per_mille(void) {
    seed_timers();
    TIM_TypeDef t2 = mock_tim[2], t3 = mock_tim[3];
    memset(&mock_tim20, 0, sizeof mock_tim20);
    light_pin = 1;
    mock_gpioe.ODR = GPIO_PIN_3;
    hal_light_init();
    CHECK(!(mock_gpioe.ODR & GPIO_PIN_3));
    CHECK(TIM20->PSC == 9U && TIM20->ARR == 8499U && BOARD_SYSCLK_HZ / (TIM20->PSC + 1U) / (TIM20->ARR + 1U) == 2000UL && BOARD_LIGHT_PWM_HZ == 2000UL);
    CHECK(TIM20->CCER == TIM_CCER_CC2E && (TIM20->BDTR & TIM_BDTR_MOE) && (TIM20->CR1 & TIM_CR1_CEN) && TIM20->CCR2 == 0);
    static const struct { int pm; uint32_t ccr; } c[] = {{0, 0}, {10, 85}, {500, 4250}, {1000, 8500}, {-5, 0}, {2000, 8500}};
    for (unsigned i = 0; i < sizeof c / sizeof c[0]; i++) {
        hal_light_pwm(NULL, c[i].pm);
        CHECK(TIM20->CCR2 == c[i].ccr);
    }
    CHECK(!memcmp(&mock_tim[2], &t2, sizeof t2) && !memcmp(&mock_tim[3], &t3, sizeof t3));
    light_pin = 0;
}

void ut_pwm_hal(void) {
    the_lamp_is_low_first_runs_2_khz_on_tim20_and_takes_a_per_mille();
    the_pin_is_low_before_the_timer_owns_it_and_the_timer_is_set_up_as_25_khz();
    the_duty_is_a_per_mille_of_the_period_and_tim2_tim3_stay_as_they_were();
}
#else
UT_NOT_RUN(ut_pwm_hal, "a fan")
#endif
