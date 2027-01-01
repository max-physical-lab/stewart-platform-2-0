/* The playout never reverses past its last frame (fw_play_at). The shapes are the verifier's: a decelerating step, a full-speed
 * step then a stop, and the same at the least spacing. A velocity opposing the last segment used to run the target back
 * 23.7° (decel) and 56.3° (stop) in 25 ms. */
#include <math.h>
#include "fw_cfg.h"
#include "fw_play.h"
#include "ut.h"

/* the largest reversal of the extrapolation: how far the target goes back against the motion before the last frame, sampled
 * over the window (last frame, last frame + FW_HOLD] */
static double reversal(const double *t, const double *x) {
    fw_play p;
    fw_play_init(&p);
    for (int k = 0; k < 3; k++) {
        double q[FW_N] = {0};
        q[0] = x[k];
        fw_play_put(&p, t[k], t[k], q);
    }
    double s = x[1] >= x[0] ? 1.0 : -1.0, worst = 0;
    for (double h = t[2]; h <= t[2] + FW_HOLD; h += 0.25e-3) {
        double v = fw_play_at(&p, 0, h);
        if (s * (x[2] - v) > worst) worst = s * (x[2] - v);
    }
    return worst;
}

void ut_playout(void) {
    /* the host's measured shape: 0.015 rad then a 0.0045 step, 1.25 ms apart */
    double t1[3] = {0, 1.25e-3, 2.5e-3}, x1[3] = {0, 0.015, 0.015 + 0.0045};
    CHECK(reversal(t1, x1) <= 1e-12);
    /* full speed, then an instant stop */
    double t2[3] = {0, 1.25e-3, 2.5e-3}, x2[3] = {0, FW_SLEW(0) * 1.25e-3, FW_SLEW(0) * 1.25e-3};
    CHECK(reversal(t2, x2) <= 1e-12);
    /* full speed at the least spacing, then a stop */
    double t3[3] = {0, FW_PLAY_DT, 2 * FW_PLAY_DT}, x3[3] = {0, FW_SLEW(0) * FW_PLAY_DT, FW_SLEW(0) * FW_PLAY_DT};
    CHECK(reversal(t3, x3) <= 1e-12);
    /* every pair of spacings the admitted speeds allow (the probe's grid) */
    static const double sp[] = {0.00025, 0.00050, 0.00125, 0.0025, 0.005, 0.01};
    for (int a = 0; a < 6; a++)
        for (int b = 0; b < 6; b++) {
            double t[3] = {0, sp[a], sp[a] + sp[b]}, x[3] = {0, FW_SLEW(0) * sp[a], FW_SLEW(0) * sp[a]};
            CHECK(reversal(t, x) <= 1e-12);
        }
}
