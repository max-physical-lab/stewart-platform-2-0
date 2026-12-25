/* The timed steps of the power commands: the enable check, the release check, the end of a clear. */
#include <stdio.h>

#include "fw_core.h"


/* The enable check, 50 ms after F3 1 to the legs in en_mask: each enabled (0x3A = 1), asked again if not, then zeroed and held here, then the check stroke (fw_prove.c) and on. */
static void enabled_step(fw_t *f, double until) {
    if (f->state != FW_ENABLING && f->state != FW_STOPPED) return; /* released or failed meanwhile */
    unsigned all = f->en_mask;
    if (!fw_fresh(f, all)) {
        fw_at(f, f->now + FW_RECHECK, TS_ENABLED, f->en_mask, NAN);
    } else if ((fw_legs_where(f, 2) & all) != all) {
        unsigned miss = fw_legs_where(f, 1) & all;
        if (f->state == FW_ENABLING && f->en_tries < FW_ENABLE_TRIES) { /* asked again: a lost frame is not a fault yet */
            f->en_tries++;
            for (int i = 0; i < FW_N; i++)
                if (miss >> i & 1) fw_send_ctl(f, i, 0xF3, true);
            fw_expect(f, miss);
            fw_at(f, f->now + FW_SETTLE, TS_ENABLED, f->en_mask, NAN);
            return;
        }
        char m[96], l[24];
        fw_legs_str(l, sizeof l, miss);
        snprintf(m, sizeof m, "enable: legs %s did not take F3 1", l);
        fw_fail(f, m, false);
    } else if (f->state == FW_ENABLING) {
        unsigned unsure = (fw_stale_legs(f) | fw_moving_legs(f, all)) & all; /* the zero is taken from the read: a fresh one, of a leg at rest (it was without torque, the plate held by the others) */
        if (unsure) {
            if (isnan(until)) until = f->now + FW_CHECK_FOR;
            if (f->now < until) {
                fw_at(f, f->now + FW_RECHECK, TS_ENABLED, f->en_mask, until);
                return;
            }
            char m[96], l[24];
            fw_legs_str(l, sizeof l, unsure);
            snprintf(m, sizeof m, "enable: legs %s not read at rest after F3 1, not zeroed", l);
            fw_fail(f, m, false);
            return;
        }
        for (int i = 0; i < FW_N; i++) {
            if (!(all >> i & 1)) continue;
            f->leg[i].diag = 0; /* (a follow fault's diagnosis ends with the fault) */
            fw_zero_here(f, i); /* where it stands now, lag cleared: 0x92 (0x39 ~ 0), then the F5 that holds there */
            fw_f5(f, i, 0.0);
        }
        f->follow_mask &= ~all;
        fw_prove_start(f);
    }
}

/* F3 0 went to every leg (`mask` 0, in a Release) or to the legs in `mask` (an Enable out of a follow fault, fw_power.c): the check that each took it. A leg that did
 * not is running still: held where it stands and faulted by name (an Enable out of a follow fault keeps follow_mask, so the next one asks again). Out of a follow fault
 * the legs that took it are enabled again (F3 1, then the enable check): each is without torque from its F3 0 to its F3 1, at least FW_SETTLE. */
static void released(fw_t *f, unsigned mask) {
    if (mask && f->en_mask != mask) return; /* (a step of an Enable that was stopped and released: another Enable has the legs now) */
    bool legs = mask != 0;
    fw_state want = legs ? FW_ENABLING : FW_OFF;
    if (!legs) mask = FW_ALL_LEGS;
    if (f->state == want && !fw_fresh(f, mask)) {
        fw_at(f, f->now + FW_RECHECK, TS_RELEASED, legs ? mask : 0, NAN);
        return;
    }
    unsigned held = fw_legs_where(f, 2) & mask;
    if (f->state != want) return;
    char m[96], l[24];
    if (held) {
        for (int i = 0; i < FW_N; i++)
            if (held >> i & 1) f->leg[i].drive = DV_ON;
        fw_set_target_all(f);
        fw_legs_str(l, sizeof l, held);
        snprintf(m, sizeof m, legs ? "enable: legs %s refused F3 0 (still running), not re-enabled" : "release: legs %s refused F3 0 (still running)", l);
        fw_fail(f, m, false);
        if (legs) f->follow_mask = held; /* still the legs' follow fault: the next Enable asks again */
    } else if (legs) {
        fw_enable_drives(f, f->now, mask);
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
            f->unproven |= 1u << i; /* enabled again, by itself: it shows that it follows before the machine is on (fw_prove.c) */
            fw_zero_here(f, i); /* resync: the lag it dropped shifted the coordinates (servo42d-model §5) */
            fw_f5(f, i, 0.0);
            l->drive = DV_ON;
        }
    }
    if ((bad && unknown) || nopos || f->relapse) {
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

/* F3 0 to every leg (`mask` 0, a Release) or to the legs in `mask` (an Enable out of a follow fault, fw_power.c), then the check that they took it */
static void release_step(fw_t *f, unsigned only) {
    unsigned mask = only ? only : FW_ALL_LEGS;
    if (f->state != (only ? FW_ENABLING : FW_OFF) || (only && f->en_mask != only)) return; /* (stale: see released) */
    for (int i = 0; i < FW_N; i++) {
        if (!(mask >> i & 1)) continue;
        fw_send_ctl(f, i, 0xF3, false);
        if (f->leg[i].drive != DV_TRIPPED) f->leg[i].drive = DV_OFF; /* Enable waits for a clear of those */
    }
    fw_expect(f, mask);
    fw_at(f, f->now + FW_SETTLE, TS_RELEASED, only, NAN);
}

void fw_due_run(fw_t *f, const fw_due *d) {
    switch (d->kind) {
    case TS_ENABLED:
        if (d->mask == f->en_mask) enabled_step(f, d->until); /* (else a step of an Enable that was stopped and released: another has the legs) */
        break;
    case TS_RELEASE: release_step(f, d->mask); break;
    case TS_RELEASED: released(f, d->mask); break;
    case TS_EXPECT: fw_expect(f, d->mask); break;
    case TS_CLEARED: cleared(f, d->mask, d->until); break;
    case TS_DIAG: /* a follow fault's diagnosis has had FW_DIAG_CAP (a diagnosis that ended sooner, or another fault's, leaves nothing waiting) */
        for (int i = 0; i < FW_N; i++)
            if ((d->mask >> i & 1) && f->leg[i].hold_wait && f->now >= f->leg[i].hold_by) fw_diag_end(f, i, DE_CAP);
        break;
    }
}
