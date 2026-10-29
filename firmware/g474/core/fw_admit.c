/* What the G474 does with a TARGET (host/firmware.py usb(); controller-g474 6, B6). The unhardened core (the parity runs)
 * takes every frame as the Python does. The real build admits a frame only if it is
 *   in order      a tag not after the last admitted one is a late or replayed frame: dropped, counted, and it does
 *                 not feed the silence watchdog (a stuck host replaying one frame must not keep the machine ON);
 *   finite        a NaN or Inf angle is a fault (the host is broken), the targets held;
 *   in envelope   every crank inside its certified range (fw_cfg.h FW_Q_*): outside is a fault, the targets held;
 *   slew-limited  a step faster than the host's own certified motor speed (FW_SLEW) is cut to it, counted: the first
 *                 TARGET after Enable, far from the pose the platform holds, walks there instead of jumping. */
#include <stdio.h>

#include "fw_core.h"

static void range_of(int leg, double *lo, double *hi) { /* the legs' symmetry mirrors the odd ones */
    *lo = leg % 2 ? -FW_Q_HI_EVEN : FW_Q_LO_EVEN;
    *hi = leg % 2 ? -FW_Q_LO_EVEN : FW_Q_HI_EVEN;
}

/* the crank angles the machine holds now are the base of the slew limiter: called when the drives are (re)enabled */
void fw_admit_reset(fw_t *f) {
    for (int i = 0; i < FW_N; i++) f->leg[i].cmd = f->leg[i].q;
    f->last_tag = f->last_arr = NAN;
}

static bool valid(fw_t *f, const double *q) { /* false: faulted */
    for (int i = 0; i < FW_N; i++) {
        double lo, hi;
        char m[96];
        range_of(i, &lo, &hi);
        if (!isfinite(q[i])) {
            snprintf(m, sizeof m, "TARGET: q[%d] is not finite", i);
        } else if (q[i] < lo || q[i] > hi) {
            snprintf(m, sizeof m, "TARGET: q[%d] = %.3f rad is outside [%.3f, %.3f]", i, q[i], lo, hi);
        } else {
            continue;
        }
        fw_fail(f, m, false, true);
        return false;
    }
    return true;
}

void fw_usb(fw_t *f, double now, const double *q, double tag, bool tagged) {
    f->now = now;
    if (!f->cfg.hardened) {
        f->usb_t = now;
        if (f->state != FW_ON) return;
        for (int i = 0; i < FW_N; i++) f->leg[i].target = fw_motor(f, i, q[i]);
        if (!tagged) fw_play_reset(&f->play);
        else fw_play_put(&f->play, now, tag, q);
        return;
    }
    if (f->state != FW_ON) return; /* (the host is ignored; the silence clock is for ON) */
    if (f->qok_mask != (1u << FW_N) - 1) { /* never reached through Enable (it refuses): a TARGET is a crank angle, and a leg's is not known */
        char m[96], l[24];
        fw_legs_str(l, sizeof l, ((1u << FW_N) - 1) & ~f->qok_mask);
        snprintf(m, sizeof m, "TARGET: legs %s have no crank angle (qok)", l);
        fw_fail(f, m, false, true);
        return;
    }
    bool chained = tagged && !isnan(f->last_tag);
    if (chained && !(tag > f->last_tag)) { /* late or repeated: not applied, and not a sign the host is alive */
        f->usb_late++;
        return;
    }
    if (!valid(f, q)) return;
    double dt = chained ? tag - f->last_tag : !isnan(f->last_arr) ? now - f->last_arr : FW_SLEW_DT;
    dt = dt < 0.0 ? 0.0 : dt > FW_SLEW_DT ? FW_SLEW_DT : dt;
    double step = FW_SLEW * dt, a[FW_N];
    bool cut = false;
    for (int i = 0; i < FW_N; i++) {
        double c = f->leg[i].cmd;
        a[i] = q[i] > c + step ? c + step : q[i] < c - step ? c - step : q[i];
        cut = cut || a[i] != q[i];
    }
    if (cut) f->usb_slewed++;
    f->usb_t = now;
    f->last_tag = tagged ? tag : NAN;
    f->last_arr = now;
    for (int i = 0; i < FW_N; i++) {
        f->leg[i].cmd = a[i];
        f->leg[i].target = fw_motor(f, i, a[i]);
    }
    if (!tagged) fw_play_reset(&f->play);
    else fw_play_put(&f->play, now, tag, a);
}
