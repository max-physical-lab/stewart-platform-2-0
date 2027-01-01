/* What a TARGET may ask (fw_admit.c, B6): NaN, Inf, a huge angle, an angle out of the certified envelope are faults with the
 * reason in the STATUS text and the targets held; a step faster than the host's certified speed is cut and counted; the
 * first TARGET after Enable walks from the held pose; a late or replayed frame neither moves the platform nor feeds the
 * silence watchdog; the F5 field cannot be sent a count it cannot hold; two playout frames a microsecond apart do not
 * extrapolate a huge rate. */
#include "fw_cfg.h"
#include "ut.h"
#if FW_N == 6
#include <string.h>

#include "ut.h"
#include "ut_drive.h"

static uw w;
static ubus b;

static void on(void) { /* a booted machine, enabled and ON */
    memset(&b, 0, sizeof b);
    uw_init(&w);
    uw_identity_cal(&w);
    b.done = 0;
    ud_run(&w, &b, 0.6);
    CHECK(w.f.state == FW_OFF && fw_power(&w.f, w.now, FW_POWER_ENABLE));
    ud_run(&w, &b, w.now + 0.3);
    CHECK(w.f.state == FW_ON);
}

static double tag_of(int k) { return 10.0 + k * 1.25e-3; }

static void send(const double *q, int k) {
    fw_usb(&w.f, w.now, q, tag_of(k), true);
    ud_run(&w, &b, w.now + 1.25e-3);
}

static void zeros(double *q) { for (int i = 0; i < FW_N; i++) q[i] = 0.0; }

static void a_fault(const char *what) {
    CHECK(w.f.state == FW_FAULT && strstr(w.f.fault, what) != NULL);
}

/* the fault text for a crank outside its leg's range (the bounds are fw_q_range's: fw_cfg.h FW_Q_*, so the test follows them) */
static const char *outside(int leg, double v, char *buf, size_t n) {
    double lo, hi;
    fw_q_range(&w.f, leg, &lo, &hi);
    snprintf(buf, n, "TARGET: q[%d] = %.3f rad is outside [%.3f, %.3f]", leg, v, lo, hi);
    return buf;
}

static void nan_inf_huge_and_out_of_envelope_are_faults_with_the_reason(void) {
    double q[FW_N];
    struct { int leg; double v; const char *what; } cases[] = {
        {1, NAN, "TARGET: q[1] is not finite"}, {3, INFINITY, "TARGET: q[3] is not finite"}, {0, -INFINITY, "TARGET: q[0] is not finite"},
        {2, 1e9, "TARGET: q[2] = 1000000000.000 rad is outside"}, {0, 2.7, NULL}, {1, -2.1, NULL},
        {4, -2.7, "TARGET: q[4] = -2.700 rad is outside"},
    };
    for (size_t c = 0; c < sizeof cases / sizeof cases[0]; c++) {
        char buf[96];
        const char *what = cases[c].what ? cases[c].what : outside(cases[c].leg, cases[c].v, buf, sizeof buf);
        on();
        zeros(q);
        for (int k = 0; k < 4; k++) send(q, k);
        double held = w.f.leg[cases[c].leg].target;
        q[cases[c].leg] = cases[c].v;
        send(q, 4);
        a_fault(what);
        CHECK(w.f.leg[cases[c].leg].target == held); /* the last admitted target stays: not the bad one */
    }
}

/* The certified crank range, pinned as literals: motion_space JSON "crank" is [-135.785, 115.138] deg, rounded outward at 1e-5 rad
 * into FW_Q_LO_EVEN / FW_Q_HI_EVEN (c5c74051). The literals come from that file, not from fw_cfg.h, so a change to the constants
 * fails here until it is made on purpose. The odd legs are the mirror of the even ones: leg 1 = [-hi, -lo]. */
#define CERTIFIED_LO_EVEN (-2.36990)
#define CERTIFIED_HI_EVEN 2.00954
static void the_certified_envelope_is_pinned_and_the_odd_legs_mirror_it(void) {
    double lo0, hi0, lo1, hi1;
    fw_q_range(&w.f, 0, &lo0, &hi0);
    fw_q_range(&w.f, 1, &lo1, &hi1);
    CHECK(fabs(lo0 - CERTIFIED_LO_EVEN) < 1e-9 && fabs(hi0 - CERTIFIED_HI_EVEN) < 1e-9);
    CHECK(fabs(lo1 + CERTIFIED_HI_EVEN) < 1e-9 && fabs(hi1 - (-CERTIFIED_LO_EVEN)) < 1e-9);
    CHECK(fabs(lo1 + hi0) < 1e-12 && fabs(hi1 + lo0) < 1e-12); /* leg 1 == -reverse(leg 0), whatever the constants */
}

