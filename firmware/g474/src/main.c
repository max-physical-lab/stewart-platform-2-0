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
#define CRASH_MARK 0xC4A5C4A5U
static volatile uint32_t main_turns;
#if defined(HAL_TRACE) || defined(HAL_PROF)
#define HAL_PRF 1 /* the PC histogram (PRF!): in the trace env, and alone in drg_st10_prof (the production code, no recorder) */
#endif

/* ---- the chip's events into the core ---- */
void hal_pump(void) {
#ifdef HAL_TRACE
    static int prev = FW_BOOTING; /* a fault (the boot's by design aside) freezes the recorder: its ring then holds the wire that led to it */
    int s = g_app.core.state;
    if ((s == FW_FAULT && prev != FW_FAULT && prev != FW_BOOTING) || (prev == FW_ON && s != FW_ON)) hal_trace_freeze(); /* (a fault, or the end of an ON: the ring holds the run up to it) */
    prev = s;
#ifdef HAL_TRACE_RESTART /* HAL_TRACE_RESTART: a leg's tick fit restarting while ON for 2 s freezes the ring: the frames sent and taken up to a sample 200 us off its fit */
    static double on_at;
    static bool was_on;
    static uint32_t ep[FW_N];
    if (s == FW_ON && !was_on) on_at = g_app.core.now;
    was_on = s == FW_ON;
    for (int i = 0; i < FW_N; i++) {
        if (s == FW_ON && g_app.core.now > on_at + 2.0 && g_app.core.leg[i].tick.epoch != ep[i]) hal_trace_freeze();
        ep[i] = g_app.core.leg[i].tick.epoch;
    }
#endif
#endif
    hal_wake_arm(fw_next_wake(&g_app.core));
}

/* CPU load of the core's event handlers (DWT cycle counter), written into the backup registers every 128 ticks so a hang's last
 * reading survives the watchdog reset (boot_note says it): BKP6R max cycles of one handler, BKP7R busy per mille of the window,
 * BKP8R the events in it. The G474 has no double FPU: the core's doubles are software. */
static uint32_t busy_cyc, max_cyc, win_start, win_events;
static uint32_t prof_total, prof_irq; /* CPU load while ON: SysTick (1 kHz, above every handler) finds an interrupt handler running (an IABR bit) or the main loop (idle: it only sleeps and feeds the watchdog); LOG! says the share */
static uint32_t starve_n, starve_max; /* main-loop starvations of 30 ms or more (the load that the CPU could not give it) and the longest, ms: LOG! says them */
static uint32_t prof_n[2], prof_sum[2], prof_max[2]; /* [0] the tick event, [1] a CAN rx: count, cycles, worst (live: LOG! prints them) */
static uint32_t usb_n, usb_max; /* a USB packet in (the OTG interrupt: the OUT endpoint NAKs the host's write until it returns): count, worst cycles; LOG! prints them */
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
#ifdef HAL_TRACE
    { /* (a tick's marker, 'E' on bus 3: id = the F5 timer's count, d0..2 = ctl queue, state, timed steps) */
        static uint32_t mt_seen;
        uint32_t dm = main_turns - mt_seen; /* the main loop's turns since the last tick event: 0 = no idle time between two events */
        mt_seen = main_turns;
        uint8_t k[3] = {(uint8_t)g_app.core.nctl, (uint8_t)g_app.core.state, (uint8_t)(dm > 255U ? 255U : dm)};
        hal_trace(3, 'E', (uint8_t)g_app.core.tim_k, 3, k, (uint32_t)(uint64_t)(now * (double)BOARD_TICK_HZ));
    }
#endif
    fw_run(&g_app.core, now);
