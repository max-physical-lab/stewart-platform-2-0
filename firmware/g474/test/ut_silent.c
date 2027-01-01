/* B5, a leg that stops answering is not driven on what was last read of it:
 *  - the fault hold gives every answering leg the position it reads and the silent one the command it has (its last read is not
 *    where it is now);
 *  - the fault is on the STATUS, and nothing enables, releases or resumes by itself when the leg speaks again;
 *  - Enable is refused while a leg's position read is old (the zero and the slew base come from it), with the reason and no
 *    frame sent; Release/Enable at rest is not judged on a stale speed. */
#include "fw_cfg.h"
#include "ut.h"
#if FW_N == 6
#include <string.h>
#include <stdlib.h>

#include "ut.h"
#include "ut_drive.h"

static uw w;
static ubus b;

static void boot(void) {
    memset(&b, 0, sizeof b);
    for (int i = 0; i < FW_N; i++) b.d[i].pos = 12345 + 100 * i, b.d[i].frozen = true; /* (scripted: stays where it reads) */
    uw_init(&w);
    uw_identity_cal(&w);
    b.done = 0;
    ud_run(&w, &b, 0.6);
}

static void stream(double q, double seconds, int *k) { /* the host's TARGETs every 1.25 ms, tags increasing */
    double end = w.now + seconds, qq[FW_N];
    for (int i = 0; i < FW_N; i++) qq[i] = q;
    while (w.now < end) {
        fw_usb(&w.f, w.now, qq, 10.0 + (*k)++ * 1.25e-3, true);
        ud_run(&w, &b, w.now + 1.25e-3);
    }
}

static int count_from(int n0, int code, int leg) {
    int n = 0;
    for (int k = n0; k < w.n; k++)
        if (w.fr[k].id == leg + 1 && w.fr[k].d[0] == code) n++;
    return n;
}

static int32_t last_f5_counts(int leg) {
    for (int k = w.n - 1; k >= 0; k--)
        if (w.fr[k].id == leg + 1 && w.fr[k].d[0] == 0xF5)
            return (int32_t)(((uint32_t)w.fr[k].d[4] << 16 | (uint32_t)w.fr[k].d[5] << 8 | w.fr[k].d[6]) << 8) >> 8;
    return INT32_MIN;
}

static void a_silent_leg_gets_no_f5_the_others_hold_where_they_read(void) {
    int k = 0;
    boot();
    CHECK(w.f.state == FW_OFF && fw_power(&w.f, w.now, FW_POWER_ENABLE));
    ud_run(&w, &b, w.now + 0.08);
    CHECK(w.f.state == FW_ON);
    stream(0.5, 0.06, &k); /* the command is a long way from where the (scripted) drives read */
    double cmd3 = fw_motor(&w.f, 3, w.f.leg[3].cmd);
    CHECK(fabs(cmd3 - fw_motor(&w.f, 3, w.f.leg[3].q)) > 0.5); /* the two differ: the test means something */
    b.d[3].mute = true;
    while (w.f.state == FW_ON && w.now < 3.0) stream(0.5, 0.01, &k);
    CHECK(w.f.state == FW_FAULT && strstr(w.f.fault, "legs [3]: no reply") != NULL);
    CHECK(isnan(w.f.leg[3].target)); /* no target: a drive whose supply was cut comes back enabled with its count at 0, and the old one would turn it */
    int silent_at = w.n;
    ud_run(&w, &b, w.now + 0.05);
    CHECK(count_from(silent_at, 0xF5, 3) == 0);
    for (int i = 0; i < FW_N; i++) {
        if (i == 3) continue;
        CHECK(w.f.leg[i].target == fw_motor(&w.f, i, w.f.leg[i].q)); /* the others: where they read */
        CHECK(last_f5_counts(i) == (int32_t)can42d_quant(w.f.leg[i].target));
    }
    int at = w.n;
    b.d[3].mute = false; /* it speaks again: nothing changes by itself */
    ud_run(&w, &b, w.now + 1.0);
    CHECK(w.f.state == FW_FAULT && w.f.has_fault);
    for (int i = 0; i < FW_N; i++) CHECK(count_from(at, 0xF3, i) == 0 && count_from(at, 0x92, i) == 0 && count_from(at, 0xF7, i) == 0);
    CHECK(count_from(at, 0xF5, 3) == 0); /* nor when it speaks again */
}

