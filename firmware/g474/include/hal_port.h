/* The HAL port's internal interfaces: what each src/hal_*.c gives the others. The core (core/) never includes this.
 * Concurrency: every interrupt that touches the core runs at one NVIC priority (HAL_PRIO_CORE), so they never
 * preempt each other and the core needs no locks; the main loop touches nothing but the watchdog. */
#ifndef HAL_PORT_H
#define HAL_PORT_H
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "board.h"
#include "fw_app.h"
#include "fw_canbits.h"
#include "stm32g4xx_hal.h"

#define HAL_PRIO_CORE 1U     /* TIM2 wake, the FDCANs, USB, the console UART */

/* time (hal_time.c): TIM2 counts BOARD_TICK_HZ, extended to 64 bits; call from core-level interrupts only */
void hal_time_init(void);
uint64_t hal_ticks(void);
double hal_now(void);
double hal_ts_to_s(uint16_t ts16, uint64_t ref_ticks); /* a 16-bit FDCAN timestamp (TIM3) -> G474 seconds, event younger than 6 ms */
void hal_wake_arm(double t);                           /* the TIM2 compare: hal_tick_event() runs at t */

/* what the core needs from the chip, and the chip's events into the core (main.c) */
void hal_clock_init(void);
fw_reset hal_reset_cause(void);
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
void hal_can_watch(double now);                        /* once a wake: stuck TX frames, the once-a-second S lines */

/* USB (usb_cdc.c, usb_conf.c, usb_desc.c) */
void hal_usb_init(void);
bool hal_usb_write(void *ctx, const uint8_t *p, size_t n, bool droppable);

/* console (hal_uart.c) */
void hal_uart_init(void);
void hal_console(void *ctx, const char *line);
#endif