#ifdef HAL_TRACE
    { /* (what the next wake is made of, 'E' on bus 2 with id 200 + term: 0..5 a leg's send_at, 6 the F5 timer, 7..8 a bus's acquiring, 9 the control queue, 10 a timed step, 11 the host's silence, 12 a request's no-reply; d0..1 = its us from now) */
        const fw_t *c = &g_app.core;
        double best = INFINITY;
        int why = 13;
        for (int i = 0; i < FW_N; i++)
            if (c->leg[i].send_at < best) best = c->leg[i].send_at, why = i;
        if (c->tim_next < best) best = c->tim_next, why = 6;
        for (int bk = 0; bk < FW_NB; bk++) {
            double a;
            if (c->bus[bk].nheld && (a = fw_acquiring(c, bk)) < best) best = a, why = 7 + bk;
        }
        if (c->nctl && c->now + FW_TICK < best) best = c->now + FW_TICK, why = 9;
        for (int k2 = 0; k2 < c->ndue; k2++)
            if (c->due[k2].t < best) best = c->due[k2].t, why = 10;
        if (c->state == FW_ON && c->usb_t + FW_USB_FAULT < best) best = c->usb_t + FW_USB_FAULT, why = 11;
        double am = fw_amin(c);
        if (!isnan(am) && am + FW_NO_REPLY < best) best = am + FW_NO_REPLY, why = 12;
        double us = (best - c->now) * 1e6;
        int16_t v = us > 32000.0 ? 32000 : us < -32000.0 ? -32000 : (int16_t)us;
        uint32_t cy = (DWT->CYCCNT - t0) >> 9; /* the event's cost so far, 512-cycle units */
        uint8_t k[3] = {(uint8_t)((uint16_t)v >> 8), (uint8_t)v, (uint8_t)(cy > 255U ? 255U : cy)};
        hal_trace(2, 'E', (uint32_t)(200 + why), 3, k, (uint32_t)(uint64_t)(now * (double)BOARD_TICK_HZ));
    }
#endif
    hal_can_watch(now);
    hal_pump();
    load_note(t0, 0);
    if ((heartbeat & 0x7FU) == 0) load_flush();
}

/* a frame's end: its SOF (the FDCAN timestamp) plus its exact length on the wire, never in the future */
static double frame_end(uint64_t ref, double ref_d, uint16_t ts16, uint16_t id, uint8_t dlc, const uint8_t *d) {
    unsigned nb = fw_can_bits(id, dlc, d);
    if (nb >= 256U) nb = 255U; /* (no frame is that long) */
    uint64_t end = hal_ts_to_ticks(ts16, ref) + (uint64_t)nb * (BOARD_TICK_HZ / (uint32_t)CAN_BITRATE); /* the bit time is a whole number of ticks (2 us = 20): integers, one conversion */
    uint32_t ago = (uint32_t)(ref - (end < ref ? end : ref)); /* (under 7 ms: the SOF is younger than that) */
    return (ref_d - (double)ago) * (1.0 / (double)BOARD_TICK_HZ);
}

static uint32_t last_rx[3][2];
static unsigned last_rx_h;
void hal_core_can_rx(int bus, uint32_t id, const uint8_t *d, uint8_t dlc, uint16_t ts16) {
    last_rx[last_rx_h % 3U][0] = (uint32_t)bus << 28 | dlc << 16 | (id & 0xFFFFU);
    last_rx[last_rx_h % 3U][1] = (uint32_t)d[0] | (uint32_t)d[1] << 8 | (uint32_t)d[2] << 16 | (uint32_t)d[3] << 24;
    last_rx_h++;
    double ref_d;
    uint64_t ref = hal_ticks_both(&ref_d);
    hal_trace(bus, 'R', id, dlc, d, (uint32_t)(uint64_t)(hal_ts_to_s(ts16, ref) * (double)BOARD_TICK_HZ));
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
    double now = ref_d * (1.0 / (double)BOARD_TICK_HZ);
    uint32_t t0 = DWT->CYCCNT;
    fw_can_rx(&g_app.core, now, leg, d, dlc, frame_end(ref, ref_d, ts16, (uint16_t)id, dlc, d));
    hal_pump();
    load_note(t0, 1);
}

