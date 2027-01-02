/* What the G474 does with a TARGET (controller-g474 6, B6): a frame is admitted only if it is
 *   in order      a tag not after the last admitted one is a late or replayed frame: dropped, counted, and it does
 *                 not feed the silence watchdog (a stuck host replaying one frame must not keep the machine ON);
 *   current       a frame that arrives later than FW_PLAY_AGE after the host made it (its clock held against the least latency) is a backlog:
 *                 dropped like a late one; without it a frame 1 s late was taken as a new host clock and the stale pose played as now;
 *   finite        a NaN or Inf angle is a fault (the host is broken), the targets held;
 *   in envelope   every crank inside its certified range (fw_cfg.h FW_Q_*): outside is a fault, the targets held;
 *   slew-limited  a step faster than the host's own certified motor speed (FW_SLEW) is cut to it, counted: the first
 *                 TARGET after Enable, far from the pose the platform holds, walks there instead of jumping;
 *   within accel  from the third admitted TARGET after Enable, fw_admit_reset or host_quiet, the second divided difference of
 *                 crank angle (host/safety/accel.py guard_reading) must stay within the machine's FW_ACCEL_LIM_OF: above it is
 *                 a fault (targets held at the measured pose, drives never released), counted. */
#include <math.h>
#include <stdio.h>
#include <string.h>

#include "fw_core.h"
#include "fw_log.h"

void fw_q_range(const fw_t *f, int leg, double *lo, double *hi) {
    *lo = FW_Q_LO_OF(leg, f->leg[leg].c);
    *hi = FW_Q_HI_OF(leg, f->leg[leg].c);
}

static void accel_reset(fw_t *f) {
    for (int i = 0; i < FW_N; i++) f->leg[i].prev_q = f->leg[i].vel = 0.0;
    f->accel_dt = 0.0;
    f->accel_n = 0;
#if FW_ACCEL_SEED
    for (int i = 0; i < FW_N; i++) f->leg[i].prev_q = f->leg[i].q; /* held here, at rest */
    f->accel_dt = FW_SLEW_DT;
    f->accel_n = 2;
#endif
}

/* the crank angles the machine holds now are the base of the slew limiter and the acceleration guard: called when the drives are (re)enabled */
void fw_admit_reset(fw_t *f) {
    for (int i = 0; i < FW_N; i++) f->leg[i].cmd = f->leg[i].q;
    f->last_tag = f->last_arr = NAN;
    accel_reset(f);
}

#if FW_ENDLESS
/* a wrapped position taken as the angle nearest the last one taken (the jump a frame may make is a few degrees: no other turn is near);
 * the first after an Enable or a hold, nearest where the axis is held */
static void unwrap(const fw_t *f, const double *w, double *q) {
    for (int i = 0; i < FW_N; i++) {
        double ref = f->accel_n ? f->leg[i].prev_q : f->leg[i].cmd;
        q[i] = w[i] + FW_TWO_PI * nearbyint((ref - w[i]) / FW_TWO_PI);
    }
}

/* the F5 coordinate ends (FW_Q_*): no fault. The axes are held where they measure, as for a silent host, until a MOTION: HEALTH says
 * so (quiet_now, quiet_n) and the console why */
static bool at_range_end(fw_t *f, const double *q) {
    for (int i = 0; i < FW_N; i++) {
        double lo, hi;
        fw_q_range(f, i, &lo, &hi);
        if (!isfinite(q[i]) || (q[i] >= lo && q[i] <= hi)) continue;
        char line[96], m[72];
        snprintf(m, sizeof m, "TARGET: axis %d is at the end of its F5 range: held", i);
        fw_log_error(line, sizeof line, m);
        if (f->port.log) f->port.log(f->port.ctx, line);
        f->host_quiet = true;
        f->range_quiet = ++f->quiet_n;
        fw_set_target_all(f);
        return true;
    }
    return false;
}
#endif

static bool valid(fw_t *f, const double *q) { /* false: faulted */
    for (int i = 0; i < FW_N; i++) {
        double lo, hi;
        char m[96];
        fw_q_range(f, i, &lo, &hi);
        if (!isfinite(q[i])) {
            snprintf(m, sizeof m, "TARGET: q[%d] is not finite", i);
        } else if (q[i] < lo || q[i] > hi) {
            snprintf(m, sizeof m, "TARGET: q[%d] = %.3f rad is outside [%.3f, %.3f]", i, q[i], lo, hi);
        } else {
            continue;
        }
        fw_fail(f, m, false);
        return false;
    }
    return true;
}

