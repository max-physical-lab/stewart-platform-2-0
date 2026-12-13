/* The chip's events into the core: the tick event (the TIM2 compare), a CAN frame taken / sent / lost, a bus off, and the CPU-load
 * statistics of those handlers. The core (firmware/g474/core/fw_app.c) is plain C and knows nothing of the chip; this hands it time and CAN frames and
 * turns its wake request into the TIM2 compare (hal_pump). Everything that touches g_app runs at one interrupt priority (hal_port.h). */
#include <math.h>
#include <stdio.h>

#include "app_priv.h"
#include "fw_cfg.h" /* FW_CAN_RATE */
#include "fw_log.h"
#include "hal_can.h"
#include "hal_port.h"

static uint32_t stray;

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
uint32_t prof_n[2], prof_max[2];              /* [0] the tick event, [1] a CAN rx: count, worst (live: LOG! prints them) */
uint64_t prof_sum[2];                        /* [0], [1]: the cycles summed, 64-bit (a 32-bit sum wraps after 2^32 cycles) */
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

#ifdef HAL_PROF
static int64_t leg_skips(void) {
    int64_t n = 0;
    for (int i = 0; i < FW_N; i++) n += g_app.core.leg[i].skips;
    return n;
}
#endif

void hal_tick_event(void) {
#ifdef HAL_PROF /* before anything else runs: how late the wake is, and the handler that ended last (hal_can_poll below ends one itself) */
    uint32_t late = TIM2->CNT - wake_tick, e_end = isr_last_end, e_cyc = isr_last_cyc, e_k = isr_last_k, c_now = DWT->CYCCNT, wake = wake_tick; /* (wake: before the receives below re-arm it) */
    uint32_t a_at = wake_arm_at;
    unsigned a_due = wake_arm_due, a_ipsr = wake_arm_ipsr;
    int64_t sk0 = leg_skips();
#endif
    hal_can_poll(); /* what both buses have waiting, before the core decides anything (#755) */
    uint32_t t0 = DWT->CYCCNT;
    heartbeat++;
    double now = hal_now();
#ifdef HAL_PROF
    prof_wake(now, wake, a_at, a_due, a_ipsr);
#endif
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
    hal_aux_drain(now);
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
        { double sd = fw_silence_due(c); if (sd < best) best = sd, why = 11; }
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
#ifdef HAL_PROF
    prof_event(late, e_end, e_cyc, e_k, c_now, (uint32_t)(leg_skips() - sk0));
    prof_event_end();
#endif
    load_note(t0, 0);
    if ((heartbeat & 0x7FU) == 0) load_flush();
}

/* a frame's end: its SOF (the FDCAN timestamp) plus its exact length on the wire, the time of its last bit. The interrupt that reports
 * it can run before that (the intermission after the frame is still on the wire), so the end may lie a few us after `ref` (now):
 * it is returned as it is, and the core's first bit (rx_start) stays the SOF */
static double frame_end(uint64_t ref, double ref_d, uint16_t ts16, uint16_t id, uint8_t dlc, const uint8_t *d) {
    unsigned nb = fw_can_bits(id, dlc, d);
    if (nb >= 256U) nb = 255U; /* (no frame is that long) */
    uint64_t end = hal_ts_to_ticks(ts16, ref) + (uint64_t)nb * (BOARD_TICK_HZ / (uint32_t)FW_CAN_RATE); /* the bit time is a whole number of ticks (2 us = 20): integers, one conversion */
    int64_t ahead = (int64_t)(end - ref); /* signed: negative for a frame that ended before ref (the counts differ by far less than 2^63) */
    return (ref_d + (double)ahead) * (1.0 / (double)BOARD_TICK_HZ);
}

uint32_t last_rx[3][2];
unsigned last_rx_h;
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
