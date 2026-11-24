/* Start-up, the glue between the chip's events and the core, and the watchdog. The core (core/fw_app.c) is plain C
 * and knows nothing of the chip; this file hands it time, CAN frames and USB bytes, and turns its wake request
 * into the TIM2 compare. Everything that touches g_app runs at one interrupt priority (hal_port.h). */
#include <math.h>
#include <stdio.h>

#include "fw_log.h"
#include "hal_port.h"

#ifndef FW_ID
#define FW_ID 0U /* the source hash extra.py bakes in; 0 = built outside PlatformIO */
#endif

static fw_app g_app;
static volatile uint32_t heartbeat;
static IWDG_HandleTypeDef hiwdg;
static uint32_t stray;

#define CAN_BITRATE 500000.0

/* ---- the chip's events into the core ---- */
void hal_pump(void) { hal_wake_arm(fw_next_wake(&g_app.core)); }

void hal_tick_event(void) {
    heartbeat++;
    double now = hal_now();
    fw_run(&g_app.core, now);
    hal_can_watch(now);
    hal_pump();
}

/* a frame's end: its SOF (the FDCAN timestamp) plus its exact length on the wire, never in the future */
static double frame_end(uint64_t ref, uint16_t ts16, uint16_t id, uint8_t dlc, const uint8_t *d) {
    double end = hal_ts_to_s(ts16, ref) + (double)fw_can_bits(id, dlc, d) / CAN_BITRATE;
    double now = (double)ref * (1.0 / (double)BOARD_TICK_HZ);
    return end < now ? end : now;
}

void hal_core_can_rx(int bus, uint32_t id, const uint8_t *d, uint8_t dlc, uint16_t ts16) {
    uint64_t ref = hal_ticks();
    int leg = fw_leg_of(&g_app.core, bus, id);
    if (leg < 0) { /* an address that is not wired to this bus (or none yet): counted, said once in a while */
        if ((stray++ & 0xFFU) == 0) {
            char line[48], msg[40];
            snprintf(msg, sizeof msg, "address %lu seen on bus %d", (unsigned long)id, bus);
            fw_log_error(line, sizeof line, msg);
            hal_console(NULL, line);
        }
        return;
    }
    double now = (double)ref * (1.0 / (double)BOARD_TICK_HZ);
    fw_can_rx(&g_app.core, now, leg, d, dlc, frame_end(ref, ts16, (uint16_t)id, dlc, d));
    hal_pump();
}

void hal_core_tx_done(int bus, uint16_t ts16, const fw_frame *sent) {
    uint64_t ref = hal_ticks();
    fw_tx_done(&g_app.core, bus, frame_end(ref, ts16, sent->id, sent->dlc, sent->d));
    hal_pump();
}

void hal_core_bus_off(int bus) {
    fw_bus_off(&g_app.core, hal_now(), bus);
    hal_pump();
}

void hal_core_tx_lost(int bus, const fw_frame *lost) {
    fw_tx_lost(&g_app.core, hal_now(), bus, lost);
}

void hal_core_tx_cancelled(int bus) {
    fw_tx_cancelled(&g_app.core, hal_now(), bus);
    hal_pump();
}

int hal_outstanding(int bus) {
    int n = 0;
    for (int i = 0; i < FW_N; i++)
        if (fw_bus_of(&g_app.core, i) == bus && !isnan(g_app.core.leg[i].asked)) n++;
    return n;
}

/* Into the ROM's USB DFU without the BOOT0 jumper (flash.sh): the host writes "DFU!\n" to the link while the machine is off or in
 * fault (nothing is being moved); the chip resets with a magic in a backup register and main() jumps to the ROM before anything
 * else starts (the watchdog included: it is not running yet, the ROM would not refresh it). */
#define DFU_MAGIC 0xDF0DF0A5U
static const char DFU_WORD[] = "DFU!\n";
static const char LOG_WORD[] = "LOG!\n";
size_t hal_console_history(char *out, size_t max);

static void dfu_if_asked(void) {
    __HAL_RCC_RTCAPB_CLK_ENABLE();
    if (TAMP->BKP0R != DFU_MAGIC) return;
    __HAL_RCC_PWR_CLK_ENABLE();
    HAL_PWR_EnableBkUpAccess();
    TAMP->BKP0R = 0;
    __HAL_RCC_SYSCFG_CLK_ENABLE();
    __HAL_SYSCFG_REMAPMEMORY_SYSTEMFLASH();
    const uint32_t *rom = (const uint32_t *)0x1FFF0000U; /* AN2606 */
    __set_MSP(rom[0]);
    ((void (*)(void))rom[1])();
}

