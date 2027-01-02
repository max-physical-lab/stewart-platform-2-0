/* The one place the board is assumed: Makerbase / GenBotter DRG ST-10 STM32G474VET6 V1.1 (LQFP100; the vendor's page
 * and the board's silkscreen: no published schematic). Where a value is not printed on the board, its source is noted.
 * Plain preprocessor text only (no includes): the HAL config header and the port files read it. */
#ifndef BOARD_H
#define BOARD_H

#define BOARD_NAME "DRG ST-10 STM32G474VET6 V1.1"
#define BOARD_BKP_REGS 32 /* TAMP backup registers of the chip */

/* ---- clocks ---- */
#define BOARD_HSE 1               /* the PLL and the FDCANs run from the crystal */
#define HSE_VALUE 8000000UL       /* the crystal (X2, 8 MHz: the vendor's page); FDCAN runs straight from it (controller-g474 §4) */
#define BOARD_PLL_M 2U            /* HSE / M = 4 MHz into the PLL */
#define BOARD_PLL_N 85U           /* x85 = 340 MHz VCO */
#define BOARD_PLL_R 2U            /* / 2 = 170 MHz system clock (range 1 boost) */
#define BOARD_SYSCLK_HZ 170000000UL
#define BOARD_TICK_HZ 10000000UL  /* the time base TIM2 counts at (a divisor of SYSCLK) */
#define BOARD_CAN_CLK_HZ HSE_VALUE /* the FDCAN kernel clock */
#define BOARD_CAN_SAMPLE 0.8       /* as the bench's TWAI_TIMING_CONFIG_500KBITS */
#define BOARD_CAN_SJW_MAX 4
#define BOARD_FLASH_LATENCY FLASH_LATENCY_8
#define BOARD_FLASH_PREFETCH 0
#define BOARD_USB_DEADMAN_S 0      /* (PB8 is BOOT0 and no drive CAN pin: the jumper is the way back) */
#define BOARD_CAN_ON_PINS          /* output pins that switch the transceivers on, X(port, pin, level): none */

/* ---- the three FDCANs (one VP230 each): X(instance, rx port, rx pin, tx port, tx pin, AF) ----
 * (the bridge firmware's list: its bus number is the position here) FDCAN1 is on PD0/PD1 (header D0/D1): PB8 is BOOT0 on this package (jumper J3)
 * and PA11/PA12 are the USB-C port */
#define BOARD_CAN_LIST \
    X(FDCAN1, GPIOD, GPIO_PIN_0, GPIOD, GPIO_PIN_1, GPIO_AF9_FDCAN1) \
    X(FDCAN2, GPIOB, GPIO_PIN_5, GPIOB, GPIO_PIN_6, GPIO_AF9_FDCAN2) \
    X(FDCAN3, GPIOB, GPIO_PIN_3, GPIOB, GPIO_PIN_4, GPIO_AF11_FDCAN3)

/* ---- the production firmware's two CAN buses (three SERVO42D each; the bench wiring, 2026-11-24): X(..., AF, IRQ) ----
 * The core's bus index is the position in this list: bus 0 carries drive ids 1-3 (legs 0-2) and is FDCAN2, bus 1 carries ids 4-6 (legs 3-5) and is
 * FDCAN1; FDCAN3 is not wired to a drive and not started (its BUS_OFF is normal). */
#define BOARD_DRIVE_CAN_LIST \
    X(FDCAN2, GPIOB, GPIO_PIN_5, GPIOB, GPIO_PIN_6, GPIO_AF9_FDCAN2, FDCAN2_IT0_IRQn) \
    X(FDCAN1, GPIOD, GPIO_PIN_0, GPIOD, GPIO_PIN_1, GPIO_AF9_FDCAN1, FDCAN1_IT0_IRQn)
#define BOARD_BUS_FDCAN2 0 /* the core's bus of each instance (hal_can_irq.c's handlers) */
#define BOARD_BUS_FDCAN1 1

