/* The two-axis machine without fan, lamp or ESP link (the gimbal): their commands are refused with the reason, what its header
 * states differently from the Stewart's holds (current cap, endless turns, rest speed, check direction, acceleration), and its
 * motor supply, switched by the host after the state this board reports, is ruled as the Stewart's switch is. */
#include <stdlib.h>
#include <string.h>

#include "fw_wire.h"
#include "ut.h"
#include "ut_app_fix.h"
#include "ut_drive.h"
#include "ut_world.h"

#if FW_N == 2 && !FW_FAN && !FW_LIGHT && !FW_ESP
static uw w;

static void refused(const uint8_t *body, size_t n, const char *why) {
    ua_start_link(FW_RESET_POWER, false, true); /* (a port that offers an ESP link all the same) */
    ua_send(10.0, body, n, false);
    CHECK(ua_reply_is(0, 7, false, why));
}

static void boards(void) {
    uint8_t b[32] = {WT_FAN, 7, 0, 1, 0};
    refused(b, 5, "fan: no fan on this machine");
    b[0] = WT_LIGHT;
    refused(b, 5, "light: no lamp on this machine");
    refused(b, ua_body_aux(b, 7, "x"), "no ESP link on this machine");
}

static void config_current_and_turns(void) {
    uint8_t addr[FW_N];
    int8_t sign[FW_N];
    int16_t turns[FW_N];
    uint16_t current[FW_N];
    float ref[FW_N];
    for (int i = 0; i < FW_N; i++) addr[i] = (uint8_t)(i + 1), sign[i] = 1, turns[i] = 600, current[i] = FW_CURRENT_MA_CAP + 1, ref[i] = 600.0F;
    uw_init(&w);
    CHECK(!fw_config(&w.f, 0.0, addr, sign, turns, current));
    for (int i = 0; i < FW_N; i++) current[i] = FW_CURRENT_MA_CAP;
    CHECK(fw_config_ref(&w.f, 0.0, addr, sign, turns, current, 3U, ref)); /* 600 motor turns and 95 output turns: past the F5 window, still a pose */
}

static void rest_speed_is_a_motor_speed(void) {
    uw_init(&w);
    w.f.leg[0].qd = 0.04; /* pan: 0.24 motor rad/s */
    CHECK(fw_moving_legs(&w.f, 1U) == 0U);
    w.f.leg[0].qd = 0.06;
    CHECK(fw_moving_legs(&w.f, 1U) == 1U);
}

static void the_check_stroke_has_a_fixed_direction(void) {
    uw_init(&w);
    w.f.cfg.prove = true;
    for (int i = 0; i < FW_N; i++) w.f.leg[i].c = 0.0, w.f.leg[i].target = 0.6; /* above the middle of its range */
    fw_prove_start(&w.f);
    CHECK(w.f.leg[0].pv_way > 0 && w.f.leg[1].pv_way > 0);
}

static void addresses_of_different_gears_are_not_swapped(void) {
    uint8_t addr[FW_N] = {2, 1};
    int8_t sign[FW_N] = {1, 1};
    int16_t turns[FW_N] = {0, 0};
    uint16_t current[FW_N] = {FW_CURRENT_MA_DEFAULT, FW_CURRENT_MA_DEFAULT};
    uw_init(&w);
    CHECK(!fw_config(&w.f, 0.0, addr, sign, turns, current));
}

static void the_first_target_after_an_enable_is_held_to_the_acceleration_limit(int leg, double step, bool taken) {
    uw_init(&w);
    w.f.state = FW_ON;
    w.f.qok_mask = FW_ALL_LEGS;
    for (int i = 0; i < FW_N; i++) w.f.leg[i].q = 0.0;
    fw_admit_reset(&w.f);
    double q[FW_N] = {0.0, 0.0};
    q[leg] = step;
    CHECK(fw_usb(&w.f, 0.01, q, 0.0, false) == taken);
}

