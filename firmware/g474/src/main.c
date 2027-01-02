/* Start-up and the main loop. The glue between the chip's events and the core is hal_core.c, the host's link commands usb_link.c,
 * the watchdog and the stall/crash notes hal_stall.c. */
#include "app_priv.h"
#include "fw_bootloop.h"
#ifdef HAL_BOOT_DRILL
#include "fw_bootdrill.h"
#if HAL_BOOT_DRILL == 2 /* the hang drill: a spin in place of the fault, to prove the dog the inits run under (hal_dog_boot, #834) resets a hang too */
#define DRILL_FAULT() for (;;) { }
#else
#define DRILL_FAULT() __builtin_trap()
#endif
#define DRILL_COUNT ((&TAMP->BKP0R)[BOARD_BKP_REGS - 1]) /* the drill's own count: the chip's last backup register */
#endif
#include "hal_port.h"

#ifndef FW_ID
#define FW_ID 0U /* the source hash extra.py bakes in; 0 = built outside PlatformIO */
#endif

fw_app g_app;
volatile uint32_t heartbeat;
volatile uint32_t main_turns;
fw_reset boot_reset;

/* ---- start-up ---- */
static void led_init(void) {
    BOARD_LED_CLK_ENABLE();
    GPIO_InitTypeDef g = {0};
    g.Pin = BOARD_LED_PIN;
    g.Mode = GPIO_MODE_OUTPUT_PP;
    HAL_GPIO_Init(BOARD_LED_PORT, &g);
}

