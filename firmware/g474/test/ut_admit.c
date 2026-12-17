/* What a TARGET may ask (fw_admit.c, B6): NaN, Inf, a huge angle, an angle out of the certified envelope are faults with the
 * reason in the STATUS text and the targets held; a step faster than the host's certified speed is cut and counted; the
 * first TARGET after Enable walks from the held pose; a late or replayed frame neither moves the platform nor feeds the
 * silence watchdog; the F5 field cannot be sent a count it cannot hold; two playout frames a microsecond apart do not
 * extrapolate a huge rate. */
#include <string.h>

#include "ut.h"
#include "ut_drive.h"

static uw w;
static ubus b;

static void on(void) { /* a booted machine, enabled and ON */
    memset(&b, 0, sizeof b);
    uw_init_cfg(&w, true);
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
    fw_q_range(leg, &lo, &hi);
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
    fw_q_range(0, &lo0, &hi0);
    fw_q_range(1, &lo1, &hi1);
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
        fw_q_range(i, &lo, &hi);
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
        CHECK(w.f.state == FW_ON && fabs(w.f.leg[0].cmd - prev) <= FW_SLEW * dt + 1e-12);
    }
    CHECK(w.f.state == FW_ON && w.f.usb_slewed > slewed0);
}

static void the_first_target_after_enable_walks_from_the_held_pose(void) {
    double q[FW_N];
    on();
    zeros(q);
    q[2] = -1.0; /* far from the held pose, inside the envelope */
    send(q, 0);
    CHECK(w.f.state == FW_ON && fabs(w.f.leg[2].cmd + FW_SLEW * FW_SLEW_DT) < 1e-9); /* a bounded first step, not the jump */
    CHECK(fabs(w.f.leg[2].target - fw_motor(&w.f, 2, w.f.leg[2].cmd)) < 1e-12);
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
    CHECK(!fw_usb(&w.f, w.now, q, tag_of(k + 4000), true) && w.f.host_quiet); /* a current tag cannot restart the old motion */
    CHECK(!fw_resume_motion(&w.f, w.now, w.f.quiet_n - 1));
    CHECK(fw_resume_motion(&w.f, w.now, w.f.quiet_n));
    CHECK(!fw_usb(&w.f, w.now, q, tag_of(k + 4000), true)); /* previous epoch, after the rearm */
    CHECK(fw_usb_epoch(&w.f, w.now, q, tag_of(k + 4000), true, w.f.quiet_n) && !w.f.host_quiet);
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
    CHECK(v_cruise * dt < FW_SLEW * dt);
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
    /* 3. host_quiet recovery resets the velocity reference: first two frames back do not trip, 3rd over limit does */
    on();
    zeros(q);
    for (int k = 0; k < 4; k++) send(q, k);
    ud_run(&w, &b, w.now + 0.35);
    CHECK(w.f.state == FW_ON && w.f.host_quiet);
    int k0 = 400; /* host clock ran on past the quiet gap */
    uint32_t epoch = w.f.quiet_n;
    CHECK(fw_resume_motion(&w.f, w.now, epoch));
    q[5] = 0.02;
    CHECK(fw_usb_epoch(&w.f, w.now, q, tag_of(k0), true, epoch) && !w.f.host_quiet && w.f.state == FW_ON);
    ud_run(&w, &b, w.now + dt);
    q[5] = 0.02 + step;
    CHECK(fw_usb_epoch(&w.f, w.now, q, tag_of(k0 + 1), true, epoch) && w.f.state == FW_ON);
    ud_run(&w, &b, w.now + dt);
    q[5] = 0.02 + step; /* 3rd frame back drops velocity to 0 => 6,000 deg/s^2 fault */
    CHECK(!fw_usb_epoch(&w.f, w.now, q, tag_of(k0 + 2), true, epoch) && w.f.usb_accel == 1);
    a_fault("TARGET: leg 5 crank acceleration");
}

void ut_admit(void) {
    the_certified_envelope_is_pinned_and_the_odd_legs_mirror_it();
    the_return_value_is_what_tgt_counts();
    a_backlog_is_dropped_and_not_taken_as_a_new_host_clock();
    the_playout_never_extrapolates_past_the_certified_range();
    nan_inf_huge_and_out_of_envelope_are_faults_with_the_reason();
    the_envelope_edges_are_inside_and_the_mirror_legs_mirror();
    a_speed_above_certified_slew_within_accel_is_cut_and_counted_not_a_fault();
    the_first_target_after_enable_walks_from_the_held_pose();
    a_late_or_replayed_frame_is_dropped_and_does_not_feed_the_watchdog();
    the_f5_field_is_never_sent_a_count_it_cannot_hold();
    two_playout_frames_a_microsecond_apart_do_not_extrapolate_a_huge_rate();
    a_host_clock_that_starts_again_moves_the_playout_offset_but_a_latency_spike_does_not();
    crank_accel_4900_deg_s2_passes();
    crank_accel_6000_deg_s2_faults_holds_and_counts();
    crank_accel_non_uniform_dt_uses_average_interval();
    crank_accel_resets_after_enable_admit_reset_and_host_quiet();
}