/* a TARGET not taken: counted, and said on the console the first time and then every 256th (never the STATUS: its tgt does not move) */
static void rejected(fw_t *f, uint32_t *counter, const char *what) {
    char line[96], m[72];
    uint32_t n = (*counter)++;
    if (n % 256 != 0 || !f->port.log) return;
    snprintf(m, sizeof m, "TARGET %s (%lu so far)", what, (unsigned long)n + 1);
    fw_log_error(line, sizeof line, m);
    f->port.log(f->port.ctx, line);
}

/* a host that was quiet is back (fw_cfg.h): by its MOTION (fw_motion). The frames across the gap are forgotten
 * (a curve through them would span it) and the acceleration guard's velocity reference starts over; the slew limiter credits the gap at most FW_SLEW_DT.
 * Before usb_t moves. */
static void host_back(fw_t *f, double now) {
    if (!f->host_quiet) return;
    fw_quiet_note(f, (now - f->usb_t) * 1e3);
    f->host_quiet = false;
    fw_play_reset(&f->play);
    accel_reset(f);
}

#if FW_ENDLESS
/* The range end is no silence of the host's: once folded the board takes its stream again, from where it is held (the host has abandoned
 * the motion it was in when HEALTH showed the hold; its next one starts from the measured pose) */
void fw_range_folded(fw_t *f) {
    host_back(f, f->now);
    f->usb_t = f->now;
}
#endif

/* MOTION (SC3, #1199): the host's explicit request for a new motion, the one way out of a host-silence hold besides Release and Stop. It names the hold it
 * ends (quiet_n, which HEALTH reports): a request made before the host saw this hold names an older one and is refused. The silence clock restarts at it,
 * so the new motion's first TARGET has FW_USB_QUIET to come. */
bool fw_motion(fw_t *f, double now, uint32_t epoch) {
    f->now = now;
    if (f->state != FW_ON || !f->host_quiet) {
        snprintf(f->err, sizeof f->err, "motion: no host-silence hold to end");
        return false;
    }
    if (epoch != f->quiet_n) {
        snprintf(f->err, sizeof f->err, "motion: names hold %lu, the hold under way is %lu", (unsigned long)epoch, (unsigned long)f->quiet_n);
        return false;
    }
    host_back(f, now);
    f->usb_t = now;
    return true;
}

static bool qok_ready(fw_t *f) { /* never reached through Enable (it refuses): a TARGET is a crank angle, and a leg's is not known */
    if (f->qok_mask == FW_ALL_LEGS) return true;
    char m[96], l[24];
    fw_legs_str(l, sizeof l, FW_ALL_LEGS & ~f->qok_mask);
    snprintf(m, sizeof m, "TARGET: legs %s have no crank angle (qok)", l);
    fw_fail(f, m, false);
    rejected(f, &f->usb_rejected, "refused: a leg has no crank angle");
    return false;
}

static bool order_current(fw_t *f, double now, double tag, bool chained) {
    if (chained && !(tag > f->last_tag)) { /* late or repeated: not applied, and not a sign the host is alive */
        rejected(f, &f->usb_late, "dropped: late or replayed");
        return false;
    }
    if (chained && fw_play_age(&f->play, now, tag) > FW_PLAY_AGE) { /* a backlog (the host was held, its writes came late): not what it says now (#1116) */
        rejected(f, &f->usb_late, "dropped: older than the host's silence budget");
        return false;
    }
    return true;
}

static bool slew_clip(const fw_t *f, const double *q, double dt, double *a) {
    double d = dt < 0.0 ? 0.0 : dt > FW_SLEW_DT ? FW_SLEW_DT : dt;
    bool cut = false;
    for (int i = 0; i < FW_N; i++) {
        double c = f->leg[i].cmd, step = FW_SLEW(i) * d;
        a[i] = q[i] > c + step ? c + step : q[i] < c - step ? c - step : q[i];
        cut = cut || a[i] != q[i];
    }
    return cut;
}

/* Second divided difference |v - v_prev| / ((dt + dt_prev) / 2) against FW_ACCEL_LIM (host/safety/accel.py guard_reading).
 * The first two targets after Enable, fw_admit_reset or host_quiet only establish the velocity reference; from the third, exceeding the cap faults. */
