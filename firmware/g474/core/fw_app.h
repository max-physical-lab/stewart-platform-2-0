/* The firmware's one object above the core: the USB link (host/link/wire.py) on one side, the core on the other.
 * Still no HAL: the target gives it bytes and time, and takes bytes and frames out (fw_app_port, fw_port). */
#ifndef FW_APP_H
#define FW_APP_H
#include "fw_core.h"
#include "fw_aux.h"
#include "fw_fan.h"
#include "fw_mpwr.h"
#include "fw_wire.h"

typedef enum { FW_RESET_POWER, FW_RESET_PIN, FW_RESET_SOFTWARE, FW_RESET_WATCHDOG, FW_RESET_LOWPOWER } fw_reset;

typedef struct {
    void *ctx;
    bool (*can_tx)(void *ctx, int bus, const fw_frame *f); /* fw_port.can_tx (false: not queued, the TX FIFO is full) */
    /* bytes to the PC. `droppable`: a STATUS, which is stale a tick later: the port may drop it when its transmit
     * buffer is busy (and says so by returning false). A REPLY is not droppable: the port queues it. */
    bool (*usb_write)(void *ctx, const uint8_t *p, size_t n, bool droppable);
    void (*console)(void *ctx, const char *line); /* may be NULL */
    /* the bus' FDCAN error counters (TEC, REC) for a HEALTH frame: the G474 reads its ECR, the simulation its set values */
    void (*can_ec)(void *ctx, int bus, uint8_t *tec, uint8_t *rec);
    /* bytes to the ESP32-C3 on USART3 (fw_aux.h: the 1 Hz `$G474` line, the host's AUX lines): may be NULL (no link here: AUX is refused);
     * false: not taken (its transmit buffer is full), nothing of them sent */
    bool (*aux_write)(void *ctx, const char *p, size_t n);
    /* the cooling fan's PWM duty, per mille of the period (0 = the gate low): called when the duty on the pin changes (a FAN, the start-up kick's end); may be NULL (no fan
     * on this machine: a FAN is still answered) */
    void (*fan_pwm)(void *ctx, int pm);
    /* the motor supply's switch (fw_mpwr.h): the pin's level, called when the state changes (an MPWR); may be NULL (no switch on this machine: an MPWR is still answered) */
    void (*mpwr_set)(void *ctx, bool on);
    /* the lamp's PWM duty, per mille of the period (0 = the gate low): called when a LIGHT sets it; may be NULL (no lamp on this machine: a LIGHT is still answered) */
    void (*light_pwm)(void *ctx, int pm);
} fw_app_port;

typedef struct {
    fw_t core;
    fw_deframer de;
    fw_app_port io;
    uint16_t seq;                         /* STATUS counter (wraps: the host reads a gap as a lost frame) */
    uint16_t ack;                         /* seq of the last POWER/CONFIG processed (STATUS `ack`); `targets` mod 65536 is STATUS `tgt` */
    double last_rx;                       /* when bytes last came: a partial frame older than STALE_RX is a closed session's cut stream */
    uint32_t fw_id;
    uint32_t status_sent, status_dropped, targets, powers, configs, bad_frames;
    uint16_t hseq;                        /* HEALTH counter (its own) */
    uint32_t health_div;                  /* STATUS ticks since the last HEALTH frame */
    uint32_t health_sent;
    uint16_t diag_sent;                   /* the last follow diagnosis the port took (fw_diagrec.n; 0: none) */
    bool diag_stands;                     /* its fault has not been left since: it is sent again (FW_DIAG_AGAIN) */
    uint8_t reset;                        /* fw_reset: why the chip came up, sent in every HEALTH */
    double t_boot;                        /* the core's clock at fw_app_init: HEALTH's up_ms counts from it */
    fw_aux aux;                           /* the ESP32-C3 link's counts (HEALTH aux_*) */
    uint32_t aux_div;                     /* STATUS ticks since the last `$G474` line */
    fw_fan fan;                           /* the cooling fan's level and start-up kick (fw_fan.h) */
    int fan_pin;                          /* the duty per mille last given to the port (the pin starts low: 0) */
    uint16_t light;                       /* the lamp's duty per mille (off at the boot) */
    fw_mpwr mpwr;                         /* the motor supply's switch (fw_mpwr.h): OFF at the boot */
    bool mpwr_pin;                        /* the state last given to the port (the pin starts low: off) */
} fw_app;

#define FW_AUX_TICKS 800 /* STATUS ticks per `$G474` line: 1 Hz (fw_aux.h) */
#define FW_DIAG_AGAIN 10 /* HEALTH frames between two sendings of a standing fault's diagnosis (FDIAG): 1 s */
#define FW_HEALTH_TICKS 80 /* STATUS ticks per HEALTH frame: 10 Hz at the 800 Hz tick (the diagnostic frame, host/link/wire.py HealthMsg) */

/* `reset`: why the chip came up. Console log only: no reset flag says the drives lost their power (NRST and every
 * internal reset leave them running), so whether the machine may be moving is the boot's own 0x3A of each drive
 * (fw_boot.c): a drive found enabled is adopted and the boot ends in fault. */
void fw_app_init(fw_app *a, const fw_cfg_t *cfg, const fw_app_port *io, fw_reset reset, double now);
void fw_app_rx(fw_app *a, double now, const uint8_t *p, size_t n);  /* bytes from the PC */
void fw_app_report(fw_app *a);                                       /* the F5 timer ticked: one STATUS up (fw_port.report) */
void fw_app_aux_rx(fw_app *a, double now, const uint8_t *p, size_t n, uint32_t uart_err); /* bytes from the ESP, and new receive errors */
#endif
