/* The check stroke of an Enable (#341, firmware/g474/core/fw_prove.c): every leg goes FW_PROVE_DEG out and back before the machine is on; a leg left behind is enabled again, alone,
 * a bounded number of times, and then the Enable ends in a fault that names it. The scripted drives follow their F5 at the physical ceiling; `hang_on` makes one come up
 * deaf to F5 as #341's did, `trail` makes one follow with friction. */
#include "fw_cfg.h"
#include "ut.h"
#if FW_N == 6
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "ut.h"
#include "ut_drive.h"

#define LEG 4
#define CPD (16.0 * FW_ABS_AXIS / 360.0) /* motor counts per crank degree */

static uw w;
static ubus b;

static double deg(double rad) { return rad * (360.0 / FW_TWO_PI); }
static double motor_deg(double rad) { return deg(rad) / 16.0; } /* motor rad as crank deg */

/* a machine booted with the crank of leg i at q[i] deg, off; sign: which way each crank turns for its motor's plus */
static void boot_as(const double *q, double sign) {
    double zero[FW_N] = {0}, land[FW_N];
    memset(&b, 0, sizeof b);
    for (int i = 0; i < FW_N; i++) {
        land[i] = q[i] * (FW_TWO_PI / 360.0);
        int64_t c = (int64_t)llround(sign * q[i] * CPD);
        b.d[i].abs = ((c % FW_ABS_AXIS) + FW_ABS_AXIS) % FW_ABS_AXIS;
        b.d[i].zeroes = true;
    }
    uw_init(&w);
    w.f.cfg.prove = true;
    for (int i = 0; i < FW_N; i++) w.f.cfg.sign[i] = sign;
    fw_set_cal(&w.f, zero, land);
    ud_run(&w, &b, 0.6);
    CHECK(w.f.state == FW_OFF && w.f.qok_mask == FW_ALL_LEGS);
    for (int i = 0; i < FW_N; i++) CHECK(fabs(deg(w.f.leg[i].q) - q[i]) < 0.01);
}

static void boot(const double *q) { boot_as(q, 1.0); }

static const double HOME[FW_N] = {-12.4, 12.4, -12.4, 12.4, -12.4, 12.4};

static int frames(int from, int leg, int code, int sub) {
    int n = 0;
    for (int k = from; k < w.n; k++)
        if (w.fr[k].id == leg + 1 && w.fr[k].d[0] == code && (sub < 0 || w.fr[k].d[1] == sub)) n++;
    return n;
}

/* the F5 target (counts) of a frame; of the last F5 sent to `leg` before frame `at` */
static int counts_of(const fw_frame *f) { return (int32_t)(((uint32_t)f->d[4] << 16 | (uint32_t)f->d[5] << 8 | f->d[6]) << 8) >> 8; }
static int last_f5(int leg, int at) {
    while (at-- > 0)
        if (w.fr[at].id == leg + 1 && w.fr[at].d[0] == 0xF5) return counts_of(&w.fr[at]);
    CHECK(false);
    return 0;
}

/* runs until the state is no longer `enabling` (at most `cap` s); true: it left it */
static bool enabling_over(double cap) {
    double end = w.now + cap;
    while (w.f.state == FW_ENABLING && w.now < end) ud_run(&w, &b, w.now + 1e-3);
    return w.f.state != FW_ENABLING;
}

/* one read of `leg` a time, each FW_READ_FRESH + 0.15 s after the last: the stroke goes on for FW_READ_FRESH after each and stands still for the rest */
static void read_late(int leg) { b.d[leg].hold31 = w.now - w.f.leg[leg].t_read < FW_READ_FRESH + 0.15; }

/* the fault's text up to its first "; " (fw_say puts that between two causes, and a full text drops causes whole there): a cause that holds one itself would leave a half with no leg in it */
static bool first_cause_ends_with(const char *end) {
    const char *cut = strstr(w.f.fault, "; ");
    size_t n = cut ? (size_t)(cut - w.f.fault) : strlen(w.f.fault), k = strlen(end);
    return n >= k && strncmp(w.f.fault + n - k, end, k) == 0;
}

