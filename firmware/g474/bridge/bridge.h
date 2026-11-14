/* The bridge's hardware side (bridge_hw.c) for its protocol side (bridge.c). Everything runs in the main loop but
 * hal_core_usb_rx (the USB interrupt). */
#ifndef BRIDGE_H
#define BRIDGE_H
#include <stdbool.h>
#include <stdint.h>

typedef struct {
    uint16_t id;
    uint8_t n, d[8];
} frame;

#define N_BUS 3 /* board.h's BOARD_CAN_LIST */

uint64_t now_us(void); /* TIM2 at 1 MHz, extended to 64 bits */
void hw_init(void);    /* clocks, TIM2, the LED, the three FDCANs, USB */
void led_toggle(void);

int usb_getc(void); /* the next byte from the PC, or -1 */
void out(const char *fmt, ...) __attribute__((format(printf, 1, 2))); /* a line to the PC */
void hex(char *s, const uint8_t *d, uint8_t n);
void u64s(char *s, uint64_t v); /* decimal */

bool transmit(const frame *f); /* on every bus not in bus-off; false: none was up (an E line said so) */
bool transmit_marked(const frame *f);        /* transmit, with a TX event (SOF timestamp) for each copy */
bool can_tx_event(int bus, uint16_t *ts);   /* next SOF timestamp of a marked frame (2 us ticks, 16 bits), or false */
uint32_t can_tx_failures(void);
void can_abort_all(void);
uint32_t can_ecr(int bus);
void can_retransmit(bool on); /* off: a frame that errors is dropped, not repeated (the stream's F5s) */
void stream_service(void);    /* main loop: gives the FDCANs their retransmission back once the stream is over */
bool stream_active(void);
bool can_rx(int bus, frame *f, uint64_t *t_us); /* t_us: the frame's hardware arrival time on the now_us() clock */
void can_watch(void); /* aborts a frame stuck in a TX FIFO */
void can_status(void); /* the S lines */
void can_recover(void); /* bus-off: leave INIT */
void imu_init(void);    /* imu.c: I2C3 + the MPU-9255 */
void imu_poll(void);    /* once per main-loop pass: a sample every 10 ms (M line) */
void pin_scan(void);    /* 'g': which unused pins change or read low (bridge_hw.c) */
void fan_pwm(int pct);         /* the fan test: PWM on PC7, duty 0-100 % */
uint32_t fan_tach_hz(void);   /* the fan test: rising edges on PC6 in 1 s */
void fan_tach_hist(void);     /* the fan test: tach pin level-duration histogram over 2 s */
void imu_scan(void);          /* 'i': which I2C addresses answer on the IMU bus */
void fan_response(int pin_no); /* 'x6' / 'x7': hold a fan line low 4 s, release, count PC6 changes */
void fan_pullcheck(void);     /* 'd': pull-down / pull-up read of PC6 and PC7 (the fan's own pull-ups) */
void pin_pullup_search(void); /* 'p': unused pins that read high with our pull-down (a pull-up on the far side) */
void stream_arm(const char *p);  /* stream.c: the board-timed F5 stream (A/B/G/Z/Y lines) */
void stream_push(const char *p);
void stream_go(void);
void stream_stop(void);
void stream_report(void);
bool stream_hold(uint64_t now); /* true: a host frame must wait (a stream tick is too close) */
void enter_dfu(void);   /* the ROM's USB DFU (flashing without the BOOT0 jumper); does not return */
#endif