static void the_envelope_edges_are_inside_and_the_mirror_legs_mirror(void) {
    double q[FW_N] = {1.5, -1.5, 1.5, -1.5, 1.5, -1.5}, r[FW_N], cur[FW_N];
    on();
    for (int k = 0; k < 100; k++) send(q, k); /* walks there at the slew limit: 1.5 rad takes 74 frames; constant q, no accel fault */
    CHECK(w.f.state == FW_ON && w.f.usb_slewed > 0);
    for (int i = 0; i < FW_N; i++) CHECK(fabs(w.f.leg[i].cmd - q[i]) < 1e-12);
    for (int i = 0; i < FW_N; i++) { /* the other edge of each leg's range */
        double lo, hi;
        fw_q_range(&w.f, i, &lo, &hi);
        r[i] = q[i] > 0 ? lo : hi;
    }
    int k = 100, steps = 640; /* smooth 0.8 s half-cosine across the full span (peak ~1,710 deg/s^2 < FW_ACCEL_LIM) */
    for (int j = 1; j <= steps; j++, k++) {
        double s = 0.5 * (1.0 - cos(M_PI * j / steps));
        for (int i = 0; i < FW_N; i++) cur[i] = q[i] + (r[i] - q[i]) * s;
        send(cur, k);
    }
    CHECK(w.f.state == FW_ON);
    for (int i = 0; i < FW_N; i++) CHECK(fabs(w.f.leg[i].cmd - r[i]) < 1e-12);
}

static void a_speed_above_certified_slew_within_accel_is_cut_and_counted_not_a_fault(void) {
    double q[FW_N];
    on();
    zeros(q);
    q[0] = -2.0;
    for (int k = 0; k < 140; k++) send(q, k); /* walks to -2.0 rad and holds there */
    CHECK(w.f.state == FW_ON && fabs(w.f.leg[0].cmd + 2.0) < 1e-12);
    uint32_t slewed0 = w.f.usb_slewed;
    /* accelerate at 80 rad/s^2 (~4,584 deg/s^2 < FW_ACCEL_LIM) past FW_SLEW (~16.36 rad/s): slew clips the excess speed without faulting */
    double dt = 1.25e-3, acc = 80.0, v = 0.0, pos = -2.0;
    int k = 140;
    for (int j = 0; j < 180; j++, k++) {
        v += acc * dt;
        pos += v * dt;
        q[0] = pos;
        double prev = w.f.leg[0].cmd;
        send(q, k);
        CHECK(w.f.state == FW_ON && fabs(w.f.leg[0].cmd - prev) <= FW_SLEW(0) * dt + 1e-12);
    }
    CHECK(w.f.state == FW_ON && w.f.usb_slewed > slewed0);
}

static void the_first_target_after_enable_walks_from_the_held_pose(void) {
    double q[FW_N];
    on();
    zeros(q);
    q[2] = -1.0; /* far from the held pose, inside the envelope */
    send(q, 0);
    CHECK(w.f.state == FW_ON && fabs(w.f.leg[2].cmd + FW_SLEW(2) * FW_SLEW_DT) < 1e-9); /* a bounded first step, not the jump */
    CHECK(fabs(w.f.leg[2].target - fw_motor(&w.f, 2, w.f.leg[2].cmd)) < 1e-12);
}

/* a resume from a fault (fw_admit_reset in power_enable) takes the measured pose as the slew base and the
 * acceleration reference: the first TARGET after it walks from where the machine stands, not from the
 * command the fault interrupted */