static void enable_waits_for_a_fresh_read_of_every_leg(void) {
    boot();
    CHECK(w.f.state == FW_OFF);
    b.d[4].mute = true;
    ud_run(&w, &b, w.now + 0.15);
    int at = w.n;
    CHECK(!fw_power(&w.f, w.now, FW_POWER_ENABLE));
    CHECK(strstr(w.f.err, "enable: legs [4] have not answered a position read for 100 ms") != NULL);
    ud_run(&w, &b, w.now + 0.01);
    CHECK(count_from(at, 0xF3, 4) == 0 && count_from(at, 0x92, 4) == 0 && count_from(at, 0xF3, 0) == 0 && w.f.state == FW_OFF);
    b.d[4].mute = false;
    ud_run(&w, &b, w.now + 0.35);
    CHECK(w.f.state == FW_OFF && fw_power(&w.f, w.now, FW_POWER_ENABLE)); /* it answers again: no fault was raised, Enable goes */
}

static void a_stale_speed_is_not_rest(void) {
    boot();
    CHECK(fw_power(&w.f, w.now, FW_POWER_ENABLE));
    int k = 0;
    ud_run(&w, &b, w.now + 0.08);
    stream(0.5, 0.05, &k);
    CHECK(fw_power(&w.f, w.now, FW_POWER_STOP) && w.f.state == FW_STOPPED);
    b.d[1].mute = true;
    ud_run(&w, &b, w.now + 0.15);
    CHECK(!fw_power(&w.f, w.now, FW_POWER_RELEASE) && strstr(w.f.err, "release: legs [1] have not answered") != NULL);
    b.d[1].mute = false;
    ud_run(&w, &b, w.now + 0.4);
    CHECK(strstr(w.f.fault, "legs [1]") == NULL); /* (no fault: one given-up request is not three) */
}

/* a drive on and untripped that stops following F5 (bench 2026-11-25) is a fault within the window; one that follows a sweep, and a
 * frozen one under a constant command, are not */
static void sweep(double q0, double q1, double seconds, int *k) { /* a smooth half-cosine sweep q0 -> q1 on every leg, within FW_ACCEL_LIM */
    double end = w.now + seconds, t0 = w.now, qq[FW_N];
    while (w.now < end && w.f.state == FW_ON) {
        double u = (w.now - t0) / seconds;
        double s = 0.5 * (1.0 - cos(M_PI * (u > 1.0 ? 1.0 : u)));
        for (int i = 0; i < FW_N; i++) qq[i] = q0 + (q1 - q0) * s;
        fw_usb(&w.f, w.now, qq, 10.0 + (*k)++ * 1.25e-3, true);
        ud_run(&w, &b, w.now + 1.25e-3);
    }
}

static void on_and_streaming(int *k) {
    boot();
    CHECK(w.f.state == FW_OFF && fw_power(&w.f, w.now, FW_POWER_ENABLE));
    ud_run(&w, &b, w.now + 0.08);
    CHECK(w.f.state == FW_ON);
    stream(0.0, 0.05, k);
}

