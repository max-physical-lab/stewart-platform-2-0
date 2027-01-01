#include "fw_cfg.h"
#include "fw_fan.h"

#if FW_FAN /* a machine without it (machine.h) has none of this in its image */

unsigned fw_fan_pm(unsigned level) {
    if (level == 0) return 0;
    return FW_FAN_PM_LO + ((FW_FAN_PM_HI - FW_FAN_PM_LO) * level + FW_FAN_LEVEL_MAX / 2) / FW_FAN_LEVEL_MAX;
}

unsigned fw_fan_duty(fw_fan *f, double now) {
    if (f->kick && now >= f->kick_until) f->kick = false;
    return f->kick ? FW_FAN_KICK_PM : fw_fan_pm(f->level);
}

bool fw_fan_set(fw_fan *f, unsigned level, double now) {
    if (level > FW_FAN_LEVEL_MAX) return false;
    fw_fan_duty(f, now); /* (a finished kick is over before the new target) */
    unsigned pm = fw_fan_pm(level);
    if (fw_fan_pm(f->level) == 0 && pm > 0 && pm < FW_FAN_KICK_PM) {
        f->kick = true;
        f->kick_until = now + FW_FAN_KICK_S;
    }
    if (pm == 0) f->kick = false;
    f->level = (uint16_t)level;
    return true;
}

fw_fan_state fw_fan_get(fw_fan *f, double now) {
    fw_fan_state s;
    s.duty = (uint16_t)fw_fan_duty(f, now);
    s.level = f->level;
    s.pm = (uint16_t)fw_fan_pm(f->level);
    s.kick = f->kick;
    return s;
}
#endif