static void dfu_watch(const uint8_t *p, size_t n) {
    static size_t at, lat;
    for (size_t i = 0; i < n; i++) {
        lat = p[i] == (uint8_t)LOG_WORD[lat] ? lat + 1 : (p[i] == (uint8_t)LOG_WORD[0] ? 1 : 0);
        if (lat == sizeof LOG_WORD - 1) { /* the console's last lines (S, A, X: TEC, errors, given-up requests) as text on the link */
            static char text[1536];
            lat = 0;
            size_t m = hal_console_history(text, sizeof text);
            for (size_t o = 0; o < m; o += 128) hal_usb_write(NULL, (const uint8_t *)text + o, m - o < 128 ? m - o : 128, false);
        }
        at = p[i] == (uint8_t)DFU_WORD[at] ? at + 1 : (p[i] == (uint8_t)DFU_WORD[0] ? 1 : 0);
        if (at == sizeof DFU_WORD - 1) {
            at = 0;
            if (g_app.core.state == FW_OFF || g_app.core.state == FW_FAULT || g_app.core.state == FW_BOOTING) {
                __HAL_RCC_PWR_CLK_ENABLE();
                HAL_PWR_EnableBkUpAccess();
                TAMP->BKP0R = DFU_MAGIC;
                NVIC_SystemReset();
            }
        }
    }
}

void hal_core_usb_rx(const uint8_t *p, size_t n) {
    dfu_watch(p, n);
    fw_app_rx(&g_app, hal_now(), p, n);
    hal_pump();
}

/* ---- start-up ---- */
static void led_init(void) {
    BOARD_LED_CLK_ENABLE();
    GPIO_InitTypeDef g = {0};
    g.Pin = BOARD_LED_PIN;
    g.Mode = GPIO_MODE_OUTPUT_PP;
    HAL_GPIO_Init(BOARD_LED_PORT, &g);
}

static void watchdog_init(void) {
    hiwdg.Instance = IWDG;
    hiwdg.Init.Prescaler = IWDG_PRESCALER_32; /* LSI 32 kHz / 32 = 1 kHz */
    hiwdg.Init.Reload = BOARD_IWDG_MS;
    hiwdg.Init.Window = IWDG_WINDOW_DISABLE;
    __HAL_DBGMCU_FREEZE_IWDG(); /* a halted debugger does not reset the chip */
    HAL_IWDG_Init(&hiwdg);
}

int main(void) {
    SCB->VTOR = FLASH_BASE; /* the ROM's DFU "leave" jumps here with the system memory still mapped at 0 */
    dfu_if_asked();
    HAL_Init();
    hal_clock_init();
    fw_reset reset = hal_reset_cause();
    led_init();
    hal_time_init();
    fw_cfg_t cfg;
    fw_cfg_default(&cfg);
    cfg.fw_id = FW_ID;
    fw_app_port io = {NULL, hal_can_tx, hal_usb_write, hal_console};
    hal_uart_init(); /* before the core: its first line (why the chip reset) goes to a console that is up */
    fw_app_init(&g_app, &cfg, &io, reset, hal_now());
    hal_can_init();
    hal_usb_init();
    watchdog_init();
    __disable_irq(); /* the one pump from thread level: hal_ticks() is not re-entrant, the timer interrupt is live by now */
    hal_pump();
    __enable_irq();

    uint32_t seen = 0;
    for (;;) {
        if (heartbeat != seen) { /* the timer interrupt has run since: refresh. Else the chip resets in BOARD_IWDG_MS, and the drives'
                                  * own 0x98 stops them (controller-g474 §6) */
            seen = heartbeat;
            HAL_IWDG_Refresh(&hiwdg);
            if ((seen & 0x3FU) == 0) { /* ~12 Hz: the LED blinks; steady when the machine is in fault */
                if (g_app.core.state == FW_FAULT) HAL_GPIO_WritePin(BOARD_LED_PORT, BOARD_LED_PIN, GPIO_PIN_SET);
                else HAL_GPIO_TogglePin(BOARD_LED_PORT, BOARD_LED_PIN);
            }
        }
        __WFI();
    }
}

void SysTick_Handler(void) { HAL_IncTick(); }

void HardFault_Handler(void) { /* nothing safe to do but stop: no refresh, the watchdog resets, the drives time out */
    __disable_irq();
    for (;;) {
    }
}
