#include <string.h>
/* Start-up, the glue between the chip's events and the core, and the watchdog. The core (core/fw_app.c) is plain C
 * and knows nothing of the chip; this file hands it time, CAN frames and USB bytes, and turns its wake request
 * into the TIM2 compare. Everything that touches g_app runs at one interrupt priority (hal_port.h). */
#include <math.h>
#include <stdio.h>

#include "fw_log.h"
#include "hal_port.h"
#include "hal_can.h"

#ifndef FW_ID
#define FW_ID 0U /* the source hash extra.py bakes in; 0 = built outside PlatformIO */
#endif

static fw_app g_app;
static volatile uint32_t heartbeat;
static IWDG_HandleTypeDef hiwdg;
static uint32_t stray;

#define CAN_BITRATE 500000.0

#define STALL_MARK 0x57A11ED5U
static volatile uint32_t main_turns;

/* ---- the chip's events into the core ---- */
void hal_pump(void) { hal_wake_arm(fw_next_wake(&g_app.core)); }

/* CPU load of the core's event handlers (DWT cycle counter), written into the backup registers every 128 ticks so a hang's last
 * reading survives the watchdog reset (boot_note says it): BKP6R max cycles of one handler, BKP7R busy per mille of the window,
 * BKP8R the events in it. The G474 has no double FPU: the core's doubles are software. */
static uint32_t busy_cyc, max_cyc, win_start, win_events;
static uint32_t prof_n[2], prof_sum[2], prof_max[2]; /* [0] the tick event, [1] a CAN rx: count, cycles, worst (live: LOG! prints them) */
static void load_note(uint32_t t0, int kind) {
    uint32_t c = DWT->CYCCNT - t0;
    prof_n[kind]++;
    prof_sum[kind] += c;
    if (c > prof_max[kind]) prof_max[kind] = c;
    busy_cyc += c;
    if (c > max_cyc) max_cyc = c;
    win_events++;
}
static void load_flush(void) {
    uint32_t span = DWT->CYCCNT - win_start;
    TAMP->BKP6R = max_cyc;
    TAMP->BKP7R = (uint32_t)(((uint64_t)busy_cyc * 1000U) / (span ? span : 1U));
    TAMP->BKP8R = win_events;
    busy_cyc = max_cyc = win_events = 0;
    win_start = DWT->CYCCNT;
}

void hal_tick_event(void) {
    uint32_t t0 = DWT->CYCCNT;
    heartbeat++;
    double now = hal_now();
    fw_run(&g_app.core, now);
    hal_can_watch(now);
    hal_pump();
    load_note(t0, 0);
    if ((heartbeat & 0x7FU) == 0) load_flush();
}

/* a frame's end: its SOF (the FDCAN timestamp) plus its exact length on the wire, never in the future */
static double frame_end(uint64_t ref, uint16_t ts16, uint16_t id, uint8_t dlc, const uint8_t *d) {
    static double bit_s[256]; /* n bits / CAN_BITRATE, each divided once (a soft-double divide is 650 cycles) */
    unsigned nb = fw_can_bits(id, dlc, d);
    if (nb >= 256U) nb = 255U; /* (no frame is that long) */
    if (bit_s[nb] == 0.0) bit_s[nb] = (double)nb / CAN_BITRATE;
    double end = hal_ts_to_s(ts16, ref) + bit_s[nb];
    double now = (double)ref * (1.0 / (double)BOARD_TICK_HZ);
    return end < now ? end : now;
}