/* The supply as it is on this machine: the board says off from every reset; the drives have power only once the host has copied
 * an on to its relay. A powering-up SERVO42D (measured): silent 0.90 s, then 0x3A = 0, 1 from 1.07 s, and at 2.75 s its
 * power-up state: enabled, its count 0. */
static ubus b;

static void board_reset(bool drives_live) {
    memset(&b, 0, sizeof b);
    for (int i = 0; i < FW_N; i++) b.d[i].mute = !drives_live, b.d[i].enabled = drives_live, b.d[i].pos = 5000, b.d[i].frozen = true;
    uw_init(&w);
    fw_supply(&w.f, 0.0, false);
    uw_identity_cal(&w);
}

static void drives_get_power(double at) {
    ud_run(&w, &b, at + 0.9);
    for (int i = 0; i < FW_N; i++) b.d[i].mute = false, b.d[i].enabled = false;
    ud_run(&w, &b, at + 1.07);
    for (int i = 0; i < FW_N; i++) b.d[i].enabled = true;
    ud_run(&w, &b, at + 2.75);
    for (int i = 0; i < FW_N; i++) b.d[i].enabled = true, b.d[i].pos = 0;
    ud_run(&w, &b, at + 7.0);
}

static int sent(int from, int code) {
    int n = 0;
    for (int k = from; k < w.n; k++) n += w.fr[k].d[0] == code;
    return n;
}

/* each drive was told once more to stop sending 0x35 by itself */
static int auto35_offs(void) {
    int n = 0;
    for (int k = 0; k < w.n; k++) n += w.fr[k].d[0] == 0x01 && w.fr[k].d[1] == 0x35 && w.fr[k].d[2] == 0 && w.fr[k].d[3] == 0;
    return n;
}

#define CHECK_BOOTED() CHECK(w.f.state == FW_OFF && !w.f.has_fault && w.f.qok_mask == FW_ALL_LEGS)

static void power_that_comes_long_after_the_config_is_no_fault(double relay_lag) {
    board_reset(false);
    ud_run(&w, &b, 30.0);
    CHECK(w.n == 0 && w.f.unpowered); /* nothing is asked of a drive while the board says off */
    fw_supply(&w.f, w.now, true);
    drives_get_power(w.now + relay_lag);
    CHECK_BOOTED();
    CHECK(auto35_offs() == FW_N);
}

static void off_and_on_again_boots_again_once_the_dwell_has_passed(void) {
    fw_mpwr m;
    char why[160];
    fw_mpwr_init(&m, 0.0);
    CHECK(fw_mpwr_set(&m, FW_MPWR_ON, 10.0, why, sizeof why) && fw_mpwr_set(&m, FW_MPWR_OFF, 20.0, why, sizeof why));
    CHECK(!fw_mpwr_set(&m, FW_MPWR_ON, 20.0 + FW_MPWR_DWELL_S - 0.01, why, sizeof why) && !m.on); /* inside: the board stays off, so does the relay */
    CHECK(fw_mpwr_set(&m, FW_MPWR_ON, 20.0 + FW_MPWR_DWELL_S, why, sizeof why));
    board_reset(false);
    fw_supply(&w.f, w.now, true);
    drives_get_power(w.now);
    CHECK_BOOTED();
    fw_supply(&w.f, w.now, false);
    for (int i = 0; i < FW_N; i++) b.d[i].mute = true;
    CHECK(w.f.qok_mask == 0 && w.f.state == FW_FAULT);
    ud_run(&w, &b, w.now + FW_MPWR_DWELL_S);
    fw_supply(&w.f, w.now, true);
    drives_get_power(w.now);
    CHECK_BOOTED();
}