static void the_first_target_after_a_resume_walks_from_the_measured_pose(void) {
    double q[FW_N];
    on();
    zeros(q);
    q[2] = 0.5;
    for (int i = 0; i < FW_N; i++) b.d[i].frozen = true; /* the drives stand: command and measured pose part */
    for (int k = 0; k < 60; k++) send(q, k);
    CHECK(w.f.state == FW_ON && fabs(w.f.leg[2].cmd - 0.5) < 1e-9 && fabs(w.f.leg[2].q) < 0.01);
    fw_fail(&w.f, "a fault that holds the drives", false);
    CHECK(fw_power(&w.f, w.now, FW_POWER_ENABLE)); /* resume where it stands */
    CHECK(w.f.state == FW_ON);
    send(q, 60);
    CHECK(w.f.state == FW_ON && fabs(w.f.leg[2].cmd - FW_SLEW(2) * FW_SLEW_DT) < 1e-9); /* one bounded step from the measured pose */
    send(q, 61);
    CHECK(w.f.leg[2].cmd < 0.5 && w.f.state == FW_ON); /* still walking there */
}

static void a_late_or_replayed_frame_is_dropped_and_does_not_feed_the_watchdog(void) {
    double q[FW_N];
    on();
    zeros(q);
    for (int k = 10; k < 14; k++) send(q, k);
    uint32_t late = w.f.usb_late;
    double t0 = w.f.usb_t;
    for (int k = 0; k < 400; k++) { /* a host stuck replaying one old frame: 500 ms of it */
        fw_usb(&w.f, w.now, q, tag_of(12), true);
        ud_run(&w, &b, w.now + 1.25e-3);
    }
    CHECK(w.f.usb_late > late + 150 && w.f.usb_t == t0); /* (counted all through: it is no sign the host is alive) */
    CHECK(w.f.state == FW_ON && w.f.host_quiet); /* the host is quiet, holding... */
    for (int k = 0; k < 5000; k++) { /* ...and however long the replay goes on it stays held: never released (#953) */
        fw_usb(&w.f, w.now, q, tag_of(12), true);
        ud_run(&w, &b, w.now + 1.25e-3);
    }
    CHECK(w.f.state == FW_ON && w.f.host_quiet && w.f.usb_t == t0);
}

static void the_f5_field_is_never_sent_a_count_it_cannot_hold(void) {
    on();
    fw_f5(&w.f, 0, 1e9);
    a_fault("leg 0: F5 target");
    CHECK(w.f.f5_clipped == 0); /* (the fault holds the targets it has: nothing clipped went out) */
    on();
    fw_f5(&w.f, 1, NAN);
    a_fault("leg 1: F5 target");
    CHECK(w.f.f5_clipped == 0);
}

static void two_playout_frames_a_microsecond_apart_do_not_extrapolate_a_huge_rate(void) {
    fw_play p;
    double q[FW_N] = {0}, out, qd;
    fw_play_init(&p);
    fw_play_put(&p, 0.0, 1.0, q);
    q[0] = 0.1;
    fw_play_put(&p, 0.0, 1.000001, q);
    fw_play_curve(&p, 0, 1.000001 + FW_QUAD, &out, &qd);
    CHECK(fabs(qd) <= 0.1 / FW_PLAY_DT + 1e-9); /* the rate is the step over the floor, not over a microsecond */
    CHECK(fabs(out) < 0.1 + 0.1 / FW_PLAY_DT * FW_QUAD + 1e-9);
}

static void a_host_clock_that_starts_again_moves_the_playout_offset_but_a_latency_spike_does_not(void) {
    fw_play p;
    double q[FW_N] = {0};
    fw_play_init(&p);
    fw_play_put(&p, 80.0, 5.0, q);
    CHECK(fabs(p.off - 75.0) < 1e-9);
    fw_play_put(&p, 80.01, 5.01 - 0.5, q); /* half a second late: latency, the minimum stays */
    CHECK(fabs(p.off - 75.0) < 1e-3);
    fw_play_put(&p, 90.0, 2.0, q); /* a new host session: its tags from 0 again, 8 s after */
    CHECK(fabs(p.off - 88.0) < 1e-9); /* (a leak of 200 us/s would keep 75 s for hours: hold, not playout) */
    fw_play_put(&p, 90.01, 2.01, q);
    CHECK(fabs(p.off - 88.0) < 1e-6);
}

/* #1116: a frame that arrives past FW_PLAY_AGE after the host made it is a backlog. Before, one 1 s late was taken as a new host clock (the
 * offset moved to it) and the stale pose played as the present */