static void run_to_the_stroke(double into) { /* until `into` s of the stroke are done */
    double end = w.now + 2.0;
    while (!(fw_proving(&w.f) && w.f.pv_s >= into) && w.now < end) ud_run(&w, &b, w.now + 1e-3);
    CHECK(fw_proving(&w.f));
}

/* every drive follows: each crank goes FW_PROVE_DEG toward the middle of its range, all at once, and is back where it stood when the machine is on */
static void a_sound_machine_makes_the_stroke_and_is_on(void) {
    boot(HOME);
    CHECK(fw_power(&w.f, w.now, FW_POWER_ENABLE));
    double t0 = w.now, far[FW_N] = {0}, last[FW_N] = {0}, step = 0.0;
    while (w.f.state == FW_ENABLING && w.now < t0 + 3.0) {
        ud_run(&w, &b, w.now + 1e-3);
        if (w.f.state != FW_ENABLING || !fw_proving(&w.f)) continue;
        double least = 1e9, most = 0.0;
        for (int i = 0; i < FW_N; i++) {
            double x = motor_deg(w.f.leg[i].target) * (i % 2 ? -1.0 : 1.0); /* the legs' symmetry: an odd leg turns the other way */
            if (fabs(x) > fabs(far[i])) far[i] = x;
            if (fabs(x - last[i]) > step) step = fabs(x - last[i]);
            last[i] = x;
            least = fabs(x) < least ? fabs(x) : least;
            most = fabs(x) > most ? fabs(x) : most;
        }
        CHECK(most - least < 1e-9); /* together */
    }
    CHECK(w.f.state == FW_ON && !w.f.has_fault && w.f.unproven == 0);
    CHECK(w.now - t0 > FW_PROVE_T && w.now - t0 < FW_PROVE_T + 0.3);
    CHECK(step < 0.008); /* per 1 ms (one or two ticks): no jump in it */
    for (int i = 0; i < FW_N; i++) {
        CHECK(far[i] > FW_PROVE_DEG - 0.001 && far[i] < FW_PROVE_DEG + 1e-9); /* home is above the middle, so the way is down (positive on an even leg) */
        CHECK(fabs(motor_deg(w.f.leg[i].target)) < 1e-9 && fabs(deg(w.f.leg[i].q) - HOME[i]) < 0.02);
        CHECK(frames(0, i, 0xF3, 0) == 0 && frames(0, i, 0xF3, 1) == 1);
    }
}

/* the way is toward the middle of each crank's range from any pose: parked, below the middle, a leg on the other side of it, near an end */
static void the_way_is_toward_the_middle(void) {
    static const double POSE[][FW_N] = {
        {-80, 80, -80, 80, -80, 80}, {30, -30, 30, -30, 30, -30}, {-30, 5, -25, 0, -8, 11}, {-135, 135, -120, 100, -90, 130}, {115, -115, 100, -90, 60, -100}};
    for (unsigned p = 0; p < sizeof POSE / sizeof POSE[0]; p++) {
        boot(POSE[p]);
        CHECK(fw_power(&w.f, w.now, FW_POWER_ENABLE));
        run_to_the_stroke(FW_PROVE_T / 2);
        for (int i = 0; i < FW_N; i++) {
            double lo, hi, q = POSE[p][i], at = q + motor_deg(w.f.leg[i].target);
            fw_q_range(&w.f, i, &lo, &hi);
            double mid = deg(lo + hi) / 2;
            CHECK(fabs(at - mid) < fabs(q - mid) && fabs(fabs(at - q) - FW_PROVE_DEG) < 0.001);
        }
        CHECK(enabling_over(2.0) && w.f.state == FW_ON);
    }
}

/* one leg comes up deaf to its F5: it alone is enabled again, from where it stands (its F3 0 meets no lag, which its F3 1 would come on against), the others are sent no F3 and
 * hold without a gap, and the machine is on */