static void a_board_reset_over_live_drives_moves_nothing_and_takes_them_over_at_on(void) {
    board_reset(true);
    ud_run(&w, &b, 5.0);
    CHECK(w.n == 0 && w.f.unpowered);
    fw_supply(&w.f, w.now, true);
    ud_run(&w, &b, w.now + FW_UP_READY - 0.1);
    CHECK(sent(0, 0xF3) == 0 && sent(0, 0xF5) == 0 && sent(0, 0x92) == 0); /* the wait: asked 0x3A and nothing else */
    ud_run(&w, &b, w.now + 5.0);
    CHECK_BOOTED();
    CHECK(sent(0, 0xF3) == FW_N && sent(0, 0xF5) == 0 && !b.d[0].enabled && !b.d[1].enabled); /* disabled and booted fresh: it no longer holds */
}

static void a_relay_that_does_not_follow_is_a_no_reply_fault_and_reboot_recovers(void) {
    board_reset(false);
    fw_supply(&w.f, w.now, true);
    ud_run(&w, &b, w.now + FW_MPWR_UP_S + 1.0);
    CHECK(w.f.state == FW_FAULT && strstr(w.f.fault, "legs [0, 1]: no reply") != NULL);
    drives_get_power(w.now); /* late: the relay follows now */
    CHECK(w.f.state == FW_FAULT); /* nothing resumes by itself */
    for (int i = 0; i < FW_N; i++) CHECK(fw_reboot(&w.f, w.now, i));
    ud_run(&w, &b, w.now + 6.0);
    CHECK(w.f.qok_mask == FW_ALL_LEGS);
}

/* the host's wrapped stream at 1.25 ms, `speed` rad/s on the tilt; the angle it stands for */
static double stream_tilt(double *t, double from, double *speed, double accel, double seconds) {
    double q = from;
    for (int k = 0, n = (int)(seconds / 1.25e-3); k < n && w.f.state == FW_ON && !w.f.host_quiet; k++) {
        *speed += accel * 1.25e-3;
        q += *speed * 1.25e-3;
        *t += 1.25e-3;
        double wire[FW_N] = {0.0, (double)(float)(q - FW_TWO_PI * ceil((q - FW_TWO_PI / 2) / FW_TWO_PI))};
        fw_usb(&w.f, *t, wire, *t, true);
    }
    return q;
}

static void streaming_from_rest(void) {
    uw_init(&w);
    w.f.state = FW_ON;
    w.f.qok_mask = FW_ALL_LEGS;
    for (int i = 0; i < FW_N; i++) w.f.leg[i].q = w.f.leg[i].c = 0.0;
    fw_admit_reset(&w.f);
}

static void a_wrapped_stream_goes_on_through_the_turns(void) {
    streaming_from_rest();
    double t = 0.0, v = 0.0, q = stream_tilt(&t, 0.0, &v, 50.0, 0.4); /* to 20 rad/s within the limit */
    q = stream_tilt(&t, q, &v, 0.0, 100.0 * FW_TWO_PI / v); /* 100 turns one way: +pi is crossed 100 times */
    CHECK(w.f.state == FW_ON && !w.f.host_quiet && w.f.usb_accel == 0 && w.f.usb_slewed == 0);
    CHECK(q > 100.0 * FW_TWO_PI && fabs(w.f.leg[1].cmd - q) < 1e-6);
}

static void the_end_of_the_f5_range_is_a_hold_and_no_fault(void) {
    streaming_from_rest();
    w.f.leg[1].q = FW_Q_HI_OF(1, 0.0) - 0.002;
    fw_admit_reset(&w.f);
    double t = 0.0, v = 1.0;
    stream_tilt(&t, w.f.leg[1].q, &v, 0.0, 0.02);
    CHECK(w.f.state == FW_ON && !w.f.has_fault && w.f.host_quiet && w.f.quiet_n == 1 && w.f.leg[1].cmd <= FW_Q_HI_OF(1, 0.0));
    CHECK(strstr(w.log, "axis 1 is at the end of its F5 range") != NULL);
}

