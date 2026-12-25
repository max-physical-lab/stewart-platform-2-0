/* B4, a machine found running (an adopted drive) is held and can be brought down, and Stop / Release say only what is so:
 *  - no F5 ever reaches an adopted drive (its command coordinates are its reading's shifted by an unreadable Δ: an F5 "where it
 *    reads" moves it by Δ), it is braked to rest by one F7 once its position is read, and a Release then lets it go;
 *  - Release with a leg of unknown crank angle (the platform may be standing up) is taken at once (#678);
 *  - Stop is accepted while booting with a drive running, goes to every drive that is or may be enabled, and a frame its bus
 *    cannot take (bus-off recovery, a full TX FIFO) waits and goes, never lost, with the STATUS text saying so meanwhile;
 *  - an Enable that cannot reach its bus before a fault does not enable the drive after it. */
#include <string.h>

#include "ut.h"
#include "ut_drive.h"

static uw w;
static ubus b;

static void boot(unsigned enabled_mask) {
    memset(&b, 0, sizeof b);
    for (int i = 0; i < FW_N; i++) {
        b.d[i].enabled = enabled_mask >> i & 1;
        b.d[i].pos = b.d[i].tgt = 12345 + 100 * i; /* (an enabled drive holds its own reference) */
    }
    uw_init(&w);
    uw_identity_cal(&w);
    b.done = 0;
}

static int sent(int leg, int code, int from) { /* frames to leg's drive with this first byte since index `from` */
    int n = 0;
    for (int k = from; k < w.n; k++)
        if (w.fr[k].id == leg + 1 && w.fr[k].d[0] == code) n++;
    return n;
}

static int enables(int leg) { /* F3 1 frames to the leg's drive */
    int n = 0;
    for (int k = 0; k < w.n; k++)
        if (w.fr[k].id == leg + 1 && w.fr[k].d[0] == 0xF3 && w.fr[k].d[1] == 1) n++;
    return n;
}

static void on(void) {
    boot(0);
    ud_run(&w, &b, 0.6);
    CHECK(w.f.state == FW_OFF && fw_power(&w.f, w.now, FW_POWER_ENABLE));
    ud_run(&w, &b, w.now + 0.12);
    CHECK(w.f.state == FW_ON);
}

static void an_adopted_drive_gets_no_f5_ever_one_f7_once_read_and_a_release_lets_it_go(void) {
    boot(1u << 2);
    b.d[2].hold31 = true; /* its position is not answered yet: found enabled, not yet known where */
    ud_run(&w, &b, 0.1);
    CHECK(w.f.adopted_mask == 4 && w.f.leg[2].drive == DV_OFF && sent(2, 0xF7, 0) == 0); /* held by its own 0x98 meanwhile */
    b.d[2].hold31 = false;
    ud_run(&w, &b, 1.0);
    CHECK(w.f.state == FW_FAULT && w.f.adopted_mask == 4 && w.f.leg[2].drive == DV_ON);
    CHECK(sent(2, 0xF7, 0) == 1); /* brought to rest where it stands: no coordinates needed */
    int at = w.n;
    CHECK(fw_power(&w.f, w.now, FW_POWER_RELEASE));
    ud_run(&w, &b, w.now + 0.3);
    CHECK(sent(2, 0xF3, at) == 1 && !b.d[2].enabled && w.f.state == FW_OFF);
    CHECK(sent(2, 0xF5, 0) == 0); /* not one F5, from power-up to off */
}

static void a_release_with_an_unknown_pose_is_taken_at_once(void) { /* #678: no confirmation, any pose (user 2026-12-12) */
    boot(1u << 2);
    ud_run(&w, &b, 1.0);
    CHECK(w.f.state == FW_FAULT);
    int n0 = w.n;
    CHECK(fw_power(&w.f, w.now, FW_POWER_RELEASE));
    ud_run(&w, &b, w.now + 0.3);
    CHECK(w.f.state == FW_OFF && !b.d[2].enabled && sent(2, 0xF3, n0) == 1);
    CHECK(!fw_power(&w.f, w.now, FW_POWER_ENABLE) && strstr(w.f.err, "have no crank angle") != NULL); /* and the pose is still unknown */
}

