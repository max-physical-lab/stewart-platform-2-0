/* The timed steps of the power commands: the enable check, the release check, the end of a clear. */
#include <stdio.h>

#include "fw_core.h"


static void enabled_step(fw_t *f) {
    if (f->state != FW_ENABLING && f->state != FW_STOPPED) return; /* released or failed meanwhile */
    if (!fw_fresh(f, FW_ALL_LEGS)) {
        fw_at(f, f->now + FW_RECHECK, TS_ENABLED, 0, NAN);
    } else if (fw_legs_where(f, 2) != FW_ALL_LEGS) {
        unsigned miss = fw_legs_where(f, 1);
        if (f->state == FW_ENABLING && f->en_tries < FW_ENABLE_TRIES) { /* asked again: a lost frame is not a fault yet */
            f->en_tries++;
            for (int i = 0; i < FW_N; i++)
                if (miss >> i & 1) fw_send_ctl(f, i, 0xF3, true);
            fw_expect(f, miss);
            fw_at(f, f->now + FW_SETTLE, TS_ENABLED, 0, NAN);
            return;
        }
        char m[96], l[24];
        fw_legs_str(l, sizeof l, miss);
        snprintf(m, sizeof m, "enable: legs %s did not take F3 1", l);
        fw_fail(f, m, false);
    } else if (f->state == FW_ENABLING) {
        for (int i = 0; i < FW_N; i++) {
            f->leg[i].diag = 0; /* (a follow fault's diagnosis ends with the fault) */
            fw_zero_here(f, i); /* where it stands now, lag cleared: 0x92 (0x39 ~ 0), then the F5 that holds there */
            fw_f5(f, i, 0.0);
        }
        fw_admit_reset(f);
        f->state = FW_ON;
        f->usb_t = f->now;
    }
}

static void released(fw_t *f) {
    if (f->state == FW_OFF && !fw_fresh(f, FW_ALL_LEGS)) {
        fw_at(f, f->now + FW_RECHECK, TS_RELEASED, 0, NAN);
        return;
    }
    unsigned held = fw_legs_where(f, 2);
    if (held && f->state == FW_OFF) {
        char m[96], l[24];
        for (int i = 0; i < FW_N; i++)
            if (held >> i & 1) f->leg[i].drive = DV_ON;
        fw_set_target_all(f);
        fw_legs_str(l, sizeof l, held);
        snprintf(m, sizeof m, "release: legs %s refused F3 0 (still running)", l);
        fw_fail(f, m, false);
    }
}

static void cleared(fw_t *f, unsigned which, double until) {
    if (f->state != FW_CLEARING) return;
    if (isnan(until)) until = f->now + FW_CHECK_FOR;
    if (!fw_fresh(f, which) && f->now < until) {
        fw_at(f, f->now + FW_RECHECK, TS_CLEARED, which, until);
        return;
    }
    unsigned unknown = 0, bad = 0, nopos = 0, stale = fw_stale_legs(f);
    for (int i = 0; i < FW_N; i++) {
        if (!(which >> i & 1)) continue;
        if (f->leg[i].k_en <= f->leg[i].since) unknown |= 1u << i; /* silent since: not judged on an old read */
        else if (!f->leg[i].enabled) bad |= 1u << i;
        else if (f->clear_to != FW_OFF && (stale >> i & 1)) nopos |= 1u << i; /* a resync zeroes at the position read: that read is not old */
    }
    for (int i = 0; i < FW_N; i++) {
        if (!(which >> i & 1)) continue;
        fw_leg *l = &f->leg[i];
        if ((unknown | nopos) >> i & 1) {
            l->drive = DV_OFF; /* not driven (no 0x92 on an old read); re-enabled, it holds where it is */
        } else if (bad >> i & 1) {
            l->drive = l->tripped ? DV_TRIPPED : DV_OFF;
        } else if (f->clear_to == FW_OFF) { /* re-enabled by the 0x3D: disabled again, at rest in place */
            fw_send_ctl(f, i, 0xF3, false);
            fw_expect(f, 1u << i);
            l->drive = DV_OFF;
        } else {
            fw_zero_here(f, i); /* resync: the lag it dropped shifted the coordinates (servo42d-model §5) */
            fw_f5(f, i, 0.0);
            l->drive = DV_ON;
        }
    }
    if (bad || unknown || nopos || f->relapse) {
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
        if (nopos) {
            fw_legs_str(l, sizeof l, nopos);
            snprintf(m, sizeof m, "legs %s: no fresh position after 0x3D (not zeroed on an old read)", l);
            fw_say(f, m);
        }
        f->trip_only = f->trip_only && !(bad || unknown || nopos);
        f->state = FW_FAULT; /* a Stop meanwhile (braked) stands */
        return;
    }
    f->state = f->clear_to;
    f->has_fault = false;
    if (f->clear_to == FW_OFF) { /* every drive left running disabled too, the F3 0s checked like a release's */
        f->braked = false;
        for (int i = 0; i < FW_N; i++)
            if (f->leg[i].drive == DV_ON) {
                fw_send_ctl(f, i, 0xF3, false);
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
            fw_send_ctl(f, i, 0xF3, false);
            if (f->leg[i].drive != DV_TRIPPED) f->leg[i].drive = DV_OFF; /* Enable waits for a clear of those */
        }
        fw_expect(f, FW_ALL_LEGS);
        fw_at(f, f->now + FW_SETTLE, TS_RELEASED, 0, NAN);
        break;
    case TS_RELEASED: released(f); break;
    case TS_EXPECT: fw_expect(f, d->mask); break;
    case TS_CLEARED: cleared(f, d->mask, d->until); break;
    case TS_DIAG: /* a follow fault's diagnosis has had FW_DIAG_CAP (a diagnosis that ended sooner, or another fault's, leaves nothing waiting) */
        for (int i = 0; i < FW_N; i++)
            if ((d->mask >> i & 1) && f->leg[i].hold_wait && f->now >= f->leg[i].hold_by) fw_diag_end(f, i, "cap");
        break;
    }
}