/* both axes ON and held, each `turns` motor turns from its drive's zero, the way a long stream leaves them: the angle unchanged */
static void far_from_zero(double turns) {
    board_reset(false);
    fw_supply(&w.f, w.now, true);
    drives_get_power(w.now);
    for (int i = 0; i < FW_N; i++) b.d[i].frozen = false, b.d[i].zeroes = true;
    CHECK(fw_power(&w.f, w.now, FW_POWER_ENABLE));
    ud_run(&w, &b, w.now + 2.0);
    CHECK(w.f.state == FW_ON);
    int64_t counts = (int64_t)llround(turns * FW_ABS_AXIS);
    for (int i = 0; i < FW_N; i++) {
        fw_leg *l = &w.f.leg[i];
        double x = (double)counts * FW_TWO_PI / FW_ABS_AXIS;
        l->c -= w.f.cfg.sign[i] * x / w.f.cfg.ratio[i];
        l->target += x;
        b.d[i].pos += counts, b.d[i].tgt += counts;
    }
    w.n = b.done = 0;
}

/* held at rest by a silent host until the 0x92 is on the wire (`past` false: until the first 0x35 is) */
static void run_into_the_fold(bool past) {
    double end = w.now + 3.0;
    while (w.now < end && sent(0, past ? 0x92 : 0x35) == 0) ud_run(&w, &b, w.now + 1e-3);
}

static void folded(const double *q, const int64_t *shaft) {
    for (int i = 0; i < FW_N; i++) {
        CHECK(fabs(w.f.leg[i].target) < 0.01 && llabs(b.d[i].pos) < 20); /* both at the drive's new zero */
        CHECK(llabs(b.d[i].abs - shaft[i]) < 20);                        /* and the shaft did not move */
        CHECK(fabs(w.f.leg[i].q - q[i]) < 1e-3);
    }
    CHECK(w.f.state == FW_ON && !w.f.has_fault);
}

static void an_axis_far_from_zero_folds_at_rest_with_nothing_moved(double turns, bool zero_taken) {
    far_from_zero(turns);
    double q[FW_N] = {w.f.leg[0].q, w.f.leg[1].q};
    int64_t shaft[FW_N] = {b.d[0].abs, b.d[1].abs};
    for (int i = 0; i < FW_N; i++) b.d[i].zeroes = zero_taken;
    ud_run(&w, &b, w.now + 3.0);
    CHECK(sent(0, 0x92) >= FW_N);
    if (zero_taken) {
        folded(q, shaft);
        CHECK(sent(0, 0x92) == FW_N && sent(0, 0xF7) == FW_N && strstr(w.log, "folded") != NULL);
        return;
    }
    for (int i = 0; i < FW_N; i++) CHECK(fabs(w.f.leg[i].q - q[i]) < 1e-3 && llabs(b.d[i].abs - shaft[i]) < 20); /* a lost 0x92: c did not move */
    CHECK(w.f.state == FW_ON);
}

static void an_axis_that_is_moving_does_not_fold(void) {
    far_from_zero(300.0);
    CHECK(fw_motion(&w.f, w.now, w.f.quiet_n));
    double t = w.now, q = w.f.leg[1].q, v = 0.0;
    while (w.now < t + 2.0) {
        v += v < 0.5 ? 5.0 * 2e-3 : 0.0; /* from rest, within the limit */
        q += v * 2e-3;
        double wire[FW_N] = {w.f.leg[0].q - FW_TWO_PI * ceil((w.f.leg[0].q - FW_TWO_PI / 2) / FW_TWO_PI), q - FW_TWO_PI * ceil((q - FW_TWO_PI / 2) / FW_TWO_PI)};
        fw_usb(&w.f, w.now, wire, 0.0, false);
        ud_run(&w, &b, w.now + 2e-3);
    }
    CHECK(w.f.state == FW_ON && !w.f.host_quiet);
    CHECK(w.f.leg[1].fold == 0 && fabs(w.f.leg[1].target) > FW_F5_TURNS / 4.0 * FW_TWO_PI);
}

