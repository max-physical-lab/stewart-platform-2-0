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

static void nan_inf_huge_and_out_of_envelope_are_faults_with_the_reason(void) {
    double q[FW_N];
    struct { int leg; double v; const char *what; } cases[] = {
        {1, NAN, "TARGET: q[1] is not finite"}, {3, INFINITY, "TARGET: q[3] is not finite"}, {0, -INFINITY, "TARGET: q[0] is not finite"},
        {2, 1e9, "TARGET: q[2] = 1000000000.000 rad is outside"}, {0, 2.7, "TARGET: q[0] = 2.700 rad is outside [-2.634, 1.636]"},
        {1, -2.0, "TARGET: q[1] = -2.000 rad is outside [-1.636, 2.634]"}, {4, -2.7, "TARGET: q[4] = -2.700 rad is outside"},
    };
    for (size_t c = 0; c < sizeof cases / sizeof cases[0]; c++) {
        on();
        zeros(q);
        for (int k = 0; k < 4; k++) send(q, k);
        double held = w.f.leg[cases[c].leg].target;
        q[cases[c].leg] = cases[c].v;
        send(q, 4);
        a_fault(cases[c].what);
        CHECK(w.f.leg[cases[c].leg].target == held); /* the last admitted target stays: not the bad one */
    }
}

static void the_envelope_edges_are_inside_and_the_mirror_legs_mirror(void) {
    double q[FW_N] = {1.5, -1.5, 1.5, -1.5, 1.5, -1.5};
    on();
    for (int k = 0; k < 100; k++) send(q, k); /* walks there at the slew limit: 1.5 rad takes 74 frames; no fault on the way */
    CHECK(w.f.state == FW_ON && w.f.usb_slewed > 0);
    for (int i = 0; i < FW_N; i++) CHECK(fabs(w.f.leg[i].cmd - q[i]) < 1e-12);
    double r[FW_N] = {-2.6, 2.6, -2.6, 2.6, -2.6, 2.6}; /* the other edge of each */
    for (int k = 100; k < 350; k++) send(r, k);
    CHECK(w.f.state == FW_ON && fabs(w.f.leg[0].cmd + 2.6) < 1e-12 && fabs(w.f.leg[1].cmd - 2.6) < 1e-12);
}

static void a_step_jump_is_cut_to_the_certified_speed_and_counted_not_a_fault(void) {
    double q[FW_N];
    on();
    zeros(q);
    for (int k = 0; k < 4; k++) send(q, k);
    q[0] = 1.0;
    send(q, 4); /* 1.25 ms after the last: at most FW_SLEW * 1.25 ms */
    double step = FW_SLEW * 1.25e-3;
    CHECK(w.f.state == FW_ON && w.f.usb_slewed == 1 && fabs(w.f.leg[0].cmd - step) < 1e-9);
    for (int k = 5; k < 200; k++) send(q, k);
    CHECK(w.f.state == FW_ON && fabs(w.f.leg[0].cmd - 1.0) < 1e-12); /* and it got there */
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
    CHECK(w.f.usb_late > late + 150 && w.f.usb_t == t0); /* (counted until the 250 ms of it faulted the machine) */
    CHECK(w.f.state == FW_FAULT && strstr(w.f.fault, "host silent") != NULL);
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

void ut_admit(void) {
    nan_inf_huge_and_out_of_envelope_are_faults_with_the_reason();
    the_envelope_edges_are_inside_and_the_mirror_legs_mirror();
    a_step_jump_is_cut_to_the_certified_speed_and_counted_not_a_fault();
    the_first_target_after_enable_walks_from_the_held_pose();
    a_late_or_replayed_frame_is_dropped_and_does_not_feed_the_watchdog();
    the_f5_field_is_never_sent_a_count_it_cannot_hold();
    two_playout_frames_a_microsecond_apart_do_not_extrapolate_a_huge_rate();
}