/* a drive that restarts between two reads counts from somewhere else: the fault it raises gives it no target from what was read before */
static void a_restarted_drive_gets_no_target_in_its_old_coordinates(void) {
    int k = 0;
    on_and_streaming(&k);
    b.d[3].pos += 200000; /* it still answers and is enabled: only its count moved */
    while (w.f.state == FW_ON && w.now < 3.0) stream(0.0, 0.00125, &k);
    CHECK(w.f.state == FW_FAULT && strstr(w.f.fault, "leg 3: its drive restarted") != NULL);
    CHECK(isnan(w.f.leg[3].target));
    for (int i = 0; i < FW_N; i++)
        if (i != 3) CHECK(w.f.leg[i].target == fw_motor(&w.f, i, w.f.leg[i].q));
    int at = w.n;
    ud_run(&w, &b, w.now + 0.05);
    CHECK(count_from(at, 0xF5, 3) == 0);
}

static void a_drive_that_stops_following_f5_is_a_fault(void) {
    int k = 0;
    on_and_streaming(&k);
    for (int i = 0; i < FW_N; i++) b.d[i].frozen = false;
    sweep(0.0, 0.3, 1.0, &k);
    CHECK(w.f.state == FW_ON); /* all follow: no fault */
    b.d[2].frozen = true;
    double t_hang = w.now;
    sweep(0.3, 0.6, 1.0, &k);
    CHECK(w.f.state == FW_FAULT && strstr(w.f.fault, "leg 2: drive does not follow F5") != NULL);
    CHECK(w.now - t_hang < 0.6); /* found within the window (0.3 s) and the 2 deg of travel, not after the sweep */
    const char *same = strstr(w.f.fault, "the last ");
    CHECK(same != NULL && strstr(same, " replies carried the same bytes") != NULL && atol(same + 9) >= 10); /* a frozen drive repeats its payload: the fault says how often (#341) */
}

static void a_drive_that_hangs_under_a_slow_small_move_is_a_fault(void) { /* 1 deg in 3 s, under the old 2 deg span */
    int k = 0;
    on_and_streaming(&k);
    for (int i = 0; i < FW_N; i++) b.d[i].frozen = false;
    sweep(0.0, 0.01745, 3.0, &k);
    CHECK(w.f.state == FW_ON); /* all follow a slow small move: no fault */
    b.d[2].frozen = true;
    double t_hang = w.now;
    sweep(0.01745, 0.0, 3.0, &k);
    CHECK(w.f.state == FW_FAULT && strstr(w.f.fault, "leg 2: drive does not follow F5") != NULL);
    CHECK(w.now - t_hang < 1.9); /* FW_FOLLOW_SPAN of travel (1.5 s of this ramp) and FW_FOLLOW_WIN after it */
}

static void a_step_gives_a_still_drive_the_window_to_answer(void) {
    int k = 0;
    on_and_streaming(&k);
    for (int i = 0; i < FW_N; i++) b.d[i].frozen = false;
    stream(0.0, 1.0, &k);
    b.d[2].frozen = true; /* leg 2 stays where it reads: its window opened long before the step */
    stream(0.0, 1.0, &k);
    CHECK(w.f.state == FW_ON);
    double t_step = w.now;
    sweep(0.0, 0.0873, 0.1, &k); /* a smooth 5 deg move (peak ~2,468 deg/s^2): the drive has FW_FOLLOW_WIN to answer it, not zero */
    stream(0.0873, 0.1, &k);
    CHECK(w.f.state == FW_ON);
    while (w.f.state == FW_ON && w.now < t_step + 1.0) stream(0.0873, 0.00125, &k);
    CHECK(w.f.state == FW_FAULT && strstr(w.f.fault, "leg 2: drive does not follow F5") != NULL);
    CHECK(w.now - t_step > 0.25 && w.now - t_step < 0.45); /* FW_FOLLOW_WIN after the travel began */
}