static void a_backlog_is_dropped_and_not_taken_as_a_new_host_clock(void) {
    double q[FW_N];
    on();
    zeros(q);
    int k = 0;
    for (; k < 40; k++) send(q, k);
    double off = w.f.play.off, t0 = w.f.usb_t;
    uint32_t late = w.f.usb_late;
    ud_run(&w, &b, w.now + 5.0); /* the host is held 5 s (a starved computer: #1109) */
    CHECK(w.f.host_quiet);
    q[2] = 0.3; /* the pose it meant 5 s ago */
    CHECK(!fw_usb(&w.f, w.now, q, tag_of(k), true)); /* a 5 s old frame: dropped, not counted... */
    CHECK(w.f.usb_late == late + 1 && w.f.usb_t == t0 && w.f.host_quiet && w.f.play.off == off); /* ...no sign of life, and the offset is the old one */
    int stale = 0;
    for (int j = 1; j < 100; j++) stale += !fw_usb(&w.f, w.now, q, tag_of(k + j), true); /* its backlog, delivered at once */
    CHECK(stale >= 99 && w.f.host_quiet && w.f.play.off == off && fabs(w.f.leg[2].cmd) < 1e-9); /* none taken: the machine stays held, nothing walks to 0.3 */
    zeros(q);
    CHECK(!fw_usb(&w.f, w.now, q, tag_of(k + 4000), true) && w.f.host_quiet); /* a frame of now is current, but the hold stands until a MOTION (SC3, #1199) */
    CHECK(fw_motion(&w.f, w.now, w.f.quiet_n) && fw_usb(&w.f, w.now, q, tag_of(k + 4001), true) && !w.f.host_quiet); /* after it, the frame of now is taken */
}

static void the_return_value_is_what_tgt_counts(void) {
    double q[FW_N];
    on();
    zeros(q);
    CHECK(fw_usb(&w.f, w.now, q, tag_of(0), true)); /* taken */
    CHECK(!fw_usb(&w.f, w.now, q, tag_of(0), true) && w.f.usb_late == 1); /* replayed: not counted */
    q[1] = NAN;
    CHECK(!fw_usb(&w.f, w.now, q, tag_of(1), true) && w.f.usb_rejected == 1 && w.f.state == FW_FAULT); /* refused: not counted, a fault */
    q[1] = 0.0;
    CHECK(fw_usb(&w.f, w.now, q, tag_of(2), true)); /* a state that ignores the host still hears it: the host's deaf check */
    CHECK(w.f.usb_late == 1 && w.f.usb_rejected == 1);
}

static void the_playout_never_extrapolates_past_the_certified_range(void) {
    double q[FW_N], hi = FW_Q_HI_EVEN, dt = 1.25e-3, acc = 80.0;
    int k = 0, ramp_n = 120, cruise_n = 40;
    double v_cruise = acc * ramp_n * dt; /* 12.0 rad/s (< FW_SLEW); acc = 80 rad/s^2 (~4,584 deg/s^2 < FW_ACCEL_LIM) */
    double q0 = hi - acc * dt * dt * (ramp_n * (ramp_n + 1) / 2) - cruise_n * v_cruise * dt;
    on();
    for (int i = 0; i < FW_N; i++) q[i] = i % 2 ? -0.2 : 0.0; /* (odd legs mirrored: their range is the other way up) */
    q[0] = q0;
    for (; k < 60; k++) send(q, k); /* leg 0 walks to q0 and holds */
    /* accelerate smoothly at 80 rad/s^2 to 12 rad/s, then hold constant 12 rad/s to the very edge of its range:
     * under FW_SLEW and FW_ACCEL_LIM, no cut, no fault. The final steps are equal so the edge is reached at full rate (ut_playout.c). */
    double v = 0.0, pos = q0;
    uint32_t slewed0 = w.f.usb_slewed;
    for (int j = 0; j < ramp_n; j++, k++) {
        v += acc * dt;
        pos += v * dt;
        q[0] = pos;
        send(q, k);
    }
    CHECK(v_cruise * dt < FW_SLEW(0) * dt);
    for (int j = 1; j <= cruise_n; j++, k++) {
        q[0] = j == cruise_n ? hi : pos + v_cruise * dt * j;
        send(q, k);
    }
    CHECK(w.f.usb_slewed == slewed0); /* the ramp itself is never cut */
    CHECK(w.f.state == FW_ON && fabs(w.f.leg[0].cmd - hi) < 1e-9);
    int n0 = w.n;
    ud_run(&w, &b, w.now + 0.02); /* the host goes quiet: the playout carries on from the last frames, up to 25 ms */
    int32_t most = INT32_MIN, edge = (int32_t)can42d_quant(fw_motor(&w.f, 0, hi));
    for (int i = n0; i < w.n; i++)
        if (w.fr[i].id == 1 && w.fr[i].d[0] == 0xF5) {
            int32_t counts = (int32_t)(((uint32_t)w.fr[i].d[4] << 16 | (uint32_t)w.fr[i].d[5] << 8 | w.fr[i].d[6]) << 8) >> 8;
            if (counts > most) most = counts;
        }
    CHECK(most <= edge && most >= edge - 400); /* held at the edge, not carried 0.2 rad past it (it did reach it) */
    CHECK(w.f.state == FW_ON);
}

