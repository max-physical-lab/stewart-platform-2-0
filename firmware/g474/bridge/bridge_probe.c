/* The bridge's bench probes: the pin scan ('g'), the pull-up search ('p') and the fan PWM ('f') on the pins the bridge does not use. */
#include <stdio.h>

#include "bridge.h"
#include "hal_port.h"

/* ---- the pin scan ('g'): every GPIO pin the bridge does not use is an input with a pull-up for 300 ms. A pin whose level
 * changes is reported with its count (a tach line pulsing, a PWM line driven by something); a pin held low is reported too.
 * Pins in use (console, USB, SWD, CAN, LED, IMU) are skipped. Unconnected pins read high and stay silent. */
#define SCAN_MS 300
static GPIO_TypeDef *const SCAN_PORT[6] = {GPIOA, GPIOB, GPIOC, GPIOD, GPIOE, GPIOF};

static bool scan_skip(int p, int n) {
    switch (p) {
    case 0: return n == 2 || n == 3 || n == 11 || n == 12 || n == 13 || n == 14; /* console, USB, SWD */
    case 1: return n >= 3 && n <= 6;                                              /* CAN2, CAN3 */
    case 2: return n == 0 || n == 8 || n == 9;                                    /* LED, IMU */
    case 3: return n == 0 || n == 1;                                              /* CAN1 */
    default: return false;
    }
}

void pin_scan(void) {
    __HAL_RCC_GPIOA_CLK_ENABLE();
    __HAL_RCC_GPIOB_CLK_ENABLE();
    __HAL_RCC_GPIOC_CLK_ENABLE();
    __HAL_RCC_GPIOD_CLK_ENABLE();
    __HAL_RCC_GPIOE_CLK_ENABLE();
    __HAL_RCC_GPIOF_CLK_ENABLE();
    uint32_t mask[6], prev[6], trans[6][16] = {{0}};
    for (int p = 0; p < 6; p++) {
        mask[p] = 0;
        for (int n = 0; n < 16; n++) {
            if (scan_skip(p, n)) continue;
            GPIO_InitTypeDef g = {0};
            g.Pin = 1U << n;
            g.Mode = GPIO_MODE_INPUT;
            g.Pull = GPIO_PULLUP;
            HAL_GPIO_Init(SCAN_PORT[p], &g);
            mask[p] |= 1U << n;
        }
        prev[p] = SCAN_PORT[p]->IDR;
    }
    uint64_t end = now_us() + SCAN_MS * 1000ULL;
    while (now_us() < end) {
        for (int p = 0; p < 6; p++) {
            uint32_t v = SCAN_PORT[p]->IDR;
            uint32_t d = (v ^ prev[p]) & mask[p];
            prev[p] = v;
            for (int n = 0; d; n++, d >>= 1)
                if (d & 1U) trans[p][n]++;
        }
    }
    int active = 0;
    for (int p = 0; p < 6; p++)
        for (int n = 0; n < 16; n++) {
            if (!(mask[p] & (1U << n))) continue;
            int level = !!(prev[p] & (1U << n));
            if (trans[p][n] > 0) {
                out("G %c%d activity trans=%lu level=%d\n", 'A' + p, n, (unsigned long)trans[p][n], level);
                active++;
            } else if (!level) {
                out("G %c%d low\n", 'A' + p, n);
            }
        }
    out("G done active=%d window=%dms\n", active, SCAN_MS);
}

/* ---- fan: PC7 (TIM3_CH2, AF2) is a 25 kHz hardware PWM into the LR7843 gate; the MOSFET switches the fan's 12 V
 * return. Only the fan's power wires are connected (yellow and blue float), so the duty (per-mille) = the share of each period the
 * fan is powered: 0 = off, 100 = fully on. No inversion, no tach, no feedback. */
#define FAN_ARR 6799 /* 170 MHz / 6800 = 25 kHz */

void fan_pwm(int pm) { /* per-mille of the period powered, 0-1000 */
    if (pm < 0) pm = 0;
    if (pm > 1000) pm = 1000;
    __HAL_RCC_GPIOC_CLK_ENABLE();
    __HAL_RCC_TIM3_CLK_ENABLE();
    GPIO_InitTypeDef g = {0};
    g.Pin = GPIO_PIN_7;
    g.Mode = GPIO_MODE_AF_PP;
    g.Pull = GPIO_NOPULL;
    g.Speed = GPIO_SPEED_FREQ_LOW;
    g.Alternate = GPIO_AF2_TIM3;
    HAL_GPIO_Init(GPIOC, &g);
    TIM3->PSC = 0;
    TIM3->ARR = FAN_ARR;
    TIM3->CCMR1 = (TIM3->CCMR1 & ~(TIM_CCMR1_OC2M | TIM_CCMR1_CC2S)) | (6U << 12) | TIM_CCMR1_OC2PE; /* PWM mode 1 */
    TIM3->CCER |= TIM_CCER_CC2E;
    TIM3->CR1 |= TIM_CR1_ARPE | TIM_CR1_CEN;
    TIM3->EGR = TIM_EGR_UG;
    TIM3->CCR2 = (uint32_t)((FAN_ARR + 1) * pm / 1000);
}

/* the 'p' command: every unused pin with OUR pull-down. A pin that reads high has a pull-up on the far side of its wire
 * (a PWM input has one inside the fan). Lines: P <pin> high; P done. */
void pin_pullup_search(void) {
    GPIO_TypeDef *ports[6] = {GPIOA, GPIOB, GPIOC, GPIOD, GPIOE, GPIOF};
    __HAL_RCC_GPIOA_CLK_ENABLE();
    __HAL_RCC_GPIOB_CLK_ENABLE();
    __HAL_RCC_GPIOC_CLK_ENABLE();
    __HAL_RCC_GPIOD_CLK_ENABLE();
    __HAL_RCC_GPIOE_CLK_ENABLE();
    __HAL_RCC_GPIOF_CLK_ENABLE();
    for (int p = 0; p < 6; p++)
        for (int n = 0; n < 16; n++) {
            if (scan_skip(p, n)) continue;
            GPIO_InitTypeDef g = {0};
            g.Pin = 1U << n;
            g.Mode = GPIO_MODE_INPUT;
            g.Pull = GPIO_PULLDOWN;
            HAL_GPIO_Init(ports[p], &g);
        }
    HAL_Delay(2);
    for (int p = 0; p < 6; p++)
        for (int n = 0; n < 16; n++) {
            if (scan_skip(p, n)) continue;
            if (ports[p]->IDR & (1U << n)) out("P %c%d high\n", 'A' + p, n);
        }
    out("P done\n");
}