static void a_lagged_drive_that_follows_a_swing_is_not_a_fault(void) { /* #382: 12-05, five faults on following drives */
    int k = 0;
    on_and_streaming(&k);
    for (int i = 0; i < FW_N; i++) { b.d[i].frozen = false; b.d[i].lag = 0.1; }
    double t0 = w.now, qq[FW_N];
    while (w.now < t0 + 3.0 && w.f.state == FW_ON) { /* ±0.29 deg at 1.5 Hz: the reads swing ~0.44 deg about where a window began */
        for (int i = 0; i < FW_N; i++) qq[i] = 0.00506 * sin(2 * M_PI * 1.5 * (w.now - t0));
        fw_usb(&w.f, w.now, qq, 10.0 + k++ * 1.25e-3, true);
        ud_run(&w, &b, w.now + 1.25e-3);
    }
    CHECK(w.f.state == FW_ON);
    b.d[2].frozen = true; /* and the same swing with one drive hung: still a fault */
    t0 = w.now;
    while (w.now < t0 + 2.0 && w.f.state == FW_ON) {
        for (int i = 0; i < FW_N; i++) qq[i] = 0.00506 * sin(2 * M_PI * 1.5 * (w.now - t0));
        fw_usb(&w.f, w.now, qq, 10.0 + k++ * 1.25e-3, true);
        ud_run(&w, &b, w.now + 1.25e-3);
    }
    CHECK(w.f.state == FW_FAULT && strstr(w.f.fault, "leg 2: drive does not follow F5") != NULL);
    for (int i = 0; i < FW_N; i++) b.d[i].lag = 0.0;
}

static void a_frozen_drive_under_a_constant_command_is_not_a_fault(void) {
    int k = 0;
    on_and_streaming(&k);
    b.d[4].frozen = true;
    stream(0.0, 1.0, &k);
    CHECK(w.f.state == FW_ON);
}

/* A fault that holds the drives (no release, no enable), as the host silence made until #945 (it is quiet now, then a release: the tests below): any
 * fault of the core's own reaches the same state. */
#define A_HELD_FAULT "a fault that holds the drives"
static void held_fault(void) { fw_fail(&w.f, A_HELD_FAULT, false); }

/* an Enable out of a fault over a leg whose read says disabled (a clear that never ran the others left it so)
 * is refused by name: the resume would send F5 to a drive that is off */
static void an_enable_over_a_leg_read_disabled_is_refused(void) {
    int k = 0;
    on_and_streaming(&k);
    held_fault();
    ud_run(&w, &b, w.now + 0.01);
    CHECK(w.f.state == FW_FAULT);
    w.f.leg[2].enabled = false; /* its drive dropped in the fault: the read says disabled, the core still holds it */
    CHECK(!fw_power(&w.f, w.now, FW_POWER_ENABLE) && strstr(w.f.err, "legs [2] are disabled (a fault that dropped them)") != NULL);
    CHECK(w.f.state == FW_FAULT);
}

/* the acceleration guard starts over at a host silence (fw_admit.c host_back): the first two TARGETs of the
 * returning host only establish its reference, however the stream jumps among them */
static void a_returning_host_establishes_a_fresh_acceleration_reference(void) {
    int k = 0;
    on_and_streaming(&k);
    for (int i = 0; i < FW_N; i++) b.d[i].frozen = false; /* (the drives follow the move) */
    double qq[FW_N], t0 = w.now, v = 0.0, pos = 0.0;
    while (w.now < t0 + 0.7) { /* accelerate gently to 0.4 rad/s and cruise: still moving when the host goes silent */
        v += (w.now < t0 + 0.2 ? 2.0 : 0.0) * 1.25e-3;
        pos += v * 1.25e-3;
        for (int i = 0; i < FW_N; i++) qq[i] = pos;
        fw_usb(&w.f, w.now, qq, 10.0 + k++ * 1.25e-3, true);
        ud_run(&w, &b, w.now + 1.25e-3);
    }
    CHECK(w.f.state == FW_ON && fabs(w.f.leg[0].cmd - pos) < 0.01);
    ud_run(&w, &b, w.now + 0.4);
    CHECK(w.f.host_quiet && w.f.quiet_n == 1);
    CHECK(fw_motion(&w.f, w.now, 1));
    k += 320; /* the host's tags are its wall clock: they ran on across the silence */
    for (int i = 0; i < FW_N; i++) qq[i] = pos;
    CHECK(fw_usb(&w.f, w.now, qq, 10.0 + k++ * 1.25e-3, true)); /* the held pose, first */
    ud_run(&w, &b, w.now + 1.25e-3);
    for (int i = 0; i < FW_N; i++) qq[i] = pos + 0.5; /* then a reposition in one frame */
    CHECK(fw_usb(&w.f, w.now, qq, 10.0 + k++ * 1.25e-3, true));
    ud_run(&w, &b, w.now + 1.25e-3);
    CHECK(w.f.state == FW_ON && !w.f.has_fault); /* establishing the reference is no acceleration fault */
}

