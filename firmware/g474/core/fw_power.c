/* The G474's power states and what it does when a drive fails: host/fwpower.py (controller-g474 §6).
 *   booting  power-up: configure, find each origin, then off
 *   off      drives disabled, the platform where it fell (reads go on)
 *   enabling 0x92 -> F3 1 -> F5 here, per drive; on once all are enabled
 *   on       the host's crank angles go out as F5 (silent past USB_FAULT: fault, the last targets held)
 *   stopped  F7: every drive braked to rest and holding; the host ignored
 *   fault    something failed: the running drives hold where they were (the heartbeat; after an E-stop no
 *            F5 at all: the F7 stands), the host ignored
 *   clearing 0x3D sent to the tripped drives; stopped once they re-enable and are resynced, else fault again
 * Commands (fw_power): enable, release, stop, clear; a refusal says why in f->err (the Python's ValueError). */
#include <stdio.h>
#include <string.h>

#include "fw_core.h"

static const char *const STATE[] = {"booting", "off", "enabling", "on", "stopped", "fault", "clearing"};
static const char *const ACTION[] = {"enable", "release", "stop", "clear"};
#define ALL ((1u << FW_N) - 1)

void fw_legs_str(char *out, size_t n, unsigned mask) {
    size_t k = 0;
    out[k++] = '[';
    for (int i = 0; i < FW_N && k + 4 < n; i++)
        if (mask >> i & 1) k += (size_t)snprintf(out + k, n - k, k > 1 ? ", %d" : "%d", i);
    snprintf(out + k, n - k, "]");
}

void fw_say(fw_t *f, const char *why) { /* add a cause to the fault, once each (a dead drive's misses refire) */
    if (!f->has_fault) {
        snprintf(f->fault, sizeof f->fault, "%s", why);
        f->has_fault = true;
    } else if (!strstr(f->fault, why)) {
        size_t n = strlen(f->fault);
        snprintf(f->fault + n, sizeof f->fault - n, "; %s", why);
    }
}

/* a power-up that is not a power cycle (watchdog, software, lockup): the drives may still be enabled and moving, so the
 * machine comes up in fault; Release (after the boot has found the origins) disables them, then Enable as usual */
void fw_unsafe_reset(fw_t *f, const char *why) {
    f->state = FW_FAULT;
    f->has_fault = false;
    fw_say(f, why);
    f->trip_only = false;
}

/* into fault (`trip`: a stall trip, which clear can undo); during a fault or clearing the cause is added */
void fw_fail(fw_t *f, const char *why, bool trip, bool hold_target) {
    if (f->state == FW_FAULT || f->state == FW_CLEARING) {
        fw_say(f, why);
        f->trip_only = f->trip_only && trip;
        f->relapse = true;
        return;
    }
    bool braked = f->state == FW_STOPPED && f->braked; /* an E-stop stands: no hold heartbeat over the F7 */
    f->state = FW_FAULT;
    f->has_fault = false;
    fw_say(f, why);
    f->trip_only = trip;
    f->braked = braked;
    if (!hold_target) fw_set_target_all(f); /* the others hold where they are; a silent host: the last targets */
    if (!braked) fw_f5_all(f); /* braking (F7): let it finish, an F5 here would end the deceleration */
}

void fw_at(fw_t *f, double t, int kind, unsigned mask, double until) {
    if (f->ndue == FW_DUE_MAX) return; /* never: at most a few steps are pending */
    f->due[f->ndue++] = (fw_due){t, ++f->dk, kind, mask, until};
}

static void send_ctl(fw_t *f, int i, int code, bool on) {
    fw_frame fr;
    if (code == 0xF3) can42d_f3(&fr, f->addr[i], on);
    else can42d_cmd(&fr, f->addr[i], (uint8_t)code);
    fw_tx(f, i, &fr);
}

/* 0x92 at drive i where it stands (its last read): the origin follows the zero */
void fw_zero_here(fw_t *f, int i) {
    fw_leg *l = &f->leg[i];
    l->c = l->q;
    l->epoch++;
    send_ctl(f, i, 0x92, false);
    l->quiet = f->now + FW_QUIET;
    l->target = 0.0;
}

static bool at_rest(fw_t *f, const char *action) {
    double m = 0.0;
    for (int i = 0; i < FW_N; i++) {
        double a = fabs(f->leg[i].qd);
        if (isnan(a)) { m = NAN; break; }
        if (a > m) m = a;
    }
    if (m > FW_REST) {
        snprintf(f->err, sizeof f->err, "%s: the platform is moving (stop, let it come to rest)", action);
        return false;
    }
    return true;
}

