/* The drive heartbeat (#412): the G474 is the layer next to the drives, so it is the one that notices a drive coming back (a CANopen node's heartbeat).
 * A leg with no crank angle (qok 0: its boot failed, its drive went silent, it was found running) whose drive is heard from is `back`. A leg that is
 * booted is read by the read slots all the time (a reply is the evidence); one whose boot failed (no origin: no read slot reaches it, fw_slots.c
 * boot_filter) is, while the machine is off or in fault, asked its version (0x40, a read the boot already uses) once FW_PING_PERIOD after the last
 * frame heard from it, staggered by leg. The ping is its own kind
 * (RQ_PING), outside the read machinery: an unanswered one is no miss and no fault (the machine is already off or faulted; a fault here would turn
 * "off" into "fault"), and nothing is retried faster. A drive heard from within FW_BACK_WINDOW is `back` (fw_status_t.back, STATUS flags): the host
 * acts on that report (release what came up enabled, POWER reboot the leg: host/served/realreprobe.py) and asks nothing by itself. A leg whose
 * reboot is under way is not reported (its boot is the recovery); once it has its crank angle it is not pinged. The unhardened core, which
 * the Python model's goldens pin, has none of it. */
#include "fw_core.h"

static bool silent(const fw_t *f, int i) { /* no crank angle and no boot of its own under way, in a state a reboot is allowed in */
    unsigned bit = 1u << i;
    return f->cfg.hardened && !f->unpowered && (f->state == FW_OFF || f->state == FW_FAULT) && !(f->qok_mask & bit) && !(f->reboot_mask & bit); /* (unpowered: the switch is off, nobody is there to ask) */
}

/* the legs' pings on a grid a sixth of a period apart, whenever each became silent: the first grid time of leg i at or after t */
static double grid(int i, double t) {
    double phase = i * FW_PING_PERIOD / FW_N;
    return phase + FW_PING_PERIOD * ceil((t - phase) / FW_PING_PERIOD);
}

void fw_ping(fw_t *f) {
    for (int i = 0; i < FW_N; i++) {
        fw_leg *l = &f->leg[i];
        if (!silent(f, i) || f->booted_mask >> i & 1) {
            l->ping_next = NAN; /* (not scheduled: when it is silent again its first ping waits for its grid time) */
            continue;
        }
        if (isnan(l->ping_next)) l->ping_next = grid(i, f->now);
        if (f->now < l->ping_next || !isnan(l->asked) || f->now < l->quiet) continue;
        if (f->now - l->heard < FW_PING_PERIOD) { /* heard lately (a boot reply): it is there, asked again when that is a period old */
            l->ping_next = l->heard + FW_PING_PERIOD;
            continue;
        }
        fw_frame fr;
        can42d_cmd(&fr, f->addr[i], 0x40);
        while (l->ping_next <= f->now) l->ping_next += FW_PING_PERIOD; /* (also when it could not go: the bus is recovering, or its FIFO is full) */
        if (!fw_request_frame(f, i, RQ_PING, &fr, 0x40, 6)) l->retry = false; /* (a ping is not a read slot's retry: the timer must not ask a position instead) */
    }
}

void fw_ping_given_up(fw_t *f, int leg) {
    fw_leg *l = &f->leg[leg];
    l->asked = NAN;
    l->read_slot = l->rw0 = l->rw1 = INFINITY;
    l->asks++; /* (the request is consumed, as for a read given up on) */
}

unsigned fw_back(const fw_t *f, double now) {
    unsigned back = 0;
    for (int i = 0; i < FW_N; i++)
        if (silent(f, i) && now - f->leg[i].heard <= FW_BACK_WINDOW) back |= 1u << i;
    return back;
}