static void comes_up_deaf(int leg) {
    boot(HOME);
    const int other = leg ? 0 : 1;
    char said[64];
    b.d[leg].hang_on = 1;
    CHECK(fw_power(&w.f, w.now, FW_POWER_ENABLE));
    double most = 0.0, far = 0.0, step = 0.0, was = 0.0;
    while (w.f.state == FW_ENABLING && w.now < 6.0) {
        ud_run(&w, &b, w.now + 1e-3);
        for (int i = 0; i < FW_N; i++) far = fmax(far, fabs(deg(w.f.leg[i].q) - HOME[i]));
        if (!isnan(w.f.leg[other].target)) {
            step = fmax(step, fabs(motor_deg(w.f.leg[other].target) - was));
            was = motor_deg(w.f.leg[other].target);
        }
        if (!isnan(w.f.leg[leg].target)) {
            double x = fabs(w.f.leg[leg].target - (double)b.d[leg].pos / (FW_ABS_AXIS / FW_TWO_PI));
            if (b.d[leg].hung && x > most) most = x;
        }
    }
    CHECK(w.f.state == FW_ON && !w.f.has_fault && !b.d[leg].hung && b.d[leg].enabled && w.f.follow_mask == 0 && w.f.unproven == 0);
    CHECK(motor_deg(most) > FW_PROVE_LAG - 0.005 && motor_deg(most) < FW_PROVE_LAG + 0.05); /* found as soon as it is that far behind (looked at once per ms here, 0.002 deg of the stroke) */
    CHECK(step < 0.05); /* a leg that holds meanwhile is never sent a jump */
    CHECK(far < 1.3 * FW_PROVE_DEG); /* the second stroke starts where the first was cut short, and all end where the Enable found them */
    for (int i = 0; i < FW_N; i++) CHECK(fabs(deg(w.f.leg[i].q) - HOME[i]) < 0.02);
    snprintf(said, sizeof said, "E enable: leg %d: its motor was 0.3", leg);
    CHECK(strstr(w.log, said) != NULL && strstr(w.log, "enabled again (1 of 3 in this Enable)") != NULL);
    int off = 0;
    while (off < w.n && !(w.fr[off].id == leg + 1 && w.fr[off].d[0] == 0xF3 && w.fr[off].d[1] == 0)) off++;
    CHECK(abs(last_f5(leg, off)) <= 1); /* (it never moved from its zero) */
    for (int i = 0; i < FW_N; i++) {
        CHECK(frames(0, i, 0xF3, 0) == (i == leg) && frames(0, i, 0xF3, 1) == 1 + (i == leg));
        if (i == leg) continue;
        double last = NAN;
        for (int k = 0; k < w.n; k++) {
            if (w.fr[k].id != i + 1 || w.fr[k].d[0] != 0xF5) continue;
            if (!isnan(last)) CHECK(w.t[k] - last < 0.05);
            last = w.t[k];
        }
    }
}

static void a_leg_that_comes_up_deaf_is_enabled_again_alone(void) {
    for (int leg = 0; leg < FW_N; leg++) comes_up_deaf(leg);
}

/* the way back is watched as the way out: a leg that stands still from after the turn on is found too */
static void a_leg_that_goes_deaf_on_the_way_back_is_found(void) {
    boot(HOME);
    CHECK(fw_power(&w.f, w.now, FW_POWER_ENABLE));
    run_to_the_stroke(0.6 * FW_PROVE_T);
    CHECK(w.f.pv_tries == 0);
    b.d[LEG].hung = true;
    CHECK(enabling_over(4.0) && w.f.state == FW_ON && w.f.pv_tries == 1 && frames(0, LEG, 0xF3, 0) == 1);
    for (int i = 0; i < FW_N; i++) CHECK(fabs(deg(w.f.leg[i].q) - HOME[i]) < 0.02);
}

