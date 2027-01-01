/* The motor supply's switch (the 24 V to the drives, through the MOSFET on PE4: board.h BOARD_MPWR_*), plain C: the one place its rules are, so the
 * emulator (which runs this core) has them too. The port drives the pin when the state changes (fw_app_port.mpwr_set; firmware/g474/src/hal_mpwr.c).
 * Boot: OFF (the safe default; the host switches it on explicitly). OFF is accepted in every state; ON is accepted when it is off and the off-dwell
 * (FW_MPWR_DWELL_S, machine.h) has passed since it went off (or since the boot); ON when it is on is idempotent. The fault a switch-off makes is the
 * fw_app's (fw_run.c fw_drives_silent), not this file's. */
#ifndef FW_MPWR_H
#define FW_MPWR_H
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "fw_cfg.h"

#define FW_MPWR_OFF 0U
#define FW_MPWR_ON 1U
#define FW_MPWR_QUERY 0xFFU /* the wire's level that only asks (fw_wire.h MPWR) */

typedef struct {
    bool on;      /* the supply is switched on (the pin's level is the port's, fw_app_port.mpwr_set) */
    double since; /* the core's clock when it last changed; at the boot, when the core came up (the gate was low by then) */
} fw_mpwr;

typedef struct { /* what the board answers: MPWRST and HEALTH's motor tail (fw_wire.h) */
    uint8_t on;
    uint32_t ms;       /* ms since it last changed (saturated) */
    uint16_t dwell_ms; /* ms of the off-dwell left before it may go on (0 while on, or once passed; saturated) */
} fw_mpwr_state;

void fw_mpwr_init(fw_mpwr *m, double now);
/* a level: FW_MPWR_OFF, FW_MPWR_ON, or FW_MPWR_QUERY (no change). false: refused, nothing changed, `why` says it (a level that is none of these, or ON within the dwell) */
bool fw_mpwr_set(fw_mpwr *m, unsigned level, double now, char *why, size_t n);
fw_mpwr_state fw_mpwr_get(const fw_mpwr *m, double now);
#endif