static void crank_accel_4900_deg_s2_passes(void) {
    double q[FW_N], dt = 1.25e-3, acc = 4900.0 * FW_TWO_PI / 360.0;
    on();
    zeros(q);
    for (int k = 0; k < 50; k++) {
        double t = k * dt;
        q[0] = 0.5 * acc * t * t;
        q[1] = -0.5 * acc * t * t;
        CHECK(fw_usb(&w.f, w.now, q, tag_of(k), true));
        ud_run(&w, &b, w.now + dt);
    }
    CHECK(w.f.state == FW_ON && w.f.usb_accel == 0 && w.f.usb_rejected == 0);
    CHECK(fabs(w.f.leg[0].cmd - q[0]) < 1e-12 && fabs(w.f.leg[1].cmd - q[1]) < 1e-12);
}

static void crank_accel_6000_deg_s2_faults_holds_and_counts(void) {
    double q[FW_N], dt = 1.25e-3, acc = 6000.0 * FW_TWO_PI / 360.0;
    on();
    zeros(q);
    for (int k = 0; k < 4; k++) send(q, k); /* establish v = 0 reference */
    double prev_cmd = w.f.leg[2].cmd;
    int at = w.n;
    q[2] = acc * dt * dt; /* v goes 0 -> acc*dt over dt => second divided difference = 6,000 deg/s^2 */
    CHECK(!fw_usb(&w.f, w.now, q, tag_of(4), true));
    a_fault("TARGET: leg 2 crank acceleration");
    CHECK(w.f.usb_accel == 1 && w.f.usb_rejected == 1 && w.f.leg[2].cmd == prev_cmd);
    ud_run(&w, &b, w.now + 0.3);
    CHECK(w.f.state == FW_FAULT);
    for (int i = 0; i < FW_N; i++) {
        CHECK(w.f.leg[i].drive == DV_ON && b.d[i].enabled); /* held enabled, never released */
        for (int j = at; j < w.n; j++) CHECK(!(w.fr[j].id == i + 1 && (w.fr[j].d[0] == 0xF3 || w.fr[j].d[0] == 0xF7)));
    }
}

static void crank_accel_non_uniform_dt_uses_average_interval(void) {
    /* Exact quadratic q(t) = 0.5 * a * t^2 has second divided difference == a on any uneven grid (guard_reading). */
    static const double dts[] = {1.25e-3, 2.5e-3, 1.25e-3, 3.75e-3, 1.25e-3, 2.0e-3};
    double q[FW_N];
    for (int pass = 0; pass < 2; pass++) {
        double a_deg = pass == 0 ? 4900.0 : 5100.0;
        double acc = a_deg * FW_TWO_PI / 360.0, t = 0.0;
        on();
        zeros(q);
        CHECK(fw_usb(&w.f, w.now, q, 10.0, true));
        ud_run(&w, &b, w.now + 1.25e-3);
        bool ok = true;
        for (size_t j = 0; j < sizeof dts / sizeof dts[0]; j++) {
            t += dts[j];
            q[3] = 0.5 * acc * t * t;
            ok = fw_usb(&w.f, w.now, q, 10.0 + t, true);
            ud_run(&w, &b, w.now + dts[j]);
            if (!ok) break;
        }
        if (pass == 0) CHECK(ok && w.f.state == FW_ON && w.f.usb_accel == 0);
        else {
            CHECK(!ok && w.f.usb_accel == 1);
            a_fault("TARGET: leg 3 crank acceleration");
        }
    }
}