/* each stroke has the whole FW_PROVE_CAP: two slow ones in one Enable take longer than that together, and the machine is on */
static void each_stroke_has_its_own_time(void) {
    boot(HOME);
    b.d[LEG].hang_on = 1;
    CHECK(fw_power(&w.f, w.now, FW_POWER_ENABLE));
    run_to_the_stroke(0.0);
    double t0 = w.now, again = NAN;
    while (w.f.state == FW_ENABLING && w.now < t0 + 8.0) {
        if (isnan(again) && w.f.pv_tries && fw_proving(&w.f)) again = w.now;
        if (isnan(again) || w.now < again + 1.2) read_late(0);
        else b.d[0].hold31 = false;
        ud_run(&w, &b, w.now + 1e-3);
    }
    CHECK(w.f.state == FW_ON && w.f.pv_tries == 1 && w.now - t0 > FW_PROVE_CAP + 0.2);
}

/* where a TARGET's step is counted from is where the legs are read when the machine comes on, not when the Enable came */
static void the_first_target_counts_from_where_the_stroke_ended(void) {
    boot(HOME);
    CHECK(fw_power(&w.f, w.now, FW_POWER_ENABLE));
    run_to_the_stroke(1.0);
    for (int i = 0; i < FW_N; i++) w.f.leg[i].cmd = 0.5;
    w.f.last_arr = w.now;
    CHECK(enabling_over(3.0) && w.f.state == FW_ON && isnan(w.f.last_arr));
    for (int i = 0; i < FW_N; i++) CHECK(fabs(deg(w.f.leg[i].cmd) - HOME[i]) < 0.02);
}

/* a leg that never comes up right: FW_PROVE_TRIES times enabled again, then a fault that names it with every drive held; the next Enable starts at that leg */
static void a_leg_that_stays_deaf_ends_in_a_fault(void) {
    boot(HOME);
    b.d[LEG].hang_on = 1 + FW_PROVE_TRIES + 1;
    CHECK(fw_power(&w.f, w.now, FW_POWER_ENABLE));
    CHECK(enabling_over(8.0) && w.f.state == FW_FAULT);
    CHECK(strstr(w.f.fault, "leg 4: drive does not follow the check stroke of the Enable (its motor 0.3") != NULL && strstr(w.f.fault, "a drive was enabled again 3 times") != NULL);
    CHECK(first_cause_ends_with("again 3 times)"));
    CHECK(frames(0, LEG, 0xF3, 0) == FW_PROVE_TRIES && frames(0, LEG, 0xF3, 1) == 1 + FW_PROVE_TRIES);
    ud_run(&w, &b, w.now + 0.4); /* its diagnosis, then its hold */
    for (int i = 0; i < FW_N; i++) CHECK(b.d[i].enabled && w.f.leg[i].drive == DV_ON && frames(0, i, 0xF7, -1) == 0);
    CHECK(w.f.state == FW_FAULT && w.f.follow_mask == 1u << LEG && !w.f.leg[LEG].hold_wait);
    CHECK(fabs(w.f.leg[LEG].target - (double)b.d[LEG].pos / (FW_ABS_AXIS / FW_TWO_PI)) < 1e-9);
    int n0 = w.n;
    CHECK(fw_power(&w.f, w.now, FW_POWER_ENABLE) && w.f.state == FW_ENABLING);
    CHECK(enabling_over(5.0) && w.f.state == FW_ON && !w.f.has_fault && w.f.unproven == 0);
    for (int i = 0; i < FW_N; i++) CHECK(frames(n0, i, 0xF3, -1) == (i == LEG ? 4 : 0)); /* (deaf once more, and found with its tries counted anew) */
}

/* two legs deaf at once: each is enabled again, and both follow in the end */
static void two_deaf_legs_are_both_found(void) {
    boot(HOME);
    b.d[1].hang_on = b.d[LEG].hang_on = 1;
    CHECK(fw_power(&w.f, w.now, FW_POWER_ENABLE));
    CHECK(enabling_over(8.0) && w.f.state == FW_ON && w.f.pv_tries == 2);
    for (int i = 0; i < FW_N; i++) CHECK(frames(0, i, 0xF3, 0) == (i == LEG || i == 1));
}