static void a_target_in_the_middle_of_a_fold_is_played_after_it(void) {
    far_from_zero(300.0);
    run_into_the_fold(true);
    CHECK(fw_motion(&w.f, w.now, w.f.quiet_n));
    int from = w.n;
    double to = w.f.leg[1].q + 0.002;
    double wire[FW_N] = {w.f.leg[0].q, to};
    for (int i = 0; i < FW_N; i++) wire[i] -= FW_TWO_PI * ceil((wire[i] - FW_TWO_PI / 2) / FW_TWO_PI);
    fw_usb(&w.f, w.now, wire, 0.0, false);
    fw_run(&w.f, w.now);
    CHECK(w.f.leg[1].fold != 0 && sent(from, 0xF5) == 0); /* no F5 names the old coordinate */
    ud_run(&w, &b, w.now + 0.2);
    CHECK(w.f.leg[1].fold == 0 && fabs(w.f.leg[1].q - to) < 1e-3 && fabs(w.f.leg[1].target) < 0.1);
}

static void a_lost_reply_in_the_middle_of_a_fold_is_asked_again(void) {
    far_from_zero(-300.0);
    double q[FW_N] = {w.f.leg[0].q, w.f.leg[1].q};
    int64_t shaft[FW_N] = {b.d[0].abs, b.d[1].abs};
    run_into_the_fold(true);
    for (int i = 0; i < FW_N; i++) b.d[i].deaf[0x35] = true;
    ud_run(&w, &b, w.now + 0.2);
    CHECK(w.f.leg[0].fold != 0);
    for (int i = 0; i < FW_N; i++) b.d[i].deaf[0x35] = false;
    ud_run(&w, &b, w.now + 1.0);
    folded(q, shaft);
}

/* A host streaming the tilt one way at up to 20 rad/s, doing what the daemon does with a hold: nothing is sent while HEALTH would
 * show it, and the next motion starts from the measured angle at rest. 200 turns of the output: the range ends on the way (128
 * turns), is folded and the stream goes on by itself, nobody sending a MOTION. */
static void two_hundred_turns_one_way(void) {
    far_from_zero(0.0);
    CHECK(fw_motion(&w.f, w.now, w.f.quiet_n));
    double start = w.f.leg[1].q, q = start, v = 0.0, end = w.now + 100.0, seen_at = w.now, sent = w.now;
    uint32_t holds = w.f.quiet_n;
    while (w.now < end && w.f.state == FW_ON && w.f.leg[1].q - start < 200.0 * FW_TWO_PI) {
        if (w.f.host_quiet) {
            seen_at = w.now + 0.1; /* (HEALTH's 10 Hz) */
        } else if (w.now >= seen_at) {
            if (seen_at > 0.0) q = w.f.leg[1].q, v = 0.0, seen_at = 0.0;
            double dt = w.now - sent;
            v += v < 20.0 ? 50.0 * dt : 0.0;
            q += v * dt;
            double wire[FW_N] = {w.f.leg[0].cmd - FW_TWO_PI * ceil((w.f.leg[0].cmd - FW_TWO_PI / 2) / FW_TWO_PI),
                                 q - FW_TWO_PI * ceil((q - FW_TWO_PI / 2) / FW_TWO_PI)};
            fw_usb(&w.f, w.now, wire, w.now, true);
        }
        sent = w.now;
        ud_run(&w, &b, w.now + 2e-3);
        w.n = b.done = 0, w.nlog = 0;
    }
    CHECK(w.f.state == FW_ON && !w.f.has_fault && w.f.leg[1].q - start >= 200.0 * FW_TWO_PI);
    CHECK(w.f.quiet_n > holds && w.f.usb_accel == 0);
}