static uint32_t last_rx[3][2];
static unsigned last_rx_h;
void hal_core_can_rx(int bus, uint32_t id, const uint8_t *d, uint8_t dlc, uint16_t ts16) {
    last_rx[last_rx_h % 3U][0] = (uint32_t)bus << 28 | dlc << 16 | (id & 0xFFFFU);
    last_rx[last_rx_h % 3U][1] = (uint32_t)d[0] | (uint32_t)d[1] << 8 | (uint32_t)d[2] << 16 | (uint32_t)d[3] << 24;
    last_rx_h++;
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
    uint32_t t0 = DWT->CYCCNT;
    fw_can_rx(&g_app.core, now, leg, d, dlc, frame_end(ref, ts16, (uint16_t)id, dlc, d));
    hal_pump();
    load_note(t0, 1);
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
extern char boot_note[256], boot_note2[400];
static fw_reset boot_reset;

void crash_report(void);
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
            size_t m = (size_t)snprintf(text, sizeof text, "N %s|reset=%d\nM %s\nP tick n=%lu avg=%lu max=%lu rx n=%lu avg=%lu max=%lu (cycles; 170 MHz)\n", boot_note, (int)boot_reset, boot_note2,
                                    (unsigned long)prof_n[0], (unsigned long)(prof_sum[0] / (prof_n[0] ? prof_n[0] : 1)), (unsigned long)prof_max[0],
                                    (unsigned long)prof_n[1], (unsigned long)(prof_sum[1] / (prof_n[1] ? prof_n[1] : 1)), (unsigned long)prof_max[1]);
            m += hal_console_history(text + m, sizeof text - m);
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
    CoreDebug->DEMCR |= CoreDebug_DEMCR_TRCENA_Msk;
    DWT->CTRL |= DWT_CTRL_CYCCNTENA_Msk;
    __HAL_RCC_RTCAPB_CLK_ENABLE();
    __HAL_RCC_PWR_CLK_ENABLE();
    HAL_PWR_EnableBkUpAccess();
    hal_clock_init();
    NVIC_SetPriority(SysTick_IRQn, 0); /* (the clock setup re-inits SysTick at the lowest priority) */
    fw_reset reset = hal_reset_cause();
    boot_reset = reset;
    led_init();
    hal_time_init();
    fw_cfg_t cfg;
    fw_cfg_default(&cfg);
    cfg.fw_id = FW_ID;
    fw_app_port io = {NULL, hal_can_tx, hal_usb_write, hal_console};
    hal_uart_init(); /* before the core: its first line (why the chip reset) goes to a console that is up */
    fw_app_init(&g_app, &cfg, &io, reset, hal_now());
    crash_report();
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
        main_turns++;
        __WFI();
    }
}

/* A stall's place: the main loop counts its turns (SysTick wakes it every ms even when idle); SysTick, raised above everything, sees a
 * count that stood 30 ms and keeps where it interrupted (pc, lr, the active IRQ bits) in the backup registers: the watchdog then
 * resets the chip, and the next boot's note says where the stall was. */
void systick_c(const uint32_t *sp) {
    static uint32_t seen, still;
    if (!main_turns) return; /* the boot (flash waits, the watchdog start) is not a stall */
    if (main_turns != seen) {
        seen = main_turns;
        still = 0;
    } else if (++still == 30U) {
        const fw_t *f = &g_app.core;
        TAMP->BKP9R = sp[6];
        TAMP->BKP10R = sp[5];
        TAMP->BKP11R = NVIC->IABR[0];
        TAMP->BKP12R = NVIC->IABR[1];
        TAMP->BKP13R = NVIC->IABR[2];
        TAMP->BKP15R = (uint32_t)(int32_t)((fw_next_wake(f) - f->now) * 1e6);
        TAMP->BKP16R = (uint32_t)(int32_t)((fw_send_wake(f) - f->now) * 1e6);
        TAMP->BKP17R = (uint32_t)f->nctl | (uint32_t)f->ndue << 8 | (uint32_t)f->state << 16 | (uint32_t)f->boot_sent << 24;
        TAMP->BKP18R = (g_can[0].tx_full & 0xFFFFU) | g_can[1].tx_full << 16;
        TAMP->BKP19R = (uint32_t)(int32_t)((f->tim_next - f->now) * 1e6);
        TAMP->BKP20R = prof_sum[0] / (prof_n[0] ? prof_n[0] : 1U);
        TAMP->BKP21R = prof_max[0];
        TAMP->BKP22R = prof_n[0];
        TAMP->BKP23R = prof_sum[1] / (prof_n[1] ? prof_n[1] : 1U);
        TAMP->BKP24R = prof_max[1];
        TAMP->BKP25R = prof_n[1];
        volatile uint32_t *pr = &TAMP->BKP26R; /* the last three CAN frames taken: (bus << 28 | dlc << 16 | id, data 0..3) */
        for (int k = 0; k < 3; k++) {
            pr[2 * k] = last_rx[(last_rx_h + (unsigned)k) % 3U][0];
            pr[2 * k + 1] = last_rx[(last_rx_h + (unsigned)k) % 3U][1];
        }
        TAMP->BKP14R = STALL_MARK;
    }
}