/* friction: a drive that follows a little behind is sound, one farther behind than FW_PROVE_LAG is not */
static void the_limit_is_the_lag(void) {
    for (int over = 0; over < 2; over++) {
        boot(HOME);
        b.d[LEG].trail = (FW_PROVE_LAG + (over ? 0.03 : -0.05)) * CPD;
        CHECK(fw_power(&w.f, w.now, FW_POWER_ENABLE));
        CHECK(enabling_over(8.0));
        CHECK(w.f.state == (over ? FW_FAULT : FW_ON) && w.f.pv_tries == (over ? FW_PROVE_TRIES : 0));
    }
}

/* a Stop or a fault in the stroke leaves the legs unproven: the next Enable makes the whole stroke before it is on, from where they stand and with no jump, whichever way the
 * motors turn. After a whole one an Enable resumes at once */
static void a_stroke_cut_short_is_made_again(int stop, double sign) {
    boot_as(HOME, sign);
    CHECK(fw_power(&w.f, w.now, FW_POWER_ENABLE));
    run_to_the_stroke(0.3);
    if (stop) CHECK(fw_power(&w.f, w.now, FW_POWER_STOP));
    else fw_fail(&w.f, "a fault of another kind", false);
    CHECK(!fw_proving(&w.f) && w.f.unproven == FW_ALL_LEGS);
    ud_run(&w, &b, w.now + 0.3);
    CHECK(w.f.state == (stop ? FW_STOPPED : FW_FAULT));
    double t0 = w.now, from[FW_N], was[FW_N];
    int n0 = w.n;
    CHECK(fw_power(&w.f, w.now, FW_POWER_ENABLE) && w.f.state == FW_ENABLING);
    for (int i = 0; i < FW_N; i++) from[i] = deg(w.f.leg[i].q), was[i] = w.f.leg[i].target;
    CHECK(fabs(from[0] - HOME[0]) > 0.3);
    while (w.f.state == FW_ENABLING && w.now < t0 + 3.0) {
        ud_run(&w, &b, w.now + 1e-3);
        for (int i = 0; i < FW_N; i++) {
            CHECK(fabs(motor_deg(w.f.leg[i].target - was[i])) < 0.008);
            was[i] = w.f.leg[i].target;
        }
    }
    CHECK(w.f.state == FW_ON && w.now - t0 > FW_PROVE_T && !w.f.has_fault);
    for (int i = 0; i < FW_N; i++) CHECK(fabs(deg(w.f.leg[i].q) - from[i]) < 0.02);
    for (int i = 0; i < FW_N; i++) CHECK(frames(n0, i, 0xF3, -1) == 0);
    if (stop) CHECK(fw_power(&w.f, w.now, FW_POWER_STOP));
    else fw_fail(&w.f, "a fault of another kind", false);
    ud_run(&w, &b, w.now + 0.3);
    CHECK(fw_power(&w.f, w.now, FW_POWER_ENABLE) && w.f.state == FW_ON);
}

static void a_stop_in_the_stroke(void) {
    a_stroke_cut_short_is_made_again(1, 1.0);
    a_stroke_cut_short_is_made_again(1, -1.0);
}
static void a_fault_in_the_stroke(void) { a_stroke_cut_short_is_made_again(0, 1.0); }

/* the Enable after a Release proves every leg anew */
static void a_release_starts_over(void) {
    boot(HOME);
    CHECK(fw_power(&w.f, w.now, FW_POWER_ENABLE));
    run_to_the_stroke(0.3);
    CHECK(fw_power(&w.f, w.now, FW_POWER_STOP));
    ud_run(&w, &b, w.now + 0.3);
    CHECK(fw_power(&w.f, w.now, FW_POWER_RELEASE));
    ud_run(&w, &b, w.now + 0.3);
    CHECK(w.f.state == FW_OFF);
    double t0 = w.now;
    CHECK(fw_power(&w.f, w.now, FW_POWER_ENABLE) && enabling_over(3.0) && w.f.state == FW_ON && w.now - t0 > FW_PROVE_T);
}

