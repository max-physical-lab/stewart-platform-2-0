/* The one place the board is assumed. NUCLEO-G474RE placeholders until the real controller board exists
 * (controller-g474.md §0); every pin, crystal and name below is a thing to check against it (§8 bench list).
 * Plain preprocessor text only (no includes): hal_conf.h and the port files read it. */
#ifndef BOARD_H
#define BOARD_H

#define BOARD_NAME "NUCLEO-G474RE (placeholder)"

/* ---- clocks ---- */
#define HSE_VALUE 24000000UL      /* the crystal (the Nucleo's X3 is 24 MHz); FDCAN runs straight from it (§4) */
#define BOARD_PLL_M 6U            /* HSE / M = 4 MHz into the PLL */
#define BOARD_PLL_N 85U           /* x85 = 340 MHz VCO */
#define BOARD_PLL_R 2U            /* / 2 = 170 MHz system clock (range 1 boost) */
#define BOARD_SYSCLK_HZ 170000000UL
#define BOARD_TICK_HZ 10000000UL  /* the time base TIM2 counts at (a divisor of SYSCLK) */

/* ---- the three CAN buses (one VP230 each, two SERVO42D each): X(instance, rx port, rx pin, tx port, tx pin, AF) ---- */
#define BOARD_CAN_LIST \
    X(FDCAN1, GPIOB, GPIO_PIN_8, GPIOB, GPIO_PIN_9, GPIO_AF9_FDCAN1) \
    X(FDCAN2, GPIOB, GPIO_PIN_5, GPIOB, GPIO_PIN_6, GPIO_AF9_FDCAN2) \
    X(FDCAN3, GPIOB, GPIO_PIN_3, GPIOB, GPIO_PIN_4, GPIO_AF11_FDCAN3)

/* ---- USB full-speed device (PA11 DM / PA12 DP; the Nucleo has no connector for it: wire one) ---- */
#define BOARD_USB_VID 0x0483U     /* ST's, with its virtual-COM PID: a placeholder until the project has its own */
#define BOARD_USB_PID 0x5740U
#define BOARD_USB_MANUFACTURER "Stewart Platform 2.0"
#define BOARD_USB_PRODUCT "G474 controller"

/* ---- the debug console (text lines, fw_log.h): the ST-LINK's virtual COM port ---- */
#define BOARD_CONSOLE_UART USART2 /* PA2 TX, PA3 RX, AF7, 115200 8N1 */
#define BOARD_CONSOLE_BAUD 115200U

/* ---- the user LED (LD2, PA5): heartbeat; steady when the machine is in fault ---- */
#define BOARD_LED_PORT GPIOA
#define BOARD_LED_PIN GPIO_PIN_5

/* ---- supervision ---- */
#define BOARD_IWDG_MS 50U         /* a reset if the timer ISR and the main loop do not both run for this long (drives stop on their own 0x98) */
#define BOARD_TX_STUCK_S 0.020    /* a CAN frame still in the TX FIFO after this long is cancelled (controller-g474 §4) */
#endif