/* ---- USB full-speed device (PA11 DM / PA12 DP: the board's USB-C connector) ---- */
#define BOARD_USB_VID 0x0483U     /* ST's, with its virtual-COM PID: a placeholder until the project has its own */
#define BOARD_USB_PID 0x5740U
#define BOARD_USB_MANUFACTURER "Stewart Platform 2.0"
#define BOARD_USB_PRODUCT "G474 controller"

/* ---- the debug console (text lines, fw_log.h): header A2/A3, a USB-UART adapter (the board has no bridge) ---- */
#define BOARD_CONSOLE_UART USART2 /* PA2 TX, PA3 RX, AF7, 115200 8N1 */
#define BOARD_CONSOLE_BAUD 115200U
#define BOARD_CONSOLE_RING 1024 /* bytes waiting for the UART */
#define BOARD_USB_RING 2048     /* bytes waiting for the USB */

/* ---- the ESP32-C3 link (fw_aux.h, firmware/esp32c3-link): header B10 TX -> ESP GPIO4, B11 RX <- ESP GPIO10, 3V3 logic ---- */
#define BOARD_AUX_UART USART3 /* PB10 TX, PB11 RX, AF7, 8N1; RX by DMA1 channel 1 (hal_aux.c) */
#define BOARD_AUX_PORT GPIOB
#define BOARD_AUX_PINS (GPIO_PIN_10 | GPIO_PIN_11)
#define BOARD_AUX_AF GPIO_AF7_USART3
#define BOARD_AUX_IRQ USART3_IRQn
#ifndef BOARD_AUX_BAUD /* (a link test builds others: -DBOARD_AUX_BAUD=...; the ESP sets its own with `baud <b>`) */
#define BOARD_AUX_BAUD 1000000U /* the fastest both clocks divide exactly (170 MHz / 1 M, 80 MHz / 1 M); 2 M also ran clean (bench 2026-12-04) */
#endif

/* ---- the user LED (LED1, PC0: the pin the factory demo toggles; also header C0): heartbeat; steady in fault ---- */
#define BOARD_LED_PORT GPIOC
#define BOARD_LED_PIN GPIO_PIN_0
#define BOARD_LED_CLK_ENABLE() __HAL_RCC_GPIOC_CLK_ENABLE()
#define BOARD_LED_ON GPIO_PIN_SET

/* ---- the cooling fan (firmware/g474/core/fw_fan.c, firmware/g474/src/hal_pwm.c): PC7 -> the LR7843 low-side MOSFET gate (gate high = fan on), 25 kHz PWM from TIM8 CH2 ----
 * PC7 is TIM8_CH2 on AF4 (DS12288 Rev 6, Table 13, row PC7: AF2 TIM3_CH2, AF3 HRTIM1_FLT5, AF4 TIM8_CH2). TIM3 is the FDCAN timestamp counter and TIM2 the clock (hal_time.c): neither is the fan's */
#define BOARD_FAN_PORT GPIOC
#define BOARD_FAN_PIN GPIO_PIN_7
#define BOARD_FAN_AF GPIO_AF4_TIM8
#define BOARD_FAN_TIM TIM8
#define BOARD_FAN_PWM_HZ 25000UL
#define BOARD_FAN_CLK_ENABLE() __HAL_RCC_GPIOC_CLK_ENABLE()