void hal_core_tx_done(int bus, uint16_t ts16, const fw_frame *sent) {
    double ref_d;
    uint64_t ref = hal_ticks_both(&ref_d);
    hal_trace(bus, 'T', sent->id, sent->dlc, sent->d, (uint32_t)(uint64_t)(hal_ts_to_s(ts16, ref) * (double)BOARD_TICK_HZ));
    fw_tx_done(&g_app.core, bus, frame_end(ref, ref_d, ts16, sent->id, sent->dlc, sent->d));
    /* (no pump: a frame's end only moves the bus's free time, which no wake depends on; 2300 a second) */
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
#ifdef HAL_TRACE
static const char TRC_WORD[] = "TRC!\n";
#endif
#ifdef HAL_PROF
/* the watchdog's drills (bench: env drg_st10_prof only, with the drives off): HNG! spins in the interrupt (the dog must reset the chip in ~50 ms),
 * STV<n>! starves the main loop n * 100 ms with the interrupts running (under BOARD_STARVE_MS no reset, over it a reset) */
static const char HNG_WORD[] = "HNG!\n";
static volatile uint32_t starve_req_ms;
#endif
#ifdef HAL_PRF
static const char PRF_WORD[] = "PRF!\n";
void prof_dump(void);
void prof_step(void);
#endif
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
#ifdef HAL_TRACE
    static size_t trc;
#endif
#ifdef HAL_PRF
    static size_t prf;
#endif
#ifdef HAL_PROF
    static size_t hng;
#endif
    for (size_t i = 0; i < n; i++) {
#ifdef HAL_TRACE
        trc = p[i] == (uint8_t)TRC_WORD[trc] ? trc + 1 : (p[i] == (uint8_t)TRC_WORD[0] ? 1 : 0);
        if (trc == sizeof TRC_WORD - 1) {
            trc = 0;
            hal_trace_dump_start();
        }
#endif
#ifdef HAL_PRF
        prf = p[i] == (uint8_t)PRF_WORD[prf] ? prf + 1 : (p[i] == (uint8_t)PRF_WORD[0] ? 1 : 0);
        if (prf == sizeof PRF_WORD - 1) {
            prf = 0;
            prof_dump();
        }
#endif
#ifdef HAL_PROF
        hng = p[i] == (uint8_t)HNG_WORD[hng] ? hng + 1 : (p[i] == (uint8_t)HNG_WORD[0] ? 1 : 0);
        if (hng == sizeof HNG_WORD - 1) for (;;) { }
        if (p[i] == 'H' && i + 3 < n && p[i + 1] == 'N' && p[i + 2] == 'G' && p[i + 3] >= '1' && p[i + 3] <= '9') { /* HNG<n>: the interrupt is busy n * 10 ms, then goes on */
            uint32_t c0 = DWT->CYCCNT, ms = (uint32_t)(p[i + 3] - 0x30) * 10U;
            while ((DWT->CYCCNT - c0) < ms * (BOARD_SYSCLK_HZ / 1000U)) { }
        }
        if (p[i] == 'S' && i + 3 < n && p[i + 1] == 'T' && p[i + 2] == 'V' && p[i + 3] >= '1' && p[i + 3] <= '9') starve_req_ms = (uint32_t)(p[i + 3] - '0') * 100U;
#endif
        lat = p[i] == (uint8_t)LOG_WORD[lat] ? lat + 1 : (p[i] == (uint8_t)LOG_WORD[0] ? 1 : 0);
        if (lat == sizeof LOG_WORD - 1) { /* the console's last lines (S, A, X: TEC, errors, given-up requests) as text on the link */
            static char text[2816];
            lat = 0;
            size_t m = (size_t)snprintf(text, sizeof text, "N %s|reset=%d\nM %s\nP tick n=%lu avg=%lu max=%lu rx n=%lu avg=%lu max=%lu usb n=%lu max=%lu (cycles; 170 MHz) cpu: %lu of %lu ON samples (1 kHz) in an interrupt handler, main loop starved 30 ms or more: %lu times, longest %lu ms, iwdg pr=%lu rlr=%lu\n", boot_note, (int)boot_reset, boot_note2,
                                    (unsigned long)prof_n[0], (unsigned long)(prof_sum[0] / (prof_n[0] ? prof_n[0] : 1)), (unsigned long)prof_max[0],
                                    (unsigned long)prof_n[1], (unsigned long)(prof_sum[1] / (prof_n[1] ? prof_n[1] : 1)), (unsigned long)prof_max[1], (unsigned long)usb_n, (unsigned long)usb_max, (unsigned long)prof_irq, (unsigned long)prof_total, (unsigned long)starve_n, (unsigned long)starve_max, (unsigned long)IWDG->PR, (unsigned long)IWDG->RLR);
            for (int q = 0; q < FW_N && m + 80 < sizeof text; q++) { /* the delivery's health per leg: slots skipped / read slips since boot, the tick fit's restarts, locked now (a drive that is not has its reads carried by its partners' gaps) */
                const fw_leg *lg = &g_app.core.leg[q];
                m += (size_t)snprintf(text + m, sizeof text - m, "L %d skips=%ld slips=%ld epoch=%lu locked=%d stalls=%ld worst=%.1f wait=%.1f rt=%.1f asks=%ld ms restart=%ld unlocked=%ld unl_ticks=%ld/%ld old=%ld,%ld,%ld,%ld,%ld,%ld,%ld,%ld ref=%ld,%ld,%ld,%ld tick n=%lu err_us<10,20,50,100,200,more=%lu,%lu,%lu,%lu,%lu,%lu\n", q, (long)lg->skips, (long)lg->slips, (unsigned long)lg->tick.epoch, isfinite(lg->slot_t), (long)lg->st_n, lg->st_gap * 1e3, lg->st_wait * 1e3, lg->st_rt * 1e3, (long)lg->st_asks, (long)lg->st_ep, (long)lg->st_unl, (long)lg->unl_ticks, (long)lg->on_ticks, (long)lg->old_n[0], (long)lg->old_n[1], (long)lg->old_n[2], (long)lg->old_n[3], (long)lg->old_n[4], (long)lg->old_n[5], (long)lg->old_n[6], (long)lg->old_n[7], (long)lg->old_n[8], (long)lg->old_n[9], (long)lg->old_n[10], (long)lg->old_n[11], (unsigned long)lg->tick.st_n, (unsigned long)lg->tick.st_h[0], (unsigned long)lg->tick.st_h[1], (unsigned long)lg->tick.st_h[2], (unsigned long)lg->tick.st_h[3], (unsigned long)lg->tick.st_h[4], (unsigned long)lg->tick.st_h[5]);
            }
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
#ifdef HAL_TRACE
    uint32_t c0 = DWT->CYCCNT;
    uint8_t e[3] = {0, 0, 1}; /* a USB packet in: 'E' on bus 2, id = its bytes, d2 1 at its start, 2 at its end with d0..1 = the cycles / 64 */
    hal_trace(2, 'E', (uint32_t)n, 3, e, (uint32_t)(uint64_t)(hal_now() * (double)BOARD_TICK_HZ));
#endif
    uint32_t u0 = DWT->CYCCNT;
    dfu_watch(p, n);
    fw_app_rx(&g_app, hal_now(), p, n);
    hal_pump();
    usb_n++;
    if (DWT->CYCCNT - u0 > usb_max) usb_max = DWT->CYCCNT - u0;
#ifdef HAL_TRACE
    uint32_t cy = (DWT->CYCCNT - c0) >> 6;
    e[0] = (uint8_t)(cy >> 8);
    e[1] = (uint8_t)cy;
    e[2] = 2;
    hal_trace(2, 'E', (uint32_t)n, 3, e, (uint32_t)(uint64_t)(hal_now() * (double)BOARD_TICK_HZ));
#endif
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
    /* The HAL's write of the prescaler did not stick on this part: the register read back 6 (/256, a 400 ms dog) for the 3 (/32, 50 ms) it was given
     * (bench 2026-11-25: an interrupt held 300 ms was survived, 400 ms was not). Written again with the key, it holds: so it is checked and written
     * until it reads back (LOG! says pr and rlr: 3 and 50) */
    for (int tries = 0; tries < 5 && IWDG->PR != hiwdg.Init.Prescaler; tries++) {
        IWDG->KR = 0x5555U;
        IWDG->PR = hiwdg.Init.Prescaler;
        uint32_t t0 = DWT->CYCCNT;
        while ((IWDG->SR & 7U) && (DWT->CYCCNT - t0) < BOARD_SYSCLK_HZ / 20U) { } /* (the LSI domain takes a few of its 32 kHz cycles) */
        IWDG->KR = 0xAAAAU;
    }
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
    fw_app_port io = {NULL, hal_can_tx, hal_usb_write, hal_console, hal_can_ec};
    hal_uart_init(); /* before the core: its first line (why the chip reset) goes to a console that is up */
    fw_app_init(&g_app, &cfg, &io, reset, hal_now());
    hal_trace_boot(TAMP->BKP14R == STALL_MARK || TAMP->BKP1R == CRASH_MARK);
    crash_report();
    hal_can_init();
    hal_usb_init();
    watchdog_init();
    __disable_irq(); /* the one pump from thread level: hal_ticks() is not re-entrant, the timer interrupt is live by now */
    hal_pump();
    __enable_irq();

    uint32_t seen = 0;
    for (;;) {
        if (heartbeat != seen) { /* the timer interrupt has run since (the watchdog is fed by SysTick, systick_c) */
            seen = heartbeat;
            if ((seen & 0x3FU) == 0) { /* ~12 Hz: the LED blinks; steady when the machine is in fault */
                if (g_app.core.state == FW_FAULT) HAL_GPIO_WritePin(BOARD_LED_PORT, BOARD_LED_PIN, GPIO_PIN_SET);
                else HAL_GPIO_TogglePin(BOARD_LED_PORT, BOARD_LED_PIN);
            }
        }
        hal_trace_step();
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
        main_turns++;
        __WFI();
    }
}

/* A stall's place: the main loop counts its turns (SysTick wakes it every ms even when idle); SysTick, raised above everything, sees a
 * count that stood 30 ms and keeps where it interrupted (pc, lr, the active IRQ bits) in the backup registers. If the main loop comes back
 * the note is dropped and counted (LOG!); if it stays away BOARD_STARVE_MS the dog is no longer fed, the chip resets, and the next boot's
 * note says where the stall was. SysTick is also what feeds the dog (while the core's timer event runs: systick_c). */
#ifdef HAL_PRF
/* a statistical profile of the ON state (bench diagnosis): the pc SysTick interrupts, 1 kHz, in 16-byte bins of the RAM image and 32-byte bins of the flash one; `PRF!` over the link prints the non-empty bins */
static uint16_t prof_ram[2048], prof_fl[2400];
/* (pc bin, lr bin) pairs, sparse: a soft-double routine's caller is its lr, so "which code is paying for the arithmetic" is read from here */
static struct { uint32_t key; uint16_t n; } prof_pair[4096];
static uint32_t prof_id(uint32_t a) { /* a code address as one 16-bit bin id: RAM image in 16 B bins (0..2047), flash image in 32 B bins (2048..) */
    if (a - 0x20000000U < 2048U * 16U) return (a - 0x20000000U) >> 4;
    if (a - 0x08000000U < 2400U * 32U) return 2048U + ((a - 0x08000000U) >> 5);
    return 0xFFFFU;
}
static bool prof_ret(uint32_t v) { /* v is the address after a call instruction (bl, or blx register) of the code image? */
    if (!(v & 1U)) return false;
    uint32_t a = v - 1U;
    if (!(a - 0x20000004U < 0x7690U || a - 0x08000004U < 0x11900U)) return false;
    uint16_t h2 = *(const uint16_t *)(a - 2U), h1 = *(const uint16_t *)(a - 4U);
    return ((h1 & 0xF800U) == 0xF000U && (h2 & 0xD000U) == 0xD000U) || (h2 & 0xFF87U) == 0x4780U;
}
static uint32_t prof_addr(uint32_t id) { return id < 2048U ? 0x20000000U + id * 16U : 0x08000000U + (id - 2048U) * 32U; }
#endif
void systick_c(const uint32_t *sp, uint32_t exc) {
    static uint32_t seen, still, beat;
    if (heartbeat != beat) { /* the core's timer event has run since the last ms: the dog is fed, unless the main loop has gone BOARD_STARVE_MS without a turn (else the chip
                              * resets in BOARD_IWDG_MS, and the drives' own 0x98 stops them: controller-g474 §6). A main loop that is only slow (the interrupts, at
                              * ~90 % load, left it 30 ms once in a hundred runs) is no reason to reset the machine mid-move: the load note is */
        beat = heartbeat;
        if (still < BOARD_STARVE_MS) __HAL_IWDG_RELOAD_COUNTER(&hiwdg);
    }
    if (g_app.core.state == FW_ON) {
        prof_total++;
        if ((NVIC->IABR[0] | NVIC->IABR[1] | NVIC->IABR[2]) != 0U) prof_irq++;
#ifdef HAL_PRF
        uint32_t pc = sp[6];
        if (pc - 0x20000000U < sizeof prof_ram / sizeof prof_ram[0] * 16U) prof_ram[(pc - 0x20000000U) >> 4]++;
        else if (pc - 0x08000000U < sizeof prof_fl / sizeof prof_fl[0] * 32U) prof_fl[(pc - 0x08000000U) >> 5]++;
        uint32_t who = sp[5]; /* the caller: lr, or, where the routine used lr as a scratch register (libgcc's soft doubles do), the first return address on the stack it interrupted */
        if (!prof_ret(who)) {
            const uint32_t *u = sp + ((exc & 0x10U) ? 8 : 26) + ((sp[7] >> 9) & 1U);
            who = 0;
            for (int k = 0; k < 16; k++)
                if (prof_ret(u[k])) {
                    who = u[k];
                    break;
                }
        }
        uint32_t key = prof_id(pc) << 16 | prof_id(who);
        for (unsigned h = (key * 2654435761U) >> 20, k = 0; k < 32U; k++, h = (h + 1U) & 4095U) {
            if (prof_pair[h].n == 0U) prof_pair[h].key = key;
            if (prof_pair[h].key == key) {
                prof_pair[h].n++;
                break;
            }
        }
#endif
    }
    if (!main_turns) return; /* the boot (flash waits, the watchdog start) is not a stall */
    if (main_turns != seen) {
        seen = main_turns;
        if (still >= 30U) { /* it came back: not a stall that the next boot should report */
            starve_n++;
            if (still > starve_max) starve_max = still;
            TAMP->BKP14R = 0;
        }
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
        hal_trace_freeze(); /* (the recorder's ring then holds the run up to here) */
    }
}

#ifdef HAL_PRF
static bool prf_on;
static unsigned prf_i;
void prof_dump(void) { prf_on = true; prf_i = 0; }
/* thread level, a few lines a turn (the link's queue drains on interrupts): "R <addr> <count>" / "F <addr> <count>" per non-empty bin, then "PRF <samples> <of them in an interrupt>" */
void prof_step(void) {
    if (!prf_on) return;
    const unsigned nr = sizeof prof_ram / sizeof prof_ram[0], nf = sizeof prof_fl / sizeof prof_fl[0];
    const unsigned np = sizeof prof_pair / sizeof prof_pair[0];
    for (int budget = 24; budget > 0 && prf_i < nr + nf + np + 1; budget--) {
        char line[40];
        int m = 0;
        if (prf_i < nr) {
            if (prof_ram[prf_i]) m = snprintf(line, sizeof line, "R %08x %u\n", 0x20000000U + prf_i * 16U, (unsigned)prof_ram[prf_i]);
        } else if (prf_i < nr + nf) {
            unsigned k = prf_i - nr;
            if (prof_fl[k]) m = snprintf(line, sizeof line, "F %08x %u\n", 0x08000000U + k * 32U, (unsigned)prof_fl[k]);
        } else if (prf_i < nr + nf + np) {
            unsigned k = prf_i - nr - nf;
            if (prof_pair[k].n) m = snprintf(line, sizeof line, "Q %08x %08x %u\n", (unsigned)prof_addr(prof_pair[k].key >> 16), (unsigned)prof_addr(prof_pair[k].key & 0xFFFFU), (unsigned)prof_pair[k].n);
        } else {
            m = snprintf(line, sizeof line, "PRF %u %u\n", (unsigned)prof_total, (unsigned)prof_irq);
        }
        if (m) {
            __disable_irq();
            bool room = hal_usb_space() > 256U;
            if (room) hal_usb_write(NULL, (const uint8_t *)line, (size_t)m, false);
            __enable_irq();
            if (!room) return;
        }
        prf_i++;
    }
    if (prf_i >= nr + nf + np + 1) prf_on = false;
}
#endif

__attribute__((naked)) void SysTick_Handler(void) {
    __asm volatile("tst lr, #4\n ite eq\n mrseq r0, msp\n mrsne r0, psp\n push {r0, lr}\n bl HAL_IncTick\n pop {r0, lr}\n"
                   "mov r1, lr\n push {r4, lr}\n bl systick_c\n pop {r4, pc}\n");
}

/* A crash leaves its place in the backup registers (BKP1R marker, 2 pc, 3 lr, 4 CFSR, 5 BFAR) for the next boot's console
 * ("E hardfault ..."), then waits for the watchdog: a reset with no such line is a hang, not a fault. */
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
