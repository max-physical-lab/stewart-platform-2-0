/* Whole-turn continuity (bench 2026-11-28; host/safety/continuity.py is the host's half). A crank's q is its encoder residue in [0, one turn)
 * plus a whole number of turns; the residue is measured, the whole number is not. A boot takes it from the CONFIG window (`turns`),
 * right only near the pose the calibration was made at; a drive that was silent may have restarted, its 0x31 at 0 again, so the core's
 * q (c + 0x31) is no longer the crank. Here:
 *   - the last good q of a leg is kept when its drive first goes quiet (q_pre: the first give-up of a run, never overwritten by a reply
 *     that comes between give-ups, which may already be the restarted 0x31);
 *   - a no-reply fault takes away the angles of the legs that were silent (qok 0) and keeps that q as the reference (q_ref);
 *   - the origin that takes a leg again picks the whole turn nearest q_ref; a residue more than a quarter turn from every whole turn of
 *     q_ref is ambiguous: no angle (qok stays 0), the reboot refused, until a CONFIG gives that leg a q_ref the host stands behind. */
#include <math.h>
#include <stdio.h>
#include <stdlib.h>

#include "fw_core.h"
#include "fw_log.h"

#define AMBIGUOUS 0.25   /* of a turn (host/safety/continuity.py AMBIGUOUS): past it the two nearest whole turns are almost equally far */
#define PRE_KEEP 1.0     /* s with no give-up before a leg's q_pre is let go (a run of misses is FW_MISSES x FW_NO_REPLY = 0.45 s) */

/* an angle in degrees as tenths, held to +-999.9 (a NaN is 0): the fault text prints it with integers, so its width is bounded, which a %f's is not */
static int tenth_deg(double deg) {
    if (!(fabs(deg) < 999.95)) return deg != deg ? 0 : deg < 0 ? -9999 : 9999;
    return (int)lround(deg * 10);
}

/* a request to leg i was given up on (fw_run, before misses counts it): the first of a run keeps the leg's q as it was */
void fw_q_giveup(fw_t *f, int i, double t) {
    fw_leg *l = &f->leg[i];
    l->t_giveup = t;
    l->gave_up = true;
    if (l->misses == 0 && isnan(l->q_pre) && (f->qok_mask >> i & 1)) l->q_pre = l->q;
}

/* every fw_run: a leg that has answered PRE_KEEP s without a give-up is well again, its q_pre is let go */
void fw_q_settle(fw_t *f, double t) {
    for (int i = 0; i < FW_N; i++) {
        fw_leg *l = &f->leg[i];
        if (!isnan(l->q_pre) && l->misses == 0 && t - l->t_giveup > PRE_KEEP) l->q_pre = NAN;
    }
}

/* The drives of `mask` were silent (no-reply fault): each may have restarted, its 0x31 at 0 again where its shaft is, while the core's q is
 * that 0x31 plus the c of the last 0x92, the pose of that 0x92, not the crank (bench 2026-11-28). Their angles are taken away (qok 0: no
 * Enable, TARGET or unconfirmed Release) and the q they had before they went quiet kept as the next origin's reference (POWER reboot). */
void fw_q_forget(fw_t *f, unsigned mask) {
    for (int i = 0; i < FW_N; i++) {
        unsigned bit = 1u << i;
        fw_leg *l = &f->leg[i];
        if (!(mask & bit)) continue;
        if (f->qok_mask & bit) {
            l->q_ref = isfinite(l->q_pre) ? l->q_pre : l->q;
            f->qok_mask &= ~bit;
        }
        l->q_pre = NAN;
    }
}