static bool aim(const double *q) { /* a TARGET of these output angles, as the host sends it */
    double wire[FW_N];
    for (int i = 0; i < FW_N; i++) wire[i] = q[i] - FW_TWO_PI * ceil((q[i] - FW_TWO_PI / 2) / FW_TWO_PI);
    unsigned long taken = w.f.usb_rejected;
    fw_usb(&w.f, w.now, wire, 0.0, false);
    return w.f.usb_rejected == taken;
}

/* a TARGET a step past the pose held is refused, one within a step is taken; the slew limiter starts from the held pose */
static void the_first_target_after_a_hold_starts_where_the_axes_are_held(void) {
    for (int i = 0; i < FW_N; i++) CHECK(w.f.leg[i].cmd == w.f.leg[i].q);
    double held[FW_N] = {w.f.leg[0].q, w.f.leg[1].q};
    double far[FW_N] = {held[0], held[1] - 1.5 * FW_SLEW(1) * FW_SLEW_DT};
    CHECK(!aim(far) && w.f.leg[1].cmd == held[1]);
    double near[FW_N] = {held[0], held[1] - 0.001};
    CHECK(aim(near) && fabs(w.f.leg[1].cmd - near[1]) < 1e-9);
    CHECK(aim(near));
}

/* the axes of `at_end` stand at the end of their F5 range, the others at their drive's zero; one TARGET past the end: a hold
 * that ends once every one of them has folded, the slowest one included */
static void the_hold_at_the_range_end_lifts_when_every_axis_has_folded(unsigned at_end) {
    far_from_zero(0.0);
    double past[FW_N];
    for (int i = 0; i < FW_N; i++) {
        fw_leg *l = &w.f.leg[i];
        double lo, hi;
        fw_q_range(&w.f, i, &lo, &hi);
        past[i] = l->q;
        if (!(at_end >> i & 1)) continue;
        double on = hi - 0.001 - l->q, x = w.f.cfg.sign[i] * on * w.f.cfg.ratio[i]; /* to just short of the end; motor rad */
        int64_t counts = (int64_t)llround(x / FW_TWO_PI * FW_ABS_AXIS);
        l->target += x, l->q += on, l->cmd = l->q;
        b.d[i].pos += counts, b.d[i].tgt += counts, b.d[i].abs += counts;
        past[i] = hi + 0.002;
    }
    int last = at_end & 2U ? 1 : 0;
    CHECK(fw_motion(&w.f, w.now, w.f.quiet_n));
    fw_admit_reset(&w.f);
    CHECK(!aim(past) && w.f.host_quiet && w.f.quiet_n == w.f.range_quiet);
    run_into_the_fold(false);
    b.d[last].deaf[0x35] = true;
    ud_run(&w, &b, w.now + 0.2);
    CHECK(w.f.host_quiet && w.f.leg[last].fold != 0);
    b.d[last].deaf[0x35] = false;
    for (double end = w.now + 1.0; w.now < end && w.f.host_quiet;) ud_run(&w, &b, w.now + 1e-3); /* (no stream: silent again 0.25 s on) */
    CHECK(w.f.state == FW_ON && !w.f.has_fault && !w.f.host_quiet);
    for (int i = 0; i < FW_N; i++) CHECK(fabs(w.f.leg[i].target) < FW_F5_TURNS / 2.0 * FW_TWO_PI);
    the_first_target_after_a_hold_starts_where_the_axes_are_held();
}

/* a silent host's hold stays through a fold: only a MOTION ends it, and its first TARGET starts where the axes are held */
static void a_silent_hosts_hold_outlasts_the_fold(void) {
    far_from_zero(300.0);
    ud_run(&w, &b, w.now + 3.0);
    CHECK(sent(0, 0x92) > 0 && w.f.leg[0].fold == 0 && w.f.host_quiet);
    CHECK(fw_motion(&w.f, w.now, w.f.quiet_n));
    the_first_target_after_a_hold_starts_where_the_axes_are_held();
}