/* ---- the lamp beside the camera, looking up at the plate (firmware/g474/src/hal_pwm.c; wired by the user 2026-12-13): PE3 -> a MOSFET gate (gate high = lit) ----
 * PE3 is TIM20_CH2 on AF6 (DS12288 Rev 6 Table 13, row PE3: AF2 TIM3_CH2, AF6 TIM20_CH2; TIM3 is the FDCAN timestamp counter, so not AF2). The frequency is a first choice:
 * a camera exposure e that is not a whole number of PWM periods sees the lamp's brightness off by up to min(d, 1-d)/(f*e) (rolling-shutter rows each integrate their own e:
 * moving bands), so f*e must be large: at 2 kHz an exposure of 2 ms is 4 periods (<= 12 % at d = 0.5, 0 when whole), 0.5 ms is 1 period (bands). Measured 2026-12-13 on camd's
 * recording lamp-1797112524 (90 fps, auto exposure, one steady middle level): frame mean 109.6 +- 0.03 gray, each row's temporal std 0.12 gray (the sensor's noise): no bands there.
 * One level is not a proof: the other levels' banding was never measured; if bands show, the next step up is 25 kHz (the fan's, same
 * gate type, TIM20 at PSC 0 gives 6800 steps), at the cost of the gate's switching losses and edges */
#define BOARD_LIGHT_PORT GPIOE
#define BOARD_LIGHT_PIN GPIO_PIN_3
#define BOARD_LIGHT_AF GPIO_AF6_TIM20
#define BOARD_LIGHT_TIM TIM20
#define BOARD_LIGHT_PWM_HZ 2000UL
#define BOARD_LIGHT_CLK_ENABLE() __HAL_RCC_GPIOE_CLK_ENABLE()

/* ---- the motor supply's switch (firmware/g474/core/fw_mpwr.c, firmware/g474/src/hal_mpwr.c): PE4 -> the MOSFET gate that switches the 24 V to the drives (user, 2026-12-11).
 * The board has an external 10 kOhm gate-source pull-down and a series gate resistor: the gate is low from reset whatever the firmware does, so the supply is
 * off from power-up until the core says ON (docs/hardware/controller-g474.md, the motor supply). BOARD_MPWR_ON_LEVEL 1 = gate high powers the motors: the
 * polarity of an N-channel MOSFET, the only one a pull-down holds off. The bench confirms it (2026-12-11): the drives answer after this switch's ON and are dark
 * before it, in four power-ups x six drives (same file, the SERVO42D power-up timing). */
#define BOARD_HAS_SUPPLY_GATE 1 /* the pin below: main() wires hal_mpwr.c, which alone names it */
#define BOARD_MPWR_PORT GPIOE
#define BOARD_MPWR_PIN GPIO_PIN_4
#define BOARD_MPWR_ON_LEVEL 1U /* gate high = motor supply on */
#define BOARD_MPWR_CLK_ENABLE() __HAL_RCC_GPIOE_CLK_ENABLE()
/* The drives' 24 V comes through that switch (bench 2026-12-11): after every reset they are dark until `power motor on`. The core starts with the switch off (fw_app.c, #512). */
#define BOARD_DRIVES_SWITCHED 1

/* ---- the IMU (GY-9255 = MPU-9255 on I2C3, header C8 SCL / C9 SDA, 3V3; the module has its own pull-ups, AD0 low = 0x68) ---- */
#define BOARD_IMU_I2C I2C3
#define BOARD_IMU_PORT GPIOC
#define BOARD_IMU_SCL GPIO_PIN_8  /* PC8 AF8 */
#define BOARD_IMU_SDA GPIO_PIN_9  /* PC9 AF8 */
#define BOARD_IMU_AF GPIO_AF8_I2C3
#define BOARD_IMU_TIMING 0x30A0A7FBU /* 400 kHz from the 170 MHz PCLK1 (CubeMX value for the G4 at 170 MHz) */

/* ---- supervision ---- */
#define BOARD_IWDG_MS 50U         /* a reset if the core's timer event does not run for this long: SysTick (above every handler) feeds the dog while it does (drives stop on their own 0x98) */
#define BOARD_STARVE_MS 400U      /* ... and the main loop (it only sleeps, blinks the LED, feeds nothing) is not starved of the CPU this long: a shorter starvation is a note (LOG!), not a reset */
#define BOARD_TX_STUCK_S 0.020    /* a CAN frame still in the TX FIFO after this long is cancelled (controller-g474 §4) */
#endif