/* A drive that restarted (its supply cut, bench 2026-11-28) reads 0x31 from 0 where its shaft stands: the crank's q jumps by the shaft's
 * move since its last 0x92. The crank cannot move faster than FW_SLEW (the host's certified ceiling), so a read that jumped more than that
 * over the time since the last good read is a restart, in every state (a held or driven crank moves no faster than the ceiling, with
 * FW_JUMP_MARGIN for overshoot). In OFF (the platform at rest: FW_REST_OF) the first read after a give-up is also held to the rest drift.
 * A drive disabled while held is found by fw_got_en / disabled (fw_reads.c). Returns true: the angle is forgotten and a fault said. A
 * restart with the shaft exactly at its last 0x92 pose is not seen by either test. */
bool fw_restart_seen(fw_t *f, int i, double q, double t) {
    fw_leg *l = &f->leg[i];
    bool gave = l->gave_up;
    l->gave_up = false;
    if (!(f->qok_mask >> i & 1) || !isfinite(l->q) || !isfinite(q)) return false;
    double el = t - l->t_read;
    el = el < 0.0 ? 0.0 : el;
    double d = fabs(q - l->q);
    bool jump = d > FW_JUMP_MARGIN * FW_SLEW(i) * (el > FW_TICK ? el : FW_TICK) + FW_JUMP_TOL_OF(i); /* any state: a held or driven crank moves no faster than the ceiling */
    bool drift = f->state == FW_OFF && gave && d > FW_REST_OF(i) * el + FW_JUMP_TOL_OF(i); /* at rest only: OFF */
    if (!jump && !drift) return false;
    char m[144];
    fw_q_forget(f, 1u << i);
    l->target = l->t_read = NAN; /* the last read was in the count the drive lost: the fault's hold must take no target from it, */
    l->hold_wait = false;        /* a waiting diagnosis hold must not put one back, */
    fw_ctl_drop_f5(f, i);        /* and no F5 already queued may reach the drive */
    snprintf(m, sizeof m, "leg %d: its drive restarted (a %.2f deg jump in %.0f ms: a supply cut): crank angle lost (qok 0)", i, d * (180.0 / M_PI), el * 1e3);
    fw_fail(f, m, false);
    return true;
}

/* the origin of leg i (fw_boot.c): `res` its residue (crank rad, [0, one turn)); *q the crank angle. With a reference, the whole turn nearest
 * it (said when it is not the window's); false: ambiguous, the leg gets no angle and the machine faults saying so */
bool fw_turn_pick(fw_t *f, int i, double res, double *q) {
    fw_leg *l = &f->leg[i];
    const double turn = FW_TWO_PI / f->cfg.ratio[i];
    int k = f->turns[i];
    if (isfinite(l->q_ref)) {
        double d = l->q_ref - res, kk = nearbyint(d / turn), r = d - kk * turn;
        char m[FW_FAULT_LEN]; /* what a fault holds: the whole text fits it (the compiler proves it: -Wformat-truncation), so the reason's tail is never cut */
        if (fabs(r) > AMBIGUOUS * turn || fabs(kk) > FW_MAX_TURNS) {
            int t = tenth_deg(-r * (180.0 / M_PI));
            snprintf(m, sizeof m, "leg %d ambiguous: \xce\x94%c%d.%d deg from the last angle (over %.0f%% of a turn): no crank angle, CONFIG its q_ref, reboot it", i,
                     t < 0 ? '-' : '+', abs(t) / 10, abs(t) % 10, AMBIGUOUS * 100);
            l->amb = true;
            l->amb_tenths = (int16_t)t; /* the structured field (HEALTH tail): the same Δ the text prints, so the two never disagree */
            fw_fail(f, m, false);
            return false;
        }
        if ((int)kk != k && f->port.log) { /* the console, not the fault: the window was the wrong turn at this boot, and the leg is taken (#517) */
            char line[32];
            fw_log_turn(line, sizeof line, i, (int)kk, k);
            f->port.log(f->port.ctx, line);
        }
        k = (int)kk;
    }
    f->picked[i] = k;
    *q = res + k * turn;
    l->q_ref = NAN; /* used */
    l->amb = false;
    return true;
}