static unsigned legs_where(const fw_t *f, int what) { /* what: 0 tripped drives, 1 disabled legs, 2 enabled legs */
    unsigned m = 0;
    for (int i = 0; i < FW_N; i++) {
        const fw_leg *l = &f->leg[i];
        bool b = what == 0 ? l->drive == DV_TRIPPED : what == 1 ? !l->enabled : l->enabled;
        if (b) m |= 1u << i;
    }
    return m;
}

static bool refuse(fw_t *f, const char *what, unsigned mask, const char *tail) {
    char s[24];
    fw_legs_str(s, sizeof s, mask);
    snprintf(f->err, sizeof f->err, "%s %s %s", what, s, tail);
    return false;
}

bool fw_power(fw_t *f, double now, int action) {
    fw_state s = f->state;
    unsigned tripped = legs_where(f, 0);
    f->now = now;
    f->err[0] = 0;
    if (action == FW_POWER_ENABLE && (s == FW_OFF || s == FW_STOPPED)) {
        if (!at_rest(f, "enable")) return false;
        if (tripped) return refuse(f, "enable: legs", tripped, "are tripped (0x3E): Clear first");
        if (s == FW_OFF) {
            for (int i = 0; i < FW_N; i++) {
                fw_zero_here(f, i);
                send_ctl(f, i, 0xF3, true);
                fw_f5(f, i, 0.0);
                f->leg[i].drive = DV_ON;
            }
            fw_expect(f, ALL);
            f->state = FW_ENABLING;
            fw_at(f, now + FW_SETTLE, TS_ENABLED, 0, NAN);
        } else if (legs_where(f, 2) != ALL) { /* stopped after a clear that never ran the others */
            return refuse(f, "enable: legs", legs_where(f, 1), "are disabled: Release, then Enable");
        } else {
            fw_set_target_all(f); /* resume where it stands */
            f->state = FW_ON;
            f->has_fault = false;
            f->usb_t = now;
            f->braked = false;
            fw_f5_all(f);
        }
    } else if (action == FW_POWER_RELEASE && (s == FW_ON || s == FW_STOPPED || s == FW_FAULT)) {
        if (s != FW_FAULT) {
            if (!at_rest(f, "release")) return false;
        } else if (f->booted_mask != ALL) {
            snprintf(f->err, sizeof f->err, "release: the boot failed, there are no origins: power-cycle the machine");
            return false;
        }
        fw_set_target_all(f); /* F5 where each stands: no lag for F3 0 to refuse (§4) */
        fw_f5_all(f);
        f->state = FW_OFF;
        f->has_fault = false;
        f->braked = false;
        fw_at(f, now + FW_RELEASE_AFTER, TS_RELEASE, 0, NAN);
    } else if (action == FW_POWER_STOP && (s == FW_ON || s == FW_ENABLING || s == FW_FAULT || s == FW_CLEARING)) {
        for (int i = 0; i < FW_N; i++)
            if (f->leg[i].drive == DV_ON) send_ctl(f, i, 0xF7, false);
        if (s == FW_ON || s == FW_ENABLING) f->state = FW_STOPPED;
        f->braked = true;
    } else if (action == FW_POWER_CLEAR && tripped && (s == FW_FAULT || s == FW_OFF)) {
        if (s == FW_FAULT && !f->trip_only) {
            snprintf(f->err, sizeof f->err, "clear: not only stall trips (%s): Release, then Enable", f->fault);
            return false;
        }
        bool running = true;
        for (int i = 0; i < FW_N; i++)
            if (f->leg[i].drive != DV_TRIPPED && f->leg[i].drive != DV_ON) running = false;
        f->clear_to = s == FW_FAULT && running ? FW_STOPPED : FW_OFF;
        f->trip_only = true; /* from off: only these trips are left */
        for (int i = 0; i < FW_N; i++)
            if (tripped >> i & 1) {
                send_ctl(f, i, 0x3D, false);
                f->leg[i].drive = DV_CLEARING;
                f->leg[i].epoch++; /* a read asked before the 0x3D still says tripped */
                f->leg[i].quiet = now + FW_CLEAR_QUIET;
            }
        f->state = FW_CLEARING;
        f->relapse = false;
        fw_at(f, now + FW_CLEAR_WAIT, TS_EXPECT, tripped, NAN); /* past every re-enable (1.28-1.38 s): asked now */
        fw_at(f, now + FW_CLEAR_WAIT, TS_CLEARED, tripped, NAN);
    } else if (action == FW_POWER_CLEAR && (s == FW_FAULT || s == FW_OFF)) {
        snprintf(f->err, sizeof f->err, "clear: no drive is tripped: Release, then Enable");
        return false;
    } else {
        snprintf(f->err, sizeof f->err, "%s: not while %s", ACTION[action], STATE[s]);
        return false;
    }
    return true;
}