static void crank_accel_resets_after_enable_admit_reset_and_host_quiet(void) {
    double q[FW_N], dt = 1.25e-3, step = 6000.0 * FW_TWO_PI / 360.0 * dt * dt;
    /* 1. First two targets after Enable only set the velocity reference; 3rd over limit faults */
    on();
    zeros(q);
    q[0] = 0.05;
    CHECK(fw_usb(&w.f, w.now, q, tag_of(0), true) && w.f.state == FW_ON);
    ud_run(&w, &b, w.now + dt);
    q[0] = 0.06; /* 8 rad/s = 458 deg/s in 1.25 ms: allowed as 2nd frame establishing velocity */
    CHECK(fw_usb(&w.f, w.now, q, tag_of(1), true) && w.f.state == FW_ON);
    ud_run(&w, &b, w.now + dt);
    CHECK(!fw_usb(&w.f, w.now, q, tag_of(2), true) && w.f.usb_accel == 1); /* 3rd frame stops abruptly: faults */
    a_fault("TARGET: leg 0 crank acceleration");
    /* 2. fw_admit_reset resets the velocity reference: next two frames do not trip, 3rd over limit does */
    on();
    zeros(q);
    for (int k = 0; k < 4; k++) send(q, k);
    fw_admit_reset(&w.f);
    q[4] = 0.0;
    CHECK(fw_usb(&w.f, w.now, q, tag_of(10), true) && w.f.state == FW_ON);
    ud_run(&w, &b, w.now + dt);
    q[4] = step; /* 2nd frame after reset: establishes velocity without faulting */
    CHECK(fw_usb(&w.f, w.now, q, tag_of(11), true) && w.f.state == FW_ON);
    ud_run(&w, &b, w.now + dt);
    q[4] = step; /* 3rd frame drops velocity back to 0 => 6,000 deg/s^2 fault */
    CHECK(!fw_usb(&w.f, w.now, q, tag_of(12), true) && w.f.usb_accel == 1);
    a_fault("TARGET: leg 4 crank acceleration");
    /* 3. host_quiet recovery (its MOTION) resets the velocity reference: first two frames back do not trip, 3rd over limit does */
    on();
    zeros(q);
    for (int k = 0; k < 4; k++) send(q, k);
    ud_run(&w, &b, w.now + 0.35);
    CHECK(w.f.state == FW_ON && w.f.host_quiet);
    int k0 = 400; /* host clock ran on past the quiet gap */
    q[5] = 0.02;
    CHECK(fw_motion(&w.f, w.now, w.f.quiet_n) && !w.f.host_quiet); /* the hold ends by the host's MOTION (SC3, #1199) */
    CHECK(fw_usb(&w.f, w.now, q, tag_of(k0), true) && !w.f.host_quiet && w.f.state == FW_ON);
    ud_run(&w, &b, w.now + dt);
    q[5] = 0.02 + step;
    CHECK(fw_usb(&w.f, w.now, q, tag_of(k0 + 1), true) && w.f.state == FW_ON);
    ud_run(&w, &b, w.now + dt);
    q[5] = 0.02 + step; /* 3rd frame back drops velocity to 0 => 6,000 deg/s^2 fault */
    CHECK(!fw_usb(&w.f, w.now, q, tag_of(k0 + 2), true) && w.f.usb_accel == 1);
    a_fault("TARGET: leg 5 crank acceleration");
}

/* ---- What the host's tag spacing does to the acceleration guard (#1433, #1448, #1463) ----
 * The guard reads the second divided difference of the TARGET angles over their tags. Three facts, each measured on the real core:
 *  1. A pose held constant reads 0 deg/s^2 whatever the tags do (jitter, near-duplicate gaps): the hub's Enable-time targets are a constant q
 *     on a tag spacing of 0.7-1.8 ms (jobs 31800: dq < 5e-7 deg over 40 targets, dt_us 671..1837).
 *  2. One step of q at the third target after Enable trips at delta = A_LIM * dt * dt_avg: 0.0078 deg at 1.25 ms, 4x smaller at half the dt,
 *     so a read that moves by about 0.01 deg between two ticks is enough (6,080 deg/s^2 in job 31403).
 *  3. A smooth pose at A_PLAN, sent as f32 (the wire's width) at the tag's time, reads under A_LIM for every gap >= 625 us, and trips on gaps of
 *     a few us where one f32 step of q divided by gap * dt_avg is the whole second difference (#1463). */
