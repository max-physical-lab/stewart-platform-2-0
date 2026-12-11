/* The motor supply's switch (firmware/g474/core/fw_mpwr.c owns the rules; the core gives the port the state through fw_app_port.mpwr_set): PE4 -> the MOSFET gate that
 * switches the 24 V to the drives (board.h BOARD_MPWR_*). The board has an external 10 kOhm gate-source pull-down and a series gate resistor (user, 2026-12-11):
 * the gate is held low by that resistor from reset, whatever this code does, so the supply is off from power-up until the core says ON.
 * This file is the MCU's own hold on top of it: the output latch and the pull toward OFF are set before the pin becomes an output.
 *
 * Order (verified in the STM32CubeG4 HAL_GPIO_Init: OSPEEDR, OTYPER, then PUPDR, then MODER last; HAL_GPIO_Init never writes ODR for an
 * output, so the latch must be set before it): the latch is written OFF, then the pin is initialised as a push-pull output with the pull toward OFF, and the
 * level is written OFF again. Nothing else in the firmware names PE4. */
#include <stdbool.h>

#ifdef HAL_MPWR_HOST_TEST
#include "mock_stm32.h"
#else
#include "hal_port.h"
#endif
#include "board.h"

/* the pin's level for the supply's state: ON is BOARD_MPWR_ON_LEVEL (an unverified assumption, board.h) */
static GPIO_PinState level(bool on) { return (on ? BOARD_MPWR_ON_LEVEL : !BOARD_MPWR_ON_LEVEL) ? GPIO_PIN_SET : GPIO_PIN_RESET; }

void hal_mpwr_init(void) {
    BOARD_MPWR_CLK_ENABLE();
    GPIO_InitTypeDef g = {0};
    g.Pin = BOARD_MPWR_PIN;
    g.Mode = GPIO_MODE_OUTPUT_PP;
    g.Pull = BOARD_MPWR_ON_LEVEL ? GPIO_PULLDOWN : GPIO_PULLUP; /* the pull toward OFF: the pin is never a floating output */
    g.Speed = GPIO_SPEED_FREQ_LOW;
    HAL_GPIO_WritePin(BOARD_MPWR_PORT, BOARD_MPWR_PIN, level(false)); /* the latch OFF before the pin is an output: no glitch on */
    HAL_GPIO_Init(BOARD_MPWR_PORT, &g);
    HAL_GPIO_WritePin(BOARD_MPWR_PORT, BOARD_MPWR_PIN, level(false));
}

void hal_mpwr_set(void *ctx, bool on) {
    (void)ctx;
    HAL_GPIO_WritePin(BOARD_MPWR_PORT, BOARD_MPWR_PIN, level(on));
}