/* a leg not read for longer than FW_READ_FRESH: the legs stand where they are until it is read again, and the stroke goes on; never read again: a fault that names it */
static void an_unread_leg_holds_the_stroke(int back) {
    boot(HOME);
    CHECK(fw_power(&w.f, w.now, FW_POWER_ENABLE));
    run_to_the_stroke(0.3);
    b.d[LEG].hold31 = true;
    ud_run(&w, &b, w.now + FW_READ_FRESH + 0.02);
    double s = w.f.pv_s, at = w.f.leg[0].target;
    ud_run(&w, &b, w.now + 0.1);
    CHECK(fw_proving(&w.f) && w.f.pv_s == s && w.f.leg[0].target == at);
    if (back) b.d[LEG].hold31 = false;
    CHECK(enabling_over(4.0) && w.f.state == (back ? FW_ON : FW_FAULT));
    if (!back) CHECK(strstr(w.f.fault, "[4]") != NULL && w.f.pv_tries == 0);
}

static void a_leg_read_again(void) { an_unread_leg_holds_the_stroke(1); }
static void a_leg_never_read_again(void) { an_unread_leg_holds_the_stroke(0); }

/* reads that keep coming too late: the stroke has a time limit, and its fault holds every leg */
static void a_stroke_that_does_not_end_faults(void) {
    boot(HOME);
    CHECK(fw_power(&w.f, w.now, FW_POWER_ENABLE));
    run_to_the_stroke(0.05);
    double t0 = w.now;
    while (w.f.state == FW_ENABLING && w.now < t0 + 6.0) {
        read_late(LEG); /* (two requests lost, the third is answered, never FW_MISSES in a row) */
        ud_run(&w, &b, w.now + 1e-3);
    }
    CHECK(w.f.state == FW_FAULT && strstr(w.f.fault, "the check stroke did not end in 2.5 s: legs [") != NULL && (w.f.pv_late >> LEG & 1)); /* (a silent leg holds up the reads of its bus's others too: #1984) */
    CHECK(first_cause_ends_with("read too late"));
    CHECK(!(w.f.pv_late & 7u) && !strstr(w.f.fault, "legs [0")); /* (legs 0 to 2 are on the other bus and were read in time) */
    CHECK(w.now - t0 < FW_PROVE_CAP + 0.4);
    b.d[LEG].hold31 = false;
    int n0 = w.n;
    ud_run(&w, &b, w.now + 0.3);
    for (int i = 0; i < FW_N; i++) CHECK(frames(n0, i, 0xF5, -1) > 2 && frames(n0, i, 0xF3, -1) == 0 && b.d[i].enabled);
}

/* a tripped leg that its 0x3D enabled again is unproven too */
static void a_cleared_leg_is_unproven(void) {
    boot(HOME);
    CHECK(fw_power(&w.f, w.now, FW_POWER_ENABLE) && enabling_over(3.0) && w.f.state == FW_ON);
    w.f.leg[LEG].drive = DV_TRIPPED;
    fw_fail(&w.f, "leg 4 tripped", true);
    ud_run(&w, &b, w.now + 0.2);
    CHECK(fw_power(&w.f, w.now, FW_POWER_CLEAR));
    ud_run(&w, &b, w.now + 2.0);
    CHECK(w.f.state == FW_STOPPED && w.f.unproven == 1u << LEG);
    double t0 = w.now;
    CHECK(fw_power(&w.f, w.now, FW_POWER_ENABLE) && enabling_over(3.0) && w.f.state == FW_ON && w.now - t0 > FW_PROVE_T);
}

void ut_prove(void) {
    a_sound_machine_makes_the_stroke_and_is_on();
    the_way_is_toward_the_middle();
    a_leg_that_comes_up_deaf_is_enabled_again_alone();
    a_leg_that_goes_deaf_on_the_way_back_is_found();
    each_stroke_has_its_own_time();
    the_first_target_counts_from_where_the_stroke_ended();
    a_leg_that_stays_deaf_ends_in_a_fault();
    two_deaf_legs_are_both_found();
    the_limit_is_the_lag();
    a_stop_in_the_stroke();
    a_fault_in_the_stroke();
    a_release_starts_over();
    a_leg_read_again();
    a_leg_never_read_again();
    a_stroke_that_does_not_end_faults();
    a_cleared_leg_is_unproven();
}
#else
UT_NOT_RUN(ut_prove, "six legs (the Stewart's numbers)")
#endif
