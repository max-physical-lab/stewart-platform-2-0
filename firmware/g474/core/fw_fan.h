/* The cooling fan's logic (docs/hardware/controller-g474.md §7), plain C: a level 0-FW_FAN_LEVEL_MAX of its measured run window (machine.h FW_FAN_*) is a duty
 * per mille of the 25 kHz PWM period, and a start from off to a duty the fan cannot start at runs a one-second kick first. The port owns the pin and the timer
 * (fw_app_port.fan_pwm, firmware/g474/src/hal_pwm.c); this is the one place the window and the kick are written, so the emulator (which runs this core) has them too. */
#ifndef FW_FAN_H
#define FW_FAN_H
#include <stdbool.h>
#include <stdint.h>

#include "fw_cfg.h"

#define FW_FAN_QUERY 0xFFFFU /* the wire's level that only asks (fw_wire.h FAN) */

typedef struct {
    uint16_t level;    /* the target as asked, per mille of the window */
    bool kick;         /* the start-up kick is running */
    double kick_until; /* the core's clock when it ends (valid while kick) */
} fw_fan;

typedef struct { /* what the board answers: FANST and HEALTH's fan tail (fw_wire.h) */
    uint16_t level, pm, duty; /* the level asked; its duty per mille of the period; the duty on the pin now (the kick's while it runs) */
    uint8_t kick;
} fw_fan_state;

unsigned fw_fan_pm(unsigned level);                     /* the duty per mille a level is: 0 off, else FW_FAN_PM_LO..FW_FAN_PM_HI */
unsigned fw_fan_duty(fw_fan *f, double now);            /* the duty on the pin at `now`: the kick's while it runs, else the target; ends a finished kick */
bool fw_fan_set(fw_fan *f, unsigned level, double now); /* false: a level above FW_FAN_LEVEL_MAX, nothing changed */
fw_fan_state fw_fan_get(fw_fan *f, double now);
#endif