/* the 0x31 write's answer arriving again is not the 0x35 write's: that one is sent until it is answered */
static void another_reports_answer_does_not_end_the_0x35_step(void) {
    board_reset(false);
    fw_supply(&w.f, w.now, true);
    b.d[0].stale = true;
    drives_get_power(w.now);
    CHECK_BOOTED();
    CHECK(auto35_offs() == FW_N + 1);
}

static void the_wire_carries_a_wrapped_angle_and_health_is_124_bytes(void) {
    fw_status_t st = {0};
    st.q[0] = 3.5, st.q[1] = -10.0;
    fw_health_t h = {0};
    uint8_t out[FW_WIRE_OUT], body[FW_WIRE_OUT];
    size_t n = fw_wire_status(out, 1, &st, 0, 0, 0, 0);
    bool ok;
    CHECK(fw_cobs_decode(out, n - 1, body, &ok) > 0 && ok);
    float got[FW_N];
    memcpy(got, body + 1 + 2 + 2 + 8 + 16 + 8 * FW_N, sizeof got);
    CHECK(got[0] == (float)(3.5 - FW_TWO_PI) && got[1] == (float)(2.0 * FW_TWO_PI - 10.0));
    CHECK(fw_wire_health(out, 1, &h) == 124 + 5); /* + type, CRC16, the COBS code and the end byte */
}

void ut_boards(void) {
    CHECK(fabs(FW_SLEW(0) - 26.179938779914941) < 1e-12); /* pan, rad/s: 1500 motor rpm through 6 */
    CHECK(fabs(FW_SLEW(1) - 39.269908169872416) < 1e-12); /* tilt, through 4 */
    power_that_comes_long_after_the_config_is_no_fault(0.0);
    power_that_comes_long_after_the_config_is_no_fault(2.0);
    off_and_on_again_boots_again_once_the_dwell_has_passed();
    a_board_reset_over_live_drives_moves_nothing_and_takes_them_over_at_on();
    a_relay_that_does_not_follow_is_a_no_reply_fault_and_reboot_recovers();
    boards();
    a_wrapped_stream_goes_on_through_the_turns();
    the_end_of_the_f5_range_is_a_hold_and_no_fault();
    the_wire_carries_a_wrapped_angle_and_health_is_124_bytes();
    an_axis_far_from_zero_folds_at_rest_with_nothing_moved(300.0, true);
    an_axis_far_from_zero_folds_at_rest_with_nothing_moved(-300.0, true);
    an_axis_far_from_zero_folds_at_rest_with_nothing_moved(300.0, false);
    an_axis_that_is_moving_does_not_fold();
    a_target_in_the_middle_of_a_fold_is_played_after_it();
    a_lost_reply_in_the_middle_of_a_fold_is_asked_again();
    two_hundred_turns_one_way();
    the_hold_at_the_range_end_lifts_when_every_axis_has_folded(1U);
    the_hold_at_the_range_end_lifts_when_every_axis_has_folded(2U);
    the_hold_at_the_range_end_lifts_when_every_axis_has_folded(3U);
    a_silent_hosts_hold_outlasts_the_fold();
    another_reports_answer_does_not_end_the_0x35_step();
    config_current_and_turns();
    rest_speed_is_a_motor_speed();
    the_check_stroke_has_a_fixed_direction();
    addresses_of_different_gears_are_not_swapped();
    the_first_target_after_an_enable_is_held_to_the_acceleration_limit(0, 0.0015, true);  /* pan, 860 deg/s^2 */
    the_first_target_after_an_enable_is_held_to_the_acceleration_limit(0, 0.005, false);  /* pan, 2,865 */
    the_first_target_after_an_enable_is_held_to_the_acceleration_limit(1, 0.005, true);   /* tilt, 2,865 */
    the_first_target_after_an_enable_is_held_to_the_acceleration_limit(1, 0.012, false);  /* tilt, 6,875 */
}
#else
UT_NOT_RUN(ut_boards, "a two-axis machine without fan, lamp and ESP link")
#endif