__attribute__((naked)) void SysTick_Handler(void) {
    __asm volatile("tst lr, #4\n ite eq\n mrseq r0, msp\n mrsne r0, psp\n push {r0, lr}\n bl HAL_IncTick\n pop {r0, lr}\n"
                   "push {r4, lr}\n bl systick_c\n pop {r4, pc}\n");
}

/* A crash leaves its place in the backup registers (BKP1R marker, 2 pc, 3 lr, 4 CFSR, 5 BFAR) for the next boot's console
 * ("E hardfault ..."), then waits for the watchdog: a reset with no such line is a hang, not a fault. */
#define CRASH_MARK 0xC4A5C4A5U
char boot_note[256], boot_note2[400]; /* this boot's reason (a crash's place, else the reset cause): LOG! says it first, the console history may have rolled past it */
void hard_fault_c(const uint32_t *sp) {
    __HAL_RCC_RTCAPB_CLK_ENABLE();
    __HAL_RCC_PWR_CLK_ENABLE();
    HAL_PWR_EnableBkUpAccess();
    TAMP->BKP2R = sp[6];
    TAMP->BKP3R = sp[5];
    TAMP->BKP4R = SCB->CFSR;
    TAMP->BKP5R = SCB->BFAR;
    TAMP->BKP1R = CRASH_MARK;
    __disable_irq();
    for (;;) {
    }
}

__attribute__((naked)) void HardFault_Handler(void) {
    __asm volatile("tst lr, #4\n ite eq\n mrseq r0, msp\n mrsne r0, psp\n b hard_fault_c\n");
}

void crash_report(void) { /* the boot's: where the last run crashed (once), and its last CPU-load reading */
    __HAL_RCC_RTCAPB_CLK_ENABLE();
    char line[256];
    int n = 0;
    if (TAMP->BKP1R == CRASH_MARK) {
        n = snprintf(line, sizeof line, "E hardfault pc=%08lx lr=%08lx cfsr=%08lx bfar=%08lx ", (unsigned long)TAMP->BKP2R,
                     (unsigned long)TAMP->BKP3R, (unsigned long)TAMP->BKP4R, (unsigned long)TAMP->BKP5R);
        TAMP->BKP1R = 0;
    }
    if (TAMP->BKP14R == STALL_MARK) {
        n += snprintf(line + n, sizeof line - (size_t)n, "STALL pc=%08lx lr=%08lx act=%lx w=%ld sw=%ld tim=%ld c/d/s/b=%08lx txfull=%08lx ", (unsigned long)TAMP->BKP9R,
                      (unsigned long)TAMP->BKP10R, (unsigned long)TAMP->BKP11R, (long)(int32_t)TAMP->BKP15R, (long)(int32_t)TAMP->BKP16R,
                      (long)(int32_t)TAMP->BKP19R, (unsigned long)TAMP->BKP17R, (unsigned long)TAMP->BKP18R);
        char *e = boot_note2;
        e += snprintf(e, sizeof boot_note2 - (size_t)(e - boot_note2), "tick avg %lu max %lu n %lu, rx avg %lu max %lu n %lu cycles;", (unsigned long)TAMP->BKP20R,
                      (unsigned long)TAMP->BKP21R, (unsigned long)TAMP->BKP22R, (unsigned long)TAMP->BKP23R, (unsigned long)TAMP->BKP24R,
                      (unsigned long)TAMP->BKP25R);
        e += snprintf(e, sizeof boot_note2 - (size_t)(e - boot_note2), " last rx (bus<<28|dlc<<16|id, d0..3): %08lx %08lx / %08lx %08lx / %08lx %08lx", (unsigned long)TAMP->BKP26R, (unsigned long)TAMP->BKP27R,
                      (unsigned long)TAMP->BKP28R, (unsigned long)TAMP->BKP29R, (unsigned long)TAMP->BKP30R, (unsigned long)TAMP->BKP31R);
        TAMP->BKP14R = 0;
    }
    snprintf(line + n, sizeof line - (size_t)n, "load: max %lu cyc, busy %lu permille of %lu events", (unsigned long)TAMP->BKP6R,
             (unsigned long)TAMP->BKP7R, (unsigned long)TAMP->BKP8R);
    strncpy(boot_note, line, sizeof boot_note - 1);
}