static void a_known_pose_releases_at_once(void) {
    on();
    ud_run(&w, &b, w.now + 0.01);
    double q[FW_N] = {0};
    fw_usb(&w.f, w.now, q, 10.0, true);
    CHECK(fw_power(&w.f, w.now, FW_POWER_RELEASE));
    CHECK(w.f.state == FW_OFF);
}

static void stop_is_taken_while_booting_with_a_drive_running_and_brakes_it(void) {
    boot(1u << 2);
    b.d[5].mute = true; /* leg 5 never answers: the boot stays under way for 450 ms (the scripted drives answer at once) */
    ud_run(&w, &b, 0.02);
    CHECK(w.f.state == FW_BOOTING && w.f.adopted_mask == 4 && w.f.leg[2].drive == DV_ON && sent(2, 0xF7, 0) == 1); /* braked to rest once read, held by its own reference */
    CHECK(fw_power(&w.f, w.now, FW_POWER_STOP));
    ud_run(&w, &b, 1.5);
    CHECK(sent(2, 0xF7, 0) >= 2); /* the Stop's F7 to the running drive (the first: the one that braked it once read) */
    CHECK(sent(2, 0xF5, 0) == 0); /* and never an F5: the brake is not undone by a hold */
    CHECK(w.f.state == FW_FAULT && w.f.braked); /* the boot ended in fault (leg 5 silent), the F7 standing */
}

static void stop_is_refused_while_booting_with_nothing_running(void) {
    boot(0);
    b.d[5].mute = true;
    ud_run(&w, &b, 0.02);
    CHECK(w.f.state == FW_BOOTING);
    CHECK(!fw_power(&w.f, w.now, FW_POWER_STOP) && strcmp(w.f.err, "stop: not while booting") == 0);
}

static void stop_reaches_every_drive_and_a_blocked_bus_gets_it_when_it_can(void) {
    on();
    int at = w.n;
    fw_bus_off(&w.f, w.now, 0); /* bus 0 (legs 0, 1 and 2) recovering: 53 ms of silence */
    CHECK(fw_power(&w.f, w.now, FW_POWER_STOP));
    CHECK(w.f.state == FW_STOPPED && w.f.braked);
    for (int i = 3; i < FW_N; i++) CHECK(sent(i, 0xF7, at) == 1); /* the other bus at once */
    CHECK(sent(0, 0xF7, at) == 0 && sent(1, 0xF7, at) == 0 && sent(2, 0xF7, at) == 0 && fw_ctl_pending(&w.f, 0xF7) == 7);
    fw_status_t st;
    fw_status(&w.f, w.now, &st);
    CHECK(st.has_fault && strstr(st.fault, "stop: F7 not yet on the wire for legs [0, 1, 2]") != NULL); /* the STATUS says it */
    ud_run(&w, &b, w.now + 0.07);
    CHECK(sent(0, 0xF7, at) == 1 && sent(1, 0xF7, at) == 1 && sent(2, 0xF7, at) == 1 && fw_ctl_pending(&w.f, 0xF7) == 0); /* then it goes, once */
    fw_status(&w.f, w.now, &st);
    CHECK(!st.has_fault && st.state == FW_STOPPED);
}

static void a_full_tx_fifo_does_not_lose_the_stop_either(void) {
    on();
    int at = w.n;
    w.refuse = true;
    CHECK(fw_power(&w.f, w.now, FW_POWER_STOP));
    ud_run(&w, &b, w.now + 0.02);
    CHECK(sent(0, 0xF7, at) == 0 && fw_ctl_pending(&w.f, 0xF7) == 63 && w.f.tx_refused >= 6);
    w.refuse = false;
    ud_run(&w, &b, w.now + 0.02);
    for (int i = 0; i < FW_N; i++) CHECK(sent(i, 0xF7, at) == 1);
    CHECK(fw_ctl_pending(&w.f, 0xF7) == 0);
}