/* Issue #276: the host's Stop after a fault lands even when the fault came first (a loss's Stop reaches a stalled-then-resumed emulator after the
 * firmware's own fault), and settles the fault to `stopped` (braked, holding, no latch) once every F7 is on the wire. */
static void a_stop_after_a_fault_settles_to_stopped(void) {
    int k = 0;
    on_and_streaming(&k);
    held_fault();
    ud_run(&w, &b, w.now + 0.01);
    CHECK(w.f.state == FW_FAULT && strstr(w.f.fault, A_HELD_FAULT) != NULL && !fw_legs_where(&w.f, 0));
    for (int i = 0; i < FW_N; i++) CHECK(w.f.leg[i].drive == DV_ON); /* held on, by design */
    CHECK(fw_power(&w.f, w.now, FW_POWER_STOP)); /* the reconnected host's Stop: accepted in fault */
    ud_run(&w, &b, w.now + 0.01);
    fw_status_t s;
    fw_status(&w.f, w.now, &s);
    CHECK(w.f.state == FW_STOPPED && w.f.braked && !w.f.has_fault && !s.has_fault && s.state == FW_STOPPED);
    int at = w.n;
    ud_run(&w, &b, w.now + 1.0); /* stopped: nothing re-enables, nothing resumes, no fault comes back by itself */
    CHECK(w.f.state == FW_STOPPED && !w.f.has_fault);
    CHECK(count_from(at, 0xF3, 0) == 0 && count_from(at, 0xF5, 0) == 0);
}

/* #945: the host's silence is a hold, not a fault. Past FW_USB_QUIET the machine is `host_quiet` and stays ON, nothing is released or faulted. #953: it never lets
 * go by itself, however long it lasts. SC3 (#1199): the stream coming back does not end it: its TARGETs are refused, nothing walks to them, and the
 * machine stays held where it measures. */