static void enabled_step(fw_t *f) {
    if (f->state != FW_ENABLING && f->state != FW_STOPPED) return; /* released or failed meanwhile */
    if (!fw_fresh(f, ALL)) {
        fw_at(f, f->now + FW_RECHECK, TS_ENABLED, 0, NAN);
    } else if (legs_where(f, 2) != ALL) {
        char m[96], l[24];
        fw_legs_str(l, sizeof l, legs_where(f, 1));
        snprintf(m, sizeof m, "enable: legs %s did not take F3 1", l);
        fw_fail(f, m, false, false);
    } else if (f->state == FW_ENABLING) {
        f->state = FW_ON;
        f->usb_t = f->now;
    }
}

static void released(fw_t *f) {
    if (f->state == FW_OFF && !fw_fresh(f, ALL)) {
        fw_at(f, f->now + FW_RECHECK, TS_RELEASED, 0, NAN);
        return;
    }
    unsigned held = legs_where(f, 2);
    if (held && f->state == FW_OFF) {
        char m[96], l[24];
        for (int i = 0; i < FW_N; i++)
            if (held >> i & 1) f->leg[i].drive = DV_ON;
        fw_set_target_all(f);
        fw_legs_str(l, sizeof l, held);
        snprintf(m, sizeof m, "release: legs %s refused F3 0 (still running)", l);
        fw_fail(f, m, false, false);
    }
}

static void cleared(fw_t *f, unsigned which, double until) {
    if (f->state != FW_CLEARING) return;
    if (isnan(until)) until = f->now + FW_CHECK_FOR;
    if (!fw_fresh(f, which) && f->now < until) {
        fw_at(f, f->now + FW_RECHECK, TS_CLEARED, which, until);
        return;
    }
    unsigned unknown = 0, bad = 0;
    for (int i = 0; i < FW_N; i++) {
        if (!(which >> i & 1)) continue;
        if (f->leg[i].k_en <= f->leg[i].since) unknown |= 1u << i; /* silent since: not judged on an old read */
        else if (!f->leg[i].enabled) bad |= 1u << i;
    }
    for (int i = 0; i < FW_N; i++) {
        if (!(which >> i & 1)) continue;
        fw_leg *l = &f->leg[i];
        if (unknown >> i & 1) {
            l->drive = DV_OFF; /* not driven (no 0x92 on an old read); re-enabled, it holds where it is */
        } else if (bad >> i & 1) {
            l->drive = l->tripped ? DV_TRIPPED : DV_OFF;
        } else if (f->clear_to == FW_OFF) { /* re-enabled by the 0x3D: disabled again, at rest in place */
            send_ctl(f, i, 0xF3, false);
            fw_expect(f, 1u << i);
            l->drive = DV_OFF;
        } else {
            fw_zero_here(f, i); /* resync: the lag it dropped shifted the coordinates (servo42d-model §5) */
            fw_f5(f, i, 0.0);
            l->drive = DV_ON;
        }
    }
    if (bad || unknown || f->relapse) {
        char m[96], l[24];
        if (bad) {
            fw_legs_str(l, sizeof l, bad);
            snprintf(m, sizeof m, "legs %s: did not re-enable after 0x3D", l);
            fw_say(f, m);
        }
        if (unknown) {
            fw_legs_str(l, sizeof l, unknown);
            snprintf(m, sizeof m, "legs %s: no 0x3A after 0x3D", l);
            fw_say(f, m);
        }
        f->trip_only = f->trip_only && !(bad || unknown);
        f->state = FW_FAULT; /* a Stop meanwhile (braked) stands */
        return;
    }
    f->state = f->clear_to;
    f->has_fault = false;
    if (f->clear_to == FW_OFF) { /* every drive left running disabled too, the F3 0s checked like a release's */
        f->braked = false;
        for (int i = 0; i < FW_N; i++)
            if (f->leg[i].drive == DV_ON) {
                send_ctl(f, i, 0xF3, false);
                fw_expect(f, 1u << i);
                f->leg[i].drive = DV_OFF;
            }
        fw_at(f, f->now + FW_SETTLE, TS_RELEASED, 0, NAN);
    }
}

void fw_due_run(fw_t *f, const fw_due *d) {
    switch (d->kind) {
    case TS_ENABLED: enabled_step(f); break;
    case TS_RELEASE:
        if (f->state != FW_OFF) break;
        for (int i = 0; i < FW_N; i++) {
            send_ctl(f, i, 0xF3, false);
            if (f->leg[i].drive != DV_TRIPPED) f->leg[i].drive = DV_OFF; /* Enable waits for a clear of those */
        }
        fw_expect(f, ALL);
        fw_at(f, f->now + FW_SETTLE, TS_RELEASED, 0, NAN);
        break;
    case TS_RELEASED: released(f); break;
    case TS_EXPECT: fw_expect(f, d->mask); break;
    case TS_CLEARED: cleared(f, d->mask, d->until); break;
    }
}