static void an_enable_waiting_for_its_bus_does_not_enable_after_a_fault(void) {
    boot(0);
    ud_run(&w, &b, 0.6);
    CHECK(w.f.state == FW_OFF);
    fw_bus_off(&w.f, w.now, 0);
    CHECK(fw_power(&w.f, w.now, FW_POWER_ENABLE)); /* legs 0, 1 and 2: F3 1 waits for the bus (the 0x92 follows the settle) */
    CHECK(fw_ctl_pending(&w.f, 0xF3) == 7 && fw_ctl_pending(&w.f, 0x92) == 0);
    fw_fail(&w.f, "something else failed", false);
    CHECK(fw_ctl_pending(&w.f, 0xF3) == 0 && fw_ctl_pending(&w.f, 0x92) == 0); /* the enables are dropped, and no zero follows */
    ud_run(&w, &b, w.now + 0.2);
    CHECK(enables(0) == 0 && enables(1) == 0 && enables(2) == 0 && enables(3) == 1); /* the other bus's drives were enabled in the same call */
}

/* review B-1: a drive found enabled whose position never comes (0x3A answered, then silence or no 0x31) gets no F5 at all, in
 * the boot and after its fault; and a leg that has no target is skipped by every F5 sender, not sent to counts 0 */
static void an_adopted_leg_that_goes_silent_after_0x3a_gets_no_f5_ever(void) {
    boot(1u << 2);
    b.d[2].hold31 = true; /* 0x3A answered = enabled, its position never */
    ud_run(&w, &b, 0.004);
    b.d[2].mute = true; /* and then not even its 0x98 */
    ud_run(&w, &b, 2.5);
    CHECK(w.f.state == FW_FAULT && w.f.adopted_mask == 4 && strstr(w.f.fault, "no reply") != NULL);
    CHECK(sent(2, 0xF5, 0) == 0 && !isfinite(w.f.leg[2].target) && w.f.leg[2].drive != DV_ON);
    int at = w.n;
    w.f.leg[2].drive = DV_ON; /* (whatever put it there) with no target: every sender skips it */
    fw_f5_all(&w.f);
    fw_stream(&w.f, 2, w.now);
    CHECK(sent(2, 0xF5, at) == 0);
}

static void a_lost_f3_1_is_asked_again_and_a_drive_that_never_takes_it_faults(void) {
    boot(0);
    ud_run(&w, &b, 0.6);
    CHECK(w.f.state == FW_OFF);
    int n0 = w.n;
    b.d[2].skip_f3_on = FW_ENABLE_TRIES; /* leg 2 loses its first F3 1 and the first retry: the second retry lands */
    CHECK(fw_power(&w.f, w.now, FW_POWER_ENABLE));
    ud_run(&w, &b, w.now + 0.4);
    CHECK(w.f.state == FW_ON && b.d[2].enabled && sent(2, 0xF3, n0) == FW_ENABLE_TRIES + 1 && sent(1, 0xF3, n0) == 1);
    CHECK(fw_power(&w.f, w.now, FW_POWER_RELEASE));
    ud_run(&w, &b, w.now + 0.4);
    CHECK(w.f.state == FW_OFF);
    b.d[4].skip_f3_on = FW_ENABLE_TRIES + 1; /* one more than it is asked for */
    CHECK(fw_power(&w.f, w.now, FW_POWER_ENABLE));
    ud_run(&w, &b, w.now + 0.5);
    CHECK(w.f.state == FW_FAULT && strstr(w.f.fault, "legs [4] did not take F3 1") != NULL);
}

/* a boot that ends adopted in a fault is no stall trip: STATUS does not offer Clear for it, and Clear refuses */
static void an_adopted_boot_fault_is_not_clearable(void) {
    boot(1u << 2);
    b.d[5].mute = true; /* leg 5 never answers: the boot stays under way */
    ud_run(&w, &b, 0.02);
    CHECK(w.f.state == FW_BOOTING && w.f.adopted_mask == 4);
    w.f.leg[4].drive = DV_TRIPPED; /* a leg tripped while the boot is still open */
    b.d[5].mute = false;
    ud_run(&w, &b, 1.5);
    CHECK(w.f.state == FW_FAULT);
    fw_status_t st;
    fw_status(&w.f, w.now, &st);
    CHECK(!st.clearable);
    CHECK(!fw_power(&w.f, w.now, FW_POWER_CLEAR));
}