int main(void) {
#ifdef BOARD_HAS_SUPPLY_GATE
    hal_mpwr_init(); /* the motor supply's gate, OFF, before anything else: the MCU's own hold on top of the board's pull-down (hal_mpwr.c) */
#endif
    SCB->VTOR = FLASH_BASE; /* the ROM's DFU "leave" jumps here with the system memory still mapped at 0 */
    fw_reset reset = hal_reset_cause(); /* before the DFU check: it counts the watchdog resets in a row (firmware/g474/core/fw_bootloop.c) */
    dfu_if_asked(reset);
    __HAL_DBGMCU_FREEZE_IWDG(); /* a halted debugger does not reset the chip */
    hal_dog_boot(); /* the inits below run under a dog, so a hang in one is a reset the boot-loop count sees (#834); the ROM's DFU above cannot run under one */
    HAL_Init();
    CoreDebug->DEMCR |= CoreDebug_DEMCR_TRCENA_Msk;
    DWT->CTRL |= DWT_CTRL_CYCCNTENA_Msk;
    __HAL_RCC_RTCAPB_CLK_ENABLE();
    __HAL_RCC_PWR_CLK_ENABLE();
    HAL_PWR_EnableBkUpAccess();
    hal_clock_init();
    NVIC_SetPriority(SysTick_IRQn, 0); /* (the clock setup re-inits SysTick at the lowest priority) */
    boot_reset = reset;
    led_init();
    hal_time_init();
#if FW_FAN
    hal_fan_init(); /* the gate low and the PWM owning it, before anything else runs */
#endif
#if FW_LIGHT
    hal_light_init();
#endif
    fw_cfg_t cfg;
    fw_cfg_default(&cfg);
    cfg.fw_id = FW_ID;
    cfg.drives_switched = BOARD_DRIVES_SWITCHED != 0;
    fw_app_port io = {.can_tx = hal_can_tx, .usb_write = hal_usb_write, .console = hal_console, .can_ec = hal_can_ec}; /* (an output the machine lacks stays NULL) */
#if FW_ESP
    io.aux_write = hal_aux_write;
#endif
#if FW_FAN
    io.fan_pwm = hal_fan_pwm;
#endif
#ifdef BOARD_HAS_SUPPLY_GATE
    io.mpwr_set = hal_mpwr_set;
#endif
#if FW_LIGHT
    io.light_pwm = hal_light_pwm;
#endif
    hal_uart_init(); /* before the core: its first line (why the chip reset) goes to a console that is up */
    fw_app_init(&g_app, &cfg, &io, reset, hal_now());
    hal_trace_boot(TAMP->BKP14R == STALL_MARK || TAMP->BKP1R == CRASH_MARK);
    crash_report();
    hal_can_init();
#ifdef HAL_BOOT_DRILL
    { /* the boot-loop drill (bench: env drg_st10_bootdrill only, `sh firmware/g474/bootdrill.sh`): a fault before the USB is up on every boot, until the drill's own count
       * (DRILL_COUNT, from the raw reset flags: firmware/g474/core/fw_bootdrill.h) passes FW_BOOTDRILL_MAX; then the image boots normally, so a breaker that failed leaves a board the host can reach */
        bool trap;
        DRILL_COUNT = fw_bootdrill_next(DRILL_COUNT, (hal_reset_csr & (RCC_CSR_IWDGRSTF | RCC_CSR_WWDGRSTF)) != 0U, &trap);
        if (trap) DRILL_FAULT();
    }
#endif
    hal_usb_init();
#if FW_ESP
    hal_aux_init();
#endif
    watchdog_init();
    __disable_irq(); /* the one pump from thread level: hal_ticks() is not re-entrant, the timer interrupt is live by now */
    hal_pump();
    __enable_irq();

#if BOARD_USB_DEADMAN_S
    __HAL_RCC_SYSCFG_CLK_ENABLE();
    const bool deadman = fw_usb_deadman((hal_reset_csr & RCC_CSR_BORRSTF) != 0U, (hal_reset_csr & RCC_CSR_SFTRSTF) != 0U,
                                        (SYSCFG->MEMRMP & SYSCFG_MEMRMP_MEM_MODE) == SYSCFG_MEMRMP_MEM_MODE_0 /* system flash at 0: the ROM jumped here */);
#endif
    uint32_t seen = 0, loop_t0 = HAL_GetTick(); /* (the SysTick count, 1 kHz: one aligned word. Not hal_now(): hal_ticks() is not re-entrant, and the TIM2 interrupt between its counter read and its compare adds a spurious 2^32 ticks (429 s) to the time base: #894) */
    bool boot_ok = false; /* the boot-loop count (BKP0R) is cleared once the loop has run FW_BOOTLOOP_OK_S */
    for (;;) {
        if (!boot_ok && HAL_GetTick() - loop_t0 >= (uint32_t)(FW_BOOTLOOP_OK_S * 1000.0)) {
            boot_ok = true;
            if (TAMP->BKP0R != 0) TAMP->BKP0R = 0;
        }
#if BOARD_USB_DEADMAN_S
        static bool usb_seen;
        usb_seen = usb_seen || hal_usb_up();
        if (deadman && !usb_seen && HAL_GetTick() - loop_t0 >= BOARD_USB_DEADMAN_S * 1000U) dfu_enter();
#endif
        if (heartbeat != seen) { /* the timer interrupt has run since (the watchdog is fed by SysTick, systick_c) */
            seen = heartbeat;
            if ((seen & 0x3FU) == 0) { /* ~12 Hz: the LED blinks; steady when the machine is in fault */
                if (g_app.core.state == FW_FAULT) HAL_GPIO_WritePin(BOARD_LED_PORT, BOARD_LED_PIN, BOARD_LED_ON);
                else HAL_GPIO_TogglePin(BOARD_LED_PORT, BOARD_LED_PIN);
            }
        }
        hal_trace_step();
        log_step();
#ifdef HAL_PRF
        prof_step();
#endif
#ifdef HAL_PROF
        if (starve_req_ms) { /* (a drill: the thread is busy, the interrupts run) */
            uint32_t ms = starve_req_ms, c0 = DWT->CYCCNT;
            starve_req_ms = 0;
            while ((DWT->CYCCNT - c0) < ms * (BOARD_SYSCLK_HZ / 1000U)) { }
        }
#endif
        hal_console_flush(); /* the lines the interrupts said since the last turn (one writer: this thread) */
        main_turns++;
        __WFI();
    }
}