static uint32_t lcg_state = 12345u;
static double rnd01(void) {
    lcg_state = lcg_state * 1664525u + 1013904223u;
    return (double)(lcg_state >> 8) / (double)(1u << 24);
}

#define SWEEP_N 12
/* one Enable-to-fault run: `n` targets whose tag gaps are `gap_us[k]`, q[3] = q0 + a t^2 / 2 at the tag's time (a in rad/s^2; a == 0 is a held pose),
 * every angle cast to f32 when `f32`. true when the guard faulted */
static bool sweep_run(const double *gap_us, int n, double a, double q0, bool f32) {
    double q[FW_N], tu = 0.0;
    on();
    for (int k = 0; k < n; k++) {
        tu += gap_us[k];
        double t = tu * 1e-6; /* the tag's time, whole us: 10.0 + tu * 1e-6 */
        for (int i = 0; i < FW_N; i++) q[i] = 0.1 * i;
        q[3] = q0 + 0.5 * a * t * t;
        if (f32) for (int i = 0; i < FW_N; i++) q[i] = (double)(float)q[i];
        double tag = 10.0 + tu * 1e-6;
        fw_usb(&w.f, w.now, q, tag, true);
        ud_run(&w, &b, w.now + gap_us[k] * 1e-6);
        if (w.f.state == FW_FAULT) return true;
    }
    return false;
}

static void a_held_pose_reads_zero_acceleration_whatever_the_tag_spacing(void) {
    double gaps[40];
    static const double jit[] = {100.0, 500.0, 1200.0};
    for (size_t j = 0; j < sizeof jit / sizeof jit[0]; j++)
        for (int rep = 0; rep < 2; rep++) {
            for (int k = 0; k < 40; k++) {
                gaps[k] = 1250.0 + jit[j] * (2.0 * rnd01() - 1.0);
                if (k % 7 == 3) gaps[k] = 1.0 + 19.0 * rnd01(); /* a near-duplicate tag, 1-20 us after the last */
                gaps[k] = floor(gaps[k] + 0.5);
                if (gaps[k] < 1.0) gaps[k] = 1.0;
            }
            CHECK(!sweep_run(gaps, 40, 0.0, 0.3, true) && w.f.usb_accel == 0);
        }
}

/* the step that trips, from the arithmetic of accel_check: T1 = T2 = q0, T3 = q0 + delta, so dv = delta / dt3 and the guard reads
 * delta / (dt3 * (dt3 + dt2) / 2) against FW_ACCEL_LIM */
static void one_step_at_the_third_target_trips_at_a_dt_dependent_threshold(void) {
    static const double dt_us[] = {625.0, 1250.0, 1875.0};
    for (size_t j = 0; j < sizeof dt_us / sizeof dt_us[0]; j++) {
        double dt = dt_us[j] * 1e-6, lim = FW_ACCEL_LIM_RAD(2) * dt * dt; /* dt3 == dt2 */
        for (int pass = 0; pass < 2; pass++) {
            double q[FW_N];
            on();
            zeros(q);
            fw_usb(&w.f, w.now, q, 10.0, true);
            ud_run(&w, &b, w.now + dt);
            fw_usb(&w.f, w.now, q, 10.0 + dt, true);
            ud_run(&w, &b, w.now + dt);
            q[2] = pass == 0 ? 0.98 * lim : 1.02 * lim;
            bool ok = fw_usb(&w.f, w.now, q, 10.0 + 2 * dt, true);
            if (pass == 0) CHECK(ok && w.f.state == FW_ON);
            else {
                CHECK(!ok && w.f.usb_accel == 1);
                a_fault("TARGET: leg 2 crank acceleration");
            }
        }
        printf("  one step trips above %.5f deg at a tag gap of %.0f us\n", lim * 180.0 / 3.14159265358979323846, dt_us[j]);
    }
}