/* an Enable resume forgets a fault's bookkeeping (fw_power.c): a Stop's settling left standing by the resume
 * must not settle a later fault that never had a Stop of its own */
static void a_resume_forgets_a_stop_settling_it_never_finished(void) {
    on();
    fw_fail(&w.f, "a fault that holds the drives", false);
    ud_run(&w, &b, w.now + 0.01);
    CHECK(w.f.state == FW_FAULT);
    w.refuse = true;
    CHECK(fw_power(&w.f, w.now, FW_POWER_STOP)); /* settles to stopped only once its F7s are out: they wait */
    CHECK(fw_power(&w.f, w.now, FW_POWER_ENABLE)); /* the resume: the settling goes with the fault */
    w.refuse = false;
    ud_run(&w, &b, w.now + 0.3);
    CHECK(w.f.state == FW_ON);
    CHECK(fw_power(&w.f, w.now, FW_POWER_RELEASE));
    ud_run(&w, &b, w.now + 0.4);
    CHECK(w.f.state == FW_OFF);
    b.d[4].tripped = true;
    b.d[4].enabled = false;
    w.f.leg[4].drive = DV_TRIPPED; /* tripped in off: shown, no fault */
    CHECK(fw_power(&w.f, w.now, FW_POWER_CLEAR));
    ud_run(&w, &b, w.now + 2.6); /* the leg never re-enables: the clear ends in a fault, no Stop settling it */
    fw_status_t st;
    fw_status(&w.f, w.now, &st);
    CHECK(st.state == FW_FAULT && st.has_fault && strstr(st.fault, "did not re-enable") != NULL);
}

/* #2034: a follow fault of leg 4, diagnosed and held; the next Enable re-enables it alone (F3 0, F3 1, the zero) */
#define PAIR_LEG 4

static int last_f5_counts(int leg, int from) {
    int c = 0;
    for (int k = from; k < w.n; k++)
        if (w.fr[k].id == leg + 1 && w.fr[k].d[0] == 0xF5)
            c = (int32_t)(((uint32_t)w.fr[k].d[4] << 16 | (uint32_t)w.fr[k].d[5] << 8 | w.fr[k].d[6]) << 8) >> 8;
    return c;
}

static void follow_fault(int leg) {
    on();
    fw_fail_defer(&w.f, "leg does not follow", leg);
    ud_run(&w, &b, w.now + 0.3);
    CHECK(w.f.state == FW_FAULT && w.f.follow_mask == 1u << leg && b.d[leg].enabled);
}

/* Invariant: a Stop, or a fault of another leg, at any moment of the pair leaves every leg powered - the leg enabled and zeroed, braked
 * after a Stop, held by F5 at its measured pose after a fault - and the next Enable is not refused for it. Moments swept every 2 ms from
 * the Enable that starts the pair to past its zero (F3 0 at +10 ms, F3 1 at +60 ms, the zero at +110 ms). */
static void a_stop_or_a_fault_in_the_pair_leaves_no_leg_without_torque(int stop, double off) {
    follow_fault(PAIR_LEG);
    double t0 = w.now;
    CHECK(fw_power(&w.f, w.now, FW_POWER_ENABLE) && w.f.state == FW_ENABLING && w.f.en_mask == 1u << PAIR_LEG);
    ud_run(&w, &b, t0 + off);
    int at = w.n;
    if (stop) CHECK(fw_power(&w.f, w.now, FW_POWER_STOP));
    else fw_fail(&w.f, "another leg failed", false);
    ud_run(&w, &b, w.now + 0.4);
    bool ok = b.d[PAIR_LEG].enabled && w.f.leg[PAIR_LEG].drive == DV_ON && !(w.f.unzeroed >> PAIR_LEG & 1) && isfinite(w.f.leg[PAIR_LEG].target);
    for (int i = 0; i < FW_N; i++) ok = ok && b.d[i].enabled;
    if (stop) ok = ok && w.f.state == FW_STOPPED && sent(PAIR_LEG, 0xF7, at) >= 1;
    else ok = ok && w.f.state == FW_FAULT && last_f5_counts(PAIR_LEG, at) == (int32_t)can42d_quant(w.f.leg[PAIR_LEG].target);
    if (!ok)
        fprintf(stderr, "stop=%d off=%.3f: state=%d leg enabled=%d drive=%d unzeroed=%u last_f5=%d want_f5=%ld\n", stop, off, w.f.state, b.d[PAIR_LEG].enabled,
                w.f.leg[PAIR_LEG].drive, w.f.unzeroed, last_f5_counts(PAIR_LEG, at), (long)can42d_quant(w.f.leg[PAIR_LEG].target));
    CHECK(ok);
    CHECK(fw_power(&w.f, w.now, FW_POWER_ENABLE)); /* the next Enable is not refused for the leg */
    ud_run(&w, &b, w.now + 0.4);
    CHECK(w.f.state == FW_ON && b.d[PAIR_LEG].enabled && !(w.f.unzeroed >> PAIR_LEG & 1));
}

