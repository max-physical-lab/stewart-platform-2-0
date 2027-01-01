/* The CANable2 (STM32G431CB, 128 KB flash, 32 KB RAM, one FDCAN) as the gimbal's controller. No schematic is quoted: the pins
 * and clock source are those of github.com/normaldotcom/canable2-fw (b158aa7: src/can.c, src/system.c, inc/led.h). Plain
 * preprocessor text only, as machines/stewart/board.h. */
#ifndef BOARD_H
#define BOARD_H

#define BOARD_NAME "CANable2 STM32G431CB"
#define BOARD_BKP_REGS 16

/* ---- clocks: canable2-fw uses no crystal. HSI16 -> PLL -> 170 MHz, the FDCAN from PCLK1 ----
 * CAN tolerance at 500 kbit/s. HSI16 (DS12589 table "HSI16 oscillator characteristics"): 15.88..16.08 MHz at 30 degC
 * (-0.75/+0.5 %), drift -1/+1 % over 0..85 degC, so -1.75/+1.5 % at worst. With 20 quanta a bit (prescaler 17), sample
 * point 0.70 (seg1 13, seg2 6) and SJW 4 (fw_bittime.c), each node may be off by min(SJW/(20 NBT), seg2/(2 (13 NBT - seg2)))
 * = min(1.00 %, 1.18 %), so two nodes may differ by 2.0 %: the board's 1.75 % fits, beside a drive within 0.25 %. At the
 * Stewart's 0.80 sample point (seg2 4) the limit is 1.56 % and it does not fit. The drives' own clock and bit timing are not
 * measured; the adapter has driven these drives at 500 kbit/s from this clock, at room temperature only */
#define BOARD_HSE 0
#define HSE_VALUE 8000000UL       /* unused (no crystal): the HAL's sources need the name */
#define BOARD_PLL_M 4U            /* HSI16 / 4 = 4 MHz into the PLL */
#define BOARD_PLL_N 85U           /* x85 = 340 MHz VCO */
#define BOARD_PLL_R 2U
#define BOARD_SYSCLK_HZ 170000000UL
#define BOARD_TICK_HZ 10000000UL
#define BOARD_CAN_CLK_HZ BOARD_SYSCLK_HZ /* PCLK1 = SYSCLK */
#define BOARD_CAN_SAMPLE 0.7

/* ---- the one CAN bus: PB8 RX (also BOOT0) / PB9 TX; PA0 low = transceiver out of standby, PC13 high = its IO supply ---- */
#define BOARD_DRIVE_CAN_LIST \
    X(FDCAN1, GPIOB, GPIO_PIN_8, GPIOB, GPIO_PIN_9, GPIO_AF9_FDCAN1, FDCAN1_IT0_IRQn)
#define BOARD_BUS_FDCAN1 0
#define BOARD_CAN_ON_PINS X(GPIOA, GPIO_PIN_0, GPIO_PIN_RESET) X(GPIOC, GPIO_PIN_13, GPIO_PIN_SET)

/* ---- USB full-speed device (PA11/PA12) ---- */
#define BOARD_USB_VID 0x0483U
#define BOARD_USB_PID 0x5740U
#define BOARD_USB_MANUFACTURER "max-physical-lab"
#define BOARD_USB_PRODUCT "Gimbal controller"
#define BOARD_USB_RING 1024 /* two drives' frames */

/* ---- the debug console: USART2 (PA2/PA3) is not brought out on the board; LOG! over USB reads the same lines ---- */
#define BOARD_CONSOLE_UART USART2
#define BOARD_CONSOLE_BAUD 115200U
#define BOARD_CONSOLE_RING 256

/* ---- the LED: blue, PA15 (high = lit): heartbeat; steady in fault ---- */
#define BOARD_LED_PORT GPIOA
#define BOARD_LED_PIN GPIO_PIN_15
#define BOARD_LED_CLK_ENABLE() __HAL_RCC_GPIOA_CLK_ENABLE()

#define BOARD_DRIVES_SWITCHED 0 /* the drives' supply is the host computer's to switch */

/* ---- supervision (the DRG ST-10's values; not measured with the code in flash) ---- */
#define BOARD_IWDG_MS 50U
#define BOARD_STARVE_MS 400U
#define BOARD_TX_STUCK_S 0.020
#endif
