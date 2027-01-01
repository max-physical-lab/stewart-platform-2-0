/* What the application's units share (main.c, hal_core.c, usb_link.c, hal_stall.c, hal_prof.c): the core's instance, the main loop's
 * counters, the load and stall statistics the console and the backup registers report. Nothing else includes it. */
#ifndef APP_PRIV_H
#define APP_PRIV_H
#include "fw_diag.h"
#include "hal_port.h"

#define STALL_MARK 0x57A11ED5U
#define CRASH_MARK 0xC4A5C4A5U
#if defined(HAL_TRACE) || defined(HAL_PROF)
#define HAL_PRF 1 /* the PC histogram (PRF!): in the trace env, and alone in drg_st10_prof (the production code, no recorder) */
#endif

extern fw_app g_app;                           /* main.c */
extern volatile uint32_t heartbeat, main_turns; /* main.c: the core's tick events / the main loop's turns */
extern fw_reset boot_reset;                    /* main.c: why the chip reset */

/* hal_core.c: CPU load of the core's handlers ([0] the tick event, [1] a CAN rx: count, cycles, worst) and the last CAN frames taken */
extern uint32_t prof_n[2], prof_max[2];
extern uint64_t prof_sum[2];
extern uint32_t last_rx[3][2];
extern unsigned last_rx_h;

/* hal_stall.c: the watchdog, the stall note, the crash note */
extern uint32_t prof_total, prof_irq, starve_n, starve_max;
extern char boot_note[256], boot_note2[400];
void watchdog_init(void);
void crash_report(void);

/* hal_uart.c: the console history ring (the lines the console said; LOG! dumps it) */
const fw_hist *hal_console_ring(void);

/* usb_link.c */
void dfu_if_asked(fw_reset cause);
void dfu_enter(void);                      /* reset into the ROM's USB DFU */
void log_step(void); /* the main loop's turn: the LOG! text goes out a piece at a time */
#ifdef HAL_PROF
extern volatile uint32_t starve_req_ms;
#endif

/* hal_prof.c */
#ifdef HAL_PROF
extern volatile uint32_t wake_tick; /* hal_time.c: the TIM2 count the armed wake is due at */
extern volatile uint32_t wake_arm_at; /* hal_time.c: when that wake was armed, by which path, in which context (#939) */
extern volatile uint8_t wake_arm_due, wake_arm_ipsr;
void prof_wake(double now, uint32_t wake, uint32_t arm_at, unsigned arm_due, unsigned arm_ipsr);
void prof_event_end(void); /* the tick event's end (hal_prof.c: the next skip's prev_end) */
void prof_event(uint32_t late_ticks, uint32_t isr_end, uint32_t isr_cyc, uint32_t isr_k, uint32_t cyc_now, uint32_t dskips);
#endif
#ifdef HAL_PRF
void prof_sample(const uint32_t *sp, uint32_t exc);
void prof_dump(void);
void prof_step(void);
#endif
#endif