static void stop_in_the_pair_leaves_no_leg_without_torque(void) {
    for (double off = 0.0; off <= 0.124; off += 0.002) a_stop_or_a_fault_in_the_pair_leaves_no_leg_without_torque(1, off);
}

static void fault_in_the_pair_leaves_no_leg_without_torque(void) {
    for (double off = 0.0; off <= 0.124; off += 0.002) a_stop_or_a_fault_in_the_pair_leaves_no_leg_without_torque(0, off);
}

/* an Enable that comes before the interrupted pair has finished takes its way instead of refusing the leg disabled or unzeroed */
static void an_enable_before_the_pair_completes_finishes_it(int stop, double off) {
    follow_fault(PAIR_LEG);
    double t0 = w.now;
    CHECK(fw_power(&w.f, w.now, FW_POWER_ENABLE));
    ud_run(&w, &b, t0 + off);
    if (stop) CHECK(fw_power(&w.f, w.now, FW_POWER_STOP));
    else fw_fail(&w.f, "another leg failed", false);
    CHECK(fw_power(&w.f, w.now, FW_POWER_ENABLE));
    ud_run(&w, &b, w.now + 0.8);
    CHECK(w.f.state == FW_ON && b.d[PAIR_LEG].enabled && !(w.f.unzeroed >> PAIR_LEG & 1));
}

static void an_enable_at_once_after_a_cut_in_the_pair_finishes_it(void) {
    an_enable_before_the_pair_completes_finishes_it(1, 0.03); /* (between F3 0 and F3 1) */
    an_enable_before_the_pair_completes_finishes_it(1, 0.08); /* (between F3 1 and the zero) */
    an_enable_before_the_pair_completes_finishes_it(0, 0.03);
    an_enable_before_the_pair_completes_finishes_it(0, 0.08);
}

#define RUN(f) do { f(); CHECK(w.n < UW_MAX); } while (0) /* (a full frame log would refuse the core's frames: the run would mean nothing) */

void ut_stop(void) {
    RUN(an_adopted_drive_gets_no_f5_ever_one_f7_once_read_and_a_release_lets_it_go);
    RUN(a_release_with_an_unknown_pose_is_taken_at_once);
    RUN(a_known_pose_releases_at_once);
    RUN(stop_is_taken_while_booting_with_a_drive_running_and_brakes_it);
    RUN(stop_is_refused_while_booting_with_nothing_running);
    RUN(stop_reaches_every_drive_and_a_blocked_bus_gets_it_when_it_can);
    RUN(a_full_tx_fifo_does_not_lose_the_stop_either);
    RUN(an_enable_waiting_for_its_bus_does_not_enable_after_a_fault);
    RUN(an_adopted_leg_that_goes_silent_after_0x3a_gets_no_f5_ever);
    RUN(a_lost_f3_1_is_asked_again_and_a_drive_that_never_takes_it_faults);
    RUN(an_adopted_boot_fault_is_not_clearable);
    RUN(a_resume_forgets_a_stop_settling_it_never_finished);
    RUN(stop_in_the_pair_leaves_no_leg_without_torque);
    RUN(fault_in_the_pair_leaves_no_leg_without_torque);
    RUN(an_enable_at_once_after_a_cut_in_the_pair_finishes_it);
}