static void a_smooth_pose_in_f32_trips_only_on_tags_a_few_us_apart(void) {
    static const double gap_us[] = {3.0, 7.0, 20.0, 100.0, 300.0, 625.0, 750.0};
    double a = 4943.0 * 3.14159265358979323846 / 180.0; /* A_PLAN (host/safety/accel.py): the plan the host certifies */
    for (size_t j = 0; j < sizeof gap_us / sizeof gap_us[0]; j++) {
        int trips = 0, runs = 12;
        for (int p = 0; p < runs; p++) {
            double gaps[SWEEP_N] = {1250, 1250, 1250, 1250, gap_us[j], 1250, 1250, 1250, 1250, 1250, 1250, 1250};
            trips += sweep_run(gaps, SWEEP_N, a, 0.2 + 1.5 * rnd01(), true);
        }
        printf("  f32 pose at A_PLAN, one tag %.0f us after the last: %d of %d runs tripped\n", gap_us[j], trips, runs);
        if (gap_us[j] >= 625.0) CHECK(trips == 0);
    }
    /* the same sweep in doubles: the arithmetic of a smooth pose at its tag's time is exact at any gap, so f32 is the whole effect */
    for (size_t j = 0; j < 3; j++) {
        int trips = 0;
        for (int p = 0; p < 12; p++) {
            double gaps[SWEEP_N] = {1250, 1250, 1250, 1250, gap_us[j], 1250, 1250, 1250, 1250, 1250, 1250, 1250};
            trips += sweep_run(gaps, SWEEP_N, a, 0.2 + 1.5 * rnd01(), false);
        }
        printf("  double pose at A_PLAN, one tag %.0f us after the last: %d of %d runs tripped\n", gap_us[j], trips, 12);
    }
}

/* jittered tags alone (no near-duplicate): the smallest jitter that crosses A_LIM for a smooth f32 pose at A_PLAN */
static void tag_jitter_alone_does_not_cross_the_limit_up_to_500_us(void) {
    double a = 4943.0 * 3.14159265358979323846 / 180.0;
    static const double jits[] = {100.0, 300.0, 500.0, 1000.0, 1200.0};
    for (size_t jj = 0; jj < sizeof jits / sizeof jits[0]; jj++) {
        double jit = jits[jj];
        int trips = 0, runs = 12;
        for (int p = 0; p < runs; p++) {
            double gaps[SWEEP_N];
            for (int k = 0; k < SWEEP_N; k++) {
                gaps[k] = floor(1250.0 + jit * (2.0 * rnd01() - 1.0) + 0.5);
                if (gaps[k] < 1.0) gaps[k] = 1.0;
            }
            trips += sweep_run(gaps, SWEEP_N, a, 0.2 + 1.5 * rnd01(), true);
        }
        printf("  f32 pose at A_PLAN, tag jitter +-%.0f us: %d of %d runs tripped\n", jit, trips, runs);
        if (jit <= 500.0) CHECK(trips == 0);
    }
}

void ut_admit(void) {
    CHECK(fabs(FW_SLEW(0) - 16.362461737446838) < 1e-12); /* rad/s: 2500 motor rpm through 16 */
    the_certified_envelope_is_pinned_and_the_odd_legs_mirror_it();
    the_return_value_is_what_tgt_counts();
    a_backlog_is_dropped_and_not_taken_as_a_new_host_clock();
    the_playout_never_extrapolates_past_the_certified_range();
    nan_inf_huge_and_out_of_envelope_are_faults_with_the_reason();
    the_envelope_edges_are_inside_and_the_mirror_legs_mirror();
    a_speed_above_certified_slew_within_accel_is_cut_and_counted_not_a_fault();
    the_first_target_after_enable_walks_from_the_held_pose();
    the_first_target_after_a_resume_walks_from_the_measured_pose();
    a_late_or_replayed_frame_is_dropped_and_does_not_feed_the_watchdog();
    the_f5_field_is_never_sent_a_count_it_cannot_hold();
    two_playout_frames_a_microsecond_apart_do_not_extrapolate_a_huge_rate();
    a_host_clock_that_starts_again_moves_the_playout_offset_but_a_latency_spike_does_not();
    crank_accel_4900_deg_s2_passes();
    crank_accel_6000_deg_s2_faults_holds_and_counts();
    crank_accel_non_uniform_dt_uses_average_interval();
    crank_accel_resets_after_enable_admit_reset_and_host_quiet();
    a_held_pose_reads_zero_acceleration_whatever_the_tag_spacing();
    one_step_at_the_third_target_trips_at_a_dt_dependent_threshold();
    a_smooth_pose_in_f32_trips_only_on_tags_a_few_us_apart();
    tag_jitter_alone_does_not_cross_the_limit_up_to_500_us();
}
#else
UT_NOT_RUN(ut_admit, "six legs (the Stewart's numbers)")
#endif
