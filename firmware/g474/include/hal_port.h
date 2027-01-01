/* The HAL port's internal interfaces: what each src/hal_*.c gives the others. The core (core/) never includes this.
 * Concurrency: every interrupt that touches the core runs at one NVIC priority (HAL_PRIO_CORE), so they never
 * preempt each other and the core needs no locks; the main loop touches nothing but the watchdog. */
#ifndef HAL_PORT_H
#define HAL_PORT_H
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "board.h"
#include "hal_isr.h"
#include "fw_app.h"
#include "fw_canbits.h"
#include "stm32g4xx_hal.h"

#define HAL_PRIO_CORE 1U     /* TIM2 wake, the FDCANs, USB, the console UART */
#define HAL_PRIO_AUX 0U      /* the ESP link's USART3 (hal_aux.c): above the core, it only fills a ring the core drains */

/* time (hal_time.c): TIM2 counts BOARD_TICK_HZ, extended to 64 bits; call from core-level interrupts only */
void hal_time_init(void);
uint64_t hal_ticks(void);
double hal_now(void);
uint64_t hal_ticks_both(double *d); /* one read: the ticks, and the same as a double */
double hal_ticks_d(uint32_t *lo); /* the tick count as a double (cheaper than a 64-bit conversion), and its low word */
double hal_ts_to_s(uint16_t ts16, uint64_t ref_ticks);        /* a 16-bit FDCAN timestamp (TIM3) -> G474 seconds, event younger than 6 ms */
uint64_t hal_ts_to_ticks(uint16_t ts16, uint64_t ref_ticks); /* the same in timer ticks */
void hal_wake_arm(double t);                           /* the TIM2 compare: hal_tick_event() runs at t */

/* what the core needs from the chip, and the chip's events into the core (main.c) */
void hal_clock_init(void);
fw_reset hal_reset_cause(void);
#ifdef HAL_BOOT_DRILL
extern uint32_t hal_drill_csr; /* RCC->CSR as it was before hal_reset_cause cleared the flags (the drill's own escape, firmware/g474/core/fw_bootdrill.h) */
#endif
void hal_pump(void);                                   /* re-arm the wake for the core's next due time */
void hal_tick_event(void);                             /* the wake fired */
void hal_core_can_rx(int bus, uint32_t id, const uint8_t *d, uint8_t dlc, uint16_t ts16);
void hal_core_tx_done(int bus, uint16_t ts16, const fw_frame *sent); /* the frame that just left, with its SOF timestamp */
void hal_core_bus_off(int bus);
void hal_core_tx_cancelled(int bus);
void hal_core_tx_lost(int bus, const fw_frame *lost); /* a frame queued on the bus is gone (bus-off reset, cancelled) */
int hal_outstanding(int bus);                          /* requests unanswered on the bus (the console's A line) */
void hal_core_usb_rx(const uint8_t *p, size_t n);

/* CAN (hal_can.c, hal_can_irq.c) */
void hal_can_init(void);
bool hal_can_tx(void *ctx, int bus, const fw_frame *fr); /* false: the frame is not queued (FIFO full) */
void hal_can_ec(void *ctx, int bus, uint8_t *tec, uint8_t *rec); /* the bus' FDCAN error counters (ECR: TEC 0-7, REC 8-14) */
void hal_can_watch(double now);                        /* once a wake: stuck TX frames, the once-a-second S lines */

/* the ESP32-C3 link (hal_aux.c): USART3 bytes into a ring at HAL_PRIO_AUX, into the core on each tick event (hal_aux_drain); lines out through a transmit ring */
void hal_aux_init(void);
void hal_aux_drain(double now); /* core level: the bytes and errors since the last drain into fw_app_aux_rx */
bool hal_aux_write(void *ctx, const char *p, size_t n); /* fw_app_port.aux_write: into a 512-byte transmit ring, false when it has no room */

/* the cooling fan and the lamp (hal_pwm.c): each gate low first, then PWM (TIM8 CH2, TIM20 CH2); the core gives each its duty per mille (fw_app_port.fan_pwm, .light_pwm) */
void hal_fan_init(void);
void hal_fan_pwm(void *ctx, int pm);
void hal_light_init(void);
void hal_light_pwm(void *ctx, int pm);

/* the interrupt cost of FDCAN1, FDCAN2 and USB (hal_isr.h; defined in hal_stall.c): a handler brackets its body with ISR_ENTER / ISR_LEAVE */
extern isr_stat isr_st[ISR_N];
#define ISR_ENTER() uint32_t isr_t0_ = DWT->CYCCNT
#ifdef HAL_PROF /* the profile image also keeps which handler ended last, when, and how long it ran: hal_prof.c prof_event says which one delayed a tick event */
extern volatile uint32_t isr_last_end, isr_last_cyc, isr_last_k;
static inline void isr_leave_(int k, uint32_t t0) {
    uint32_t c = DWT->CYCCNT - t0;
    isr_add(&isr_st[k], c);
    isr_last_end = DWT->CYCCNT;
    isr_last_cyc = c;
    isr_last_k = (uint32_t)k;
}
#define ISR_LEAVE(k) isr_leave_(k, isr_t0_)
#else
#define ISR_LEAVE(k) isr_add(&isr_st[k], DWT->CYCCNT - isr_t0_)
#endif

/* a boot that cannot go on (hal_halt.c): irq off, the IWDG started and not fed: the chip resets itself in ~0.5 s and boots again (#651); hal_dog_arm is the start alone, for the test */
void hal_dog_arm(void);
void hal_dog_boot(void); /* the 8.2 s dog for the inits, started right after dfu_if_asked (#834); watchdog_init takes it over */
void hal_halt(void) __attribute__((noreturn));

/* the motor supply's switch (hal_mpwr.c): hal_mpwr_init is the first thing main() does (the gate low before anything else runs); the core gives the state through hal_mpwr_set */
void hal_mpwr_init(void);
void hal_mpwr_set(void *ctx, bool on);

/* USB (usb_cdc.c, usb_conf.c, usb_desc.c) */
void hal_usb_init(void);
bool hal_usb_up(void); /* a host has configured the device */
bool hal_usb_write(void *ctx, const uint8_t *p, size_t n, bool droppable);
size_t hal_usb_space(void); /* bytes the link's queue takes now */
/* the wire's flight recorder (hal_trace.c): bench diagnosis, built only into the env drg_st10_trace (-DHAL_TRACE) */
#ifdef HAL_TRACE
void hal_trace(int bus, char kind, uint32_t id, uint8_t dlc, const uint8_t *d, uint32_t t);
void hal_trace_freeze(void);
void hal_trace_dump_start(void);
void hal_trace_step(void);
void hal_trace_boot(bool keep);
#else
#define hal_trace(...) ((void)0)
#define hal_trace_freeze() ((void)0)
#define hal_trace_dump_start() ((void)0)
#define hal_trace_step() ((void)0)
#define hal_trace_boot(k) ((void)0)
#endif

/* console (hal_uart.c) */
void hal_uart_init(void);
void hal_console(void *ctx, const char *line);      /* a line of the console; said in an interrupt, it is written by the thread */
void hal_console_flush(void);                        /* the thread writes the interrupts' lines queued so far (main loop) */
#endif
