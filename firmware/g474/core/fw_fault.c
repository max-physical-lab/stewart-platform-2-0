/* What the G474 does when a drive fails and when it is done booting (controller-g474 6): the fault, the timed
 * steps' table, the origin zero, the legs by drive state. */
#include <stdio.h>
#include <string.h>

#include "fw_core.h"


/* every drive is done booting (an origin found, or the drive adopted: it was enabled at power-up). Off, unless some drive
 * was enabled: the G474 was reset under a running machine, which may still be moving, so the boot ends in fault, the
 * adopted drives held where they stand (the state stays booting until now: a CONFIG is taken only while booting or off,
 * and the host must be able to send it); their q is relative to that pose, qok 0 */
void fw_boot_finished(fw_t *f) {
    if (f->state != FW_BOOTING) return; /* a fault meanwhile stays one */
    if (!f->adopted_mask) {
        f->state = FW_OFF;
        return;
    }
    char m[FW_FAULT_LEN], l[24];
    fw_legs_str(l, sizeof l, f->adopted_mask);
    snprintf(m, sizeof m, "legs %s: enabled at power-up (0x3A = 1), held where they stand, crank angle unknown (qok 0): Release, then reboot the legs", l);
    f->state = FW_FAULT;
    f->has_fault = false;
    fw_say(f, m);
    f->trip_only = false;
}

/* into fault (`trip`: a stall trip, which clear can undo); during a fault or clearing the cause is added. The legs in `defer` are not held here: a follow fault
 * (#341) leaves its leg its command until the diagnosis reads are in (fw_diag_end, at the latest FW_DIAG_CAP on), so the 0x39 position error says whether the drive lagged,
 * which a hold F5 at its read position first would hide */
static void fail(fw_t *f, const char *why, bool trip, unsigned defer) {
    /* (a leg's boot re-running by itself, reboot_mask, is not ended here: it is reads and settings of one disabled drive, and it ends with its own
     * origin or its own failure, which clears its bit where it happens. Until 12-11 any fault ended every one, so one leg found enabled, or one
     * ambiguous turn, left the legs rebooting beside it without an angle) */
    f->stop_settles = false; /* a new cause after a Stop: the fault stands until a Stop of its own */
    if (f->state == FW_FAULT || f->state == FW_CLEARING) {
        fw_diag_end_all(f, "second fault"); /* a hold still waiting for its diagnosis goes out now */
        fw_say(f, why);
        f->trip_only = f->trip_only && trip;
        f->relapse = true;
        f->follow_mask = 0; /* the fault is no longer only a follow fault */
        return;
    }
    fw_ctl_cancel_enables(f); /* an F3 1 still waiting for its bus is not sent into a fault */
    bool braked = (f->state == FW_STOPPED || f->state == FW_BOOTING) && f->braked; /* an E-stop stands (also one given while booting with a drive running): no hold heartbeat over the F7 */
    if (braked) defer = 0;
    f->follow_mask = defer;
    double command[FW_N];
    unsigned stale = fw_stale_legs(f);
    for (int i = 0; i < FW_N; i++) {
        fw_leg *l = &f->leg[i];
        command[i] = l->target;
        if (!(defer >> i & 1)) continue;
        l->dg_have = 0;
        l->dg_cmd = (f->cfg.sign[i] * l->target / f->cfg.ratio + l->c) * (180.0 / M_PI); /* as it stood at the fault, before any hold */
        l->dg_read = l->q * (180.0 / M_PI);
    }
    f->state = FW_FAULT;
    f->has_fault = false;
    fw_say(f, why);
    f->trip_only = trip;
    f->braked = braked;
    fw_set_target_all(f); /* held where each drive stands (a command that caused the fault is no hold point); a leg that stopped answering keeps the command it has */
    for (int i = 0; i < FW_N; i++) {
        fw_leg *l = &f->leg[i];
        if (!(defer >> i & 1)) continue;
        l->hold_to = l->target; /* the pose its stored read gives, or its command if that read is old: fixed here, whatever its reads do while the diagnosis displaces them */
        l->hold_stale = stale >> i & 1;
        l->target = command[i];
        l->hold_wait = true;
        l->hold_by = f->now + FW_DIAG_CAP;
        fw_at(f, l->hold_by, TS_DIAG, 1u << i, NAN);
    }
    if (!braked) fw_f5_legs(f, FW_ALL_LEGS & ~defer); /* braking (F7): let it finish, an F5 here would end the deceleration */
}

void fw_fail(fw_t *f, const char *why, bool trip) { fail(f, why, trip, 0); }

void fw_fail_defer(fw_t *f, const char *why, int leg) { fail(f, why, false, 1u << leg); }

void fw_at(fw_t *f, double t, int kind, unsigned mask, double until) {
    if (f->ndue == FW_DUE_MAX) { /* never: at most a few steps are pending; a step that is dropped silently is an Enable or Release that never finishes */
        f->reboot_mask = 0; /* (an internal error: nothing goes on by itself) */
        fw_fail(f, "internal: the timed-step table is full", false);
        return;
    }
    f->due[f->ndue++] = (fw_due){t, ++f->dk, kind, mask, until};
}

/* 0x92 at drive i where it stands (its last read): the origin follows the zero */
void fw_zero_here(fw_t *f, int i) {
    fw_leg *l = &f->leg[i];
    l->c = l->q;
    l->epoch++;
    f->unzeroed &= ~(1u << i);
    fw_send_ctl(f, i, 0x92, false);
    l->quiet = f->now + FW_QUIET;
    l->target = 0.0;
}

unsigned fw_stale_legs(const fw_t *f) {
    unsigned m = 0;
    if (!f->cfg.hardened) return 0;
    for (int i = 0; i < FW_N; i++)
        if (!(f->now - f->leg[i].t_read <= FW_READ_FRESH)) m |= 1u << i; /* (NaN: never read) */
    return m;
}

unsigned fw_legs_where(const fw_t *f, int what) { /* what: 0 tripped drives, 1 disabled legs, 2 enabled legs */
    unsigned m = 0;
    for (int i = 0; i < FW_N; i++) {
        const fw_leg *l = &f->leg[i];
        bool b = what == 0 ? l->drive == DV_TRIPPED : what == 1 ? !l->enabled : l->enabled;
        if (b) m |= 1u << i;
    }
    return m;
}