static void a_host_stall_is_a_hold_that_the_stream_coming_back_does_not_end(void) {
    int k = 0;
    on_and_streaming(&k);
    for (int i = 0; i < FW_N; i++) b.d[i].frozen = false; /* (the drives follow now: a hold re-targets to where one reads) */
    stream(0.0, 0.5, &k);
    int at = w.n;
    ud_run(&w, &b, w.now + 0.4); /* past the old 250 ms fault */
    CHECK(w.f.state == FW_ON && !w.f.has_fault && w.f.host_quiet && w.f.quiet_n == 1);
    for (int i = 0; i < FW_N; i++) CHECK(w.f.leg[i].drive == DV_ON);
    CHECK(count_from(at, 0xF3, 0) == 0 && count_from(at, 0xF7, 0) == 0); /* nothing released, nothing braked */
    ud_run(&w, &b, w.now + 0.5);
    CHECK(w.f.state == FW_ON && w.f.quiet_n == 1); /* one episode, however long it lasts */
    double held[FW_N];
    for (int i = 0; i < FW_N; i++) held[i] = w.f.leg[i].target;
    k += 1000; /* the host's clock ran on: its next tag is later */
    stream(0.2, 0.3, &k); /* the old motion's stream, back: a pose 0.2 rad away */
    CHECK(w.f.state == FW_ON && !w.f.has_fault && w.f.host_quiet && w.f.quiet_n == 1); /* still the same hold */
    for (int i = 0; i < FW_N; i++) CHECK(w.f.leg[i].target == held[i] && fabs(w.f.leg[i].cmd) < 1e-9); /* nothing walked toward 0.2 */
    CHECK(!fw_motion(&w.f, w.now, 0) && w.f.host_quiet); /* a request that names an older hold (the host had not seen this one) */
    CHECK(strstr(w.f.err, "names hold 0, the hold under way is 1") != NULL);
    CHECK(fw_motion(&w.f, w.now, w.f.quiet_n) && !w.f.host_quiet && w.f.quiet_n == 1); /* the explicit request names it: the hold ends */
    CHECK(w.f.quiet_max_ms >= 1190 && w.f.quiet_max_ms <= 1210); /* from the last TARGET taken to the request */
    CHECK(!fw_motion(&w.f, w.now, w.f.quiet_n)); /* and once: no hold to end now */
    stream(0.05, 0.3, &k); /* the new motion's stream is taken */
    CHECK(w.f.state == FW_ON && !w.f.has_fault && !w.f.host_quiet && w.f.quiet_n == 1);
    for (int i = 0; i < FW_N; i++) CHECK(fabs(w.f.leg[i].cmd - 0.05) < 1e-9);
}

/* the silence clock restarts at a MOTION: a host that asks and then stays silent is held again, a new hold with the next count */
static void a_motion_and_no_stream_after_it_is_a_new_hold(void) {
    int k = 0;
    on_and_streaming(&k);
    ud_run(&w, &b, w.now + 0.4);
    CHECK(w.f.host_quiet && w.f.quiet_n == 1 && fw_motion(&w.f, w.now, 1) && !w.f.host_quiet);
    ud_run(&w, &b, w.now + 0.2); /* within FW_USB_QUIET of the request: not held */
    CHECK(!w.f.host_quiet);
    ud_run(&w, &b, w.now + 0.1);
    CHECK(w.f.state == FW_ON && !w.f.has_fault && w.f.host_quiet && w.f.quiet_n == 2);
    CHECK(!fw_motion(&w.f, w.now, 1) && fw_motion(&w.f, w.now, 2));
}

static void a_host_silent_for_ever_stays_held_at_the_measured_pose_and_never_lets_go(void) {
    int k = 0;
    on_and_streaming(&k);
    int at = w.n;
    ud_run(&w, &b, w.now + 12.0); /* twice the old release time of nothing from the host (a full frame log would refuse the port: UW_MAX) */
    CHECK(w.f.state == FW_ON && !w.f.has_fault && w.f.host_quiet && w.f.quiet_n == 1);
    for (int i = 0; i < FW_N; i++) {
        CHECK(w.f.leg[i].drive == DV_ON && count_from(at, 0xF3, i) == 0 && count_from(at, 0xF7, i) == 0); /* enabled, never released, never braked */
        CHECK(count_from(at, 0xF5, i) > 1000);                                                          /* the hold goes on being sent */
        CHECK(w.f.leg[i].target == fw_motor(&w.f, i, w.f.leg[i].q));                                    /* at the measured pose, not at the last command */
    }
}

/* the same Stop while the port cannot take its F7s: the fault stands (the frames are not out, and the status says so) and settles to
 * stopped only when the last F7 leaves the queue */
static void a_stop_in_a_fault_settles_when_its_f7s_are_out(void) {
    int k = 0;
    on_and_streaming(&k);
    held_fault();
    ud_run(&w, &b, w.now + 0.01);
    CHECK(w.f.state == FW_FAULT);
    w.refuse = true;
    CHECK(fw_power(&w.f, w.now, FW_POWER_STOP));
    ud_run(&w, &b, w.now + 0.05);
    fw_status_t s;
    fw_status(&w.f, w.now, &s);
    CHECK(w.f.state == FW_FAULT && w.f.nctl > 0 && s.has_fault && strstr(s.fault, "stop: F7 not yet on the wire") != NULL);
    w.refuse = false;
    ud_run(&w, &b, w.now + 0.05);
    CHECK(w.f.nctl == 0 && w.f.state == FW_STOPPED && !w.f.has_fault);
}