static bool accel_check(fw_t *f, const double *q, double dt, double *v) {
    if (f->host_quiet || f->accel_n == 0 || !(dt > 0.0)) return true;
    for (int i = 0; i < FW_N; i++) v[i] = (q[i] - f->leg[i].prev_q) / dt;
    if (f->accel_n < 2) return true;
    double dt_avg = 0.5 * (dt + f->accel_dt);
    if (dt_avg > FW_ACCEL_DT_MAX) dt_avg = FW_ACCEL_DT_MAX;
    int worst = 0;
    double max_dv = 0.0, over = -INFINITY; /* the leg furthest above its own limit */
    for (int i = 0; i < FW_N; i++) {
        double dv = fabs(v[i] - f->leg[i].vel), by = dv - FW_ACCEL_LIM_RAD(i) * (1.0 + 1e-9) * dt_avg;
        if (!(by <= over)) { over = by; max_dv = dv; worst = i; }
    }
    if (over <= 0.0) return true;
    char m[128];
    double deg = max_dv / dt_avg * (360.0 / FW_TWO_PI);
    snprintf(m, sizeof m, "TARGET: leg %d crank acceleration %.0f deg/s^2 > %.0f deg/s^2", worst, deg, FW_ACCEL_LIM_OF(worst));
    fw_fail(f, m, false);
    f->usb_accel++;
    rejected(f, &f->usb_rejected, "refused: crank acceleration over limit");
    return false;
}

static void accel_commit(fw_t *f, const double *q, double dt, const double *v) {
    if (f->accel_n == 0) {
        f->accel_n = 1;
    } else if (dt > 0.0) {
        for (int i = 0; i < FW_N; i++) f->leg[i].vel = v[i];
        f->accel_dt = dt;
        f->accel_n = 2;
    }
    for (int i = 0; i < FW_N; i++) f->leg[i].prev_q = q[i];
}

/* the frame's positions as the pose they name, into `at`; false: refused (counted), not a pose the machine may go to */
static bool admitted_pose(fw_t *f, const double *q, double *at) {
#if FW_ENDLESS
    unwrap(f, q, at);
    if (at_range_end(f, at)) {
        rejected(f, &f->usb_rejected, "refused: past the end of the F5 range");
        return false;
    }
#else
    memcpy(at, q, FW_N * sizeof *at);
#endif
    if (!valid(f, at)) {
        rejected(f, &f->usb_rejected, "refused: not a pose in the envelope");
        return false;
    }
    return true;
}

/* true: the frame is counted (STATUS tgt): taken into the trajectory, or in a state that ignores the host (the host's deaf check
 * runs in every state). false: not taken (late, replayed, held after a host silence, not a pose, outside the envelope, or over crank acceleration limit: a fault) */
bool fw_usb(fw_t *f, double now, const double *q, double tag, bool tagged) {
    f->now = now;
    if (f->state != FW_ON) return true; /* (the host is ignored; the silence clock is for ON) */
    if (!qok_ready(f)) return false;
    bool chained = tagged && !isnan(f->last_tag);
    if (!order_current(f, now, tag, chained)) return false;
    if (f->host_quiet) { /* SC3 (#1199): held after a host silence, latched until a MOTION names it; the old stream never resumes. Not a sign of life
                          * (a backlog is dropped as late above): usb_t stays, so the hold stands however long the stream comes back */
        rejected(f, &f->usb_held, "refused: held after a host silence until a MOTION");
        return false;
    }
    double at[FW_N];
    if (!admitted_pose(f, q, at)) return false;
    q = at;
    double dt = chained ? tag - f->last_tag : !isnan(f->last_arr) ? now - f->last_arr : FW_SLEW_DT;
    double a[FW_N], v[FW_N] = {0};
    if (!accel_check(f, q, dt, v)) return false;
    bool cut = slew_clip(f, q, dt, a);
    if (cut) f->usb_slewed++;
    accel_commit(f, q, dt, v);
    f->usb_t = now;
    f->last_tag = tagged ? tag : NAN;
    f->last_arr = now;
    for (int i = 0; i < FW_N; i++) {
        f->leg[i].cmd = a[i];
        f->leg[i].target = fw_motor(f, i, a[i]);
    }
    if (!tagged) fw_play_reset(&f->play);
    else fw_play_put(&f->play, now, tag, a);
    return true;
}
