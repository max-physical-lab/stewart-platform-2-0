/* B5, a leg that stops answering is not driven on what was last read of it:
 *  - the fault hold gives every answering leg the position it reads and the silent one the command it has (its last read is not
 *    where it is now);
 *  - the fault is on the STATUS, and nothing enables, releases or resumes by itself when the leg speaks again;
 *  - Enable is refused while a leg's position read is old (the zero and the slew base come from it), with the reason and no
 *    frame sent; Release/Enable at rest is not judged on a stale speed. */
#include <string.h>

#include "ut.h"
#include "ut_drive.h"

static uw w;
static ubus b;

static void boot(void) {
    memset(&b, 0, sizeof b);
    for (int i = 0; i < FW_N; i++) b.d[i].pos = 12345 + 100 * i, b.d[i].frozen = true; /* (scripted: stays where it reads) */
    uw_init_cfg(&w, true);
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

static void a_silent_leg_keeps_its_command_the_others_hold_where_they_read(void) {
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
    CHECK(w.f.leg[3].target == cmd3 && last_f5_counts(3) == (int32_t)can42d_quant(cmd3)); /* held at its command, not at its stale read */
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
    CHECK(count_from(at, 0xF5, 3) > 100); /* and the hold goes on at the command */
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
static void sweep(double q0, double q1, double seconds, int *k) { /* a ramp q0 -> q1 on every leg */
    double end = w.now + seconds, t0 = w.now, qq[FW_N];
    while (w.now < end && w.f.state == FW_ON) {
        for (int i = 0; i < FW_N; i++) qq[i] = q0 + (q1 - q0) * (w.now - t0) / seconds;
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
}

static void a_drive_that_hangs_under_a_slow_small_move_is_a_fault(void) { /* X80: 1 deg in 3 s, under the old 2 deg span */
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
    stream(0.0873, 0.2, &k); /* a 5 deg step: the drive has FW_FOLLOW_WIN to answer it, not zero */
    CHECK(w.f.state == FW_ON);
    while (w.f.state == FW_ON && w.now < t_step + 1.0) stream(0.0873, 0.00125, &k);
    CHECK(w.f.state == FW_FAULT && strstr(w.f.fault, "leg 2: drive does not follow F5") != NULL);
    CHECK(w.now - t_step > 0.25 && w.now - t_step < 0.45); /* FW_FOLLOW_WIN after the travel began */
}

static void a_frozen_drive_under_a_constant_command_is_not_a_fault(void) {
    int k = 0;
    on_and_streaming(&k);
    b.d[4].frozen = true;
    stream(0.0, 1.0, &k);
    CHECK(w.f.state == FW_ON);
}

#define RUN(f) do { f(); CHECK(w.n < UW_MAX); } while (0) /* (a full frame log would refuse the core's frames: the run would mean nothing) */

void ut_silent(void) {
    RUN(a_silent_leg_keeps_its_command_the_others_hold_where_they_read);
    RUN(enable_waits_for_a_fresh_read_of_every_leg);
    RUN(a_stale_speed_is_not_rest);
    RUN(a_drive_that_stops_following_f5_is_a_fault);
    RUN(a_drive_that_hangs_under_a_slow_small_move_is_a_fault);
    RUN(a_frozen_drive_under_a_constant_command_is_not_a_fault);
    RUN(a_step_gives_a_still_drive_the_window_to_answer);
}