/* the longest STATUS fault (#469): a stored fault of the most FW_FAULT_LEN holds, behind the pending-Stop notice for every leg that waits: the core
 * gives the whole of both (the wire's 200 bytes are the only cut), where it once cut the stored fault's tail inside the 192-byte status buffer */
static void the_longest_status_fault_is_whole(void) {
    int k = 0;
    on_and_streaming(&k);
    held_fault();
    ud_run(&w, &b, w.now + 0.01);
    CHECK(w.f.state == FW_FAULT);
    memset(w.f.fault, 'a', FW_FAULT_LEN - 1);
    w.f.fault[FW_FAULT_LEN - 1] = 0;
    w.f.fault[FW_FAULT_LEN - 2] = 'z';
    w.refuse = true;
    CHECK(fw_power(&w.f, w.now, FW_POWER_STOP));
    ud_run(&w, &b, w.now + 0.05);
    fw_status_t s;
    fw_status(&w.f, w.now, &s);
    unsigned pending = fw_ctl_pending(&w.f, 0xF7);
    CHECK(pending != 0 && s.has_fault);
    char l[24], want[FW_STATUS_FAULT_LEN];
    fw_legs_str(l, sizeof l, FW_ALL_LEGS); /* the notice at its longest: all six legs */
    CHECK(strlen("stop: F7 not yet on the wire for legs ") + strlen(l) + strlen(" (its bus is recovering or full); ") <= FW_STOP_NOTE_MAX);
    fw_legs_str(l, sizeof l, pending);
    snprintf(want, sizeof want, "stop: F7 not yet on the wire for legs %s (its bus is recovering or full); %s", l, w.f.fault);
    CHECK(strcmp(s.fault, want) == 0 && strlen(s.fault) > FW_FAULT_LEN && s.fault[strlen(s.fault) - 1] == 'z');
    w.refuse = false;
}

#define RUN(f) do { f(); CHECK(w.n < UW_MAX); } while (0) /* (a full frame log would refuse the core's frames: the run would mean nothing) */

void ut_silent(void) {
    RUN(an_enable_over_a_leg_read_disabled_is_refused);
    RUN(a_returning_host_establishes_a_fresh_acceleration_reference);
    RUN(a_stop_after_a_fault_settles_to_stopped);
    RUN(a_stop_in_a_fault_settles_when_its_f7s_are_out);
    RUN(a_host_stall_is_a_hold_that_the_stream_coming_back_does_not_end);
    RUN(a_motion_and_no_stream_after_it_is_a_new_hold);
    RUN(a_host_silent_for_ever_stays_held_at_the_measured_pose_and_never_lets_go);
    RUN(the_longest_status_fault_is_whole);
    RUN(a_silent_leg_gets_no_f5_the_others_hold_where_they_read);
    RUN(a_restarted_drive_gets_no_target_in_its_old_coordinates);
    RUN(enable_waits_for_a_fresh_read_of_every_leg);
    RUN(a_stale_speed_is_not_rest);
    RUN(a_drive_that_stops_following_f5_is_a_fault);
    RUN(a_lagged_drive_that_follows_a_swing_is_not_a_fault);
    RUN(a_drive_that_hangs_under_a_slow_small_move_is_a_fault);
    RUN(a_frozen_drive_under_a_constant_command_is_not_a_fault);
    RUN(a_step_gives_a_still_drive_the_window_to_answer);
}
#else
UT_NOT_RUN(ut_silent, "six legs (the Stewart's numbers)")
#endif
