/* The drives' power-up when the motor supply's switch goes on (firmware/g474/core/fw_run.c fw_supply, firmware/g474/core/fw_boot.c): the core boots every leg again by
 * itself, each leg on its own drive's answers, and the host sends nothing. A SERVO42D answers some time after its supply comes on, says enabled a
 * moment after that, and ends its power-up 1.44-1.46 s later still: there it loads its power-up state (its count 0 where the shaft stands, enabled),
 * whatever was written to it before, and until then its count is its raw angle and a 0x92 is not taken (bench 12-11, fw_cfg.h). The scripted drives
 * do the same, each at its own times: nothing is written to one before its power-up ended, every leg ends with its origin and the machine off. A leg
 * whose drive fails does so alone. While the switch is off nothing is asked of a drive or sent to one. */

#include "fw_cfg.h"
#include "ut.h"
#if FW_N == 6
#include <math.h>
#include <string.h>

#include "ut.h"
#include "ut_powerup_fix.h"

static void the_switch_on_boots_every_leg_whatever_order_the_drives_come_up_in_and_the_host_sends_nothing(void) {
    pu_unpowered();
    pu_staggered();
    pu_switch_on();
    CHECK(pu_w.f.state == FW_BOOTING && !pu_w.f.has_fault && pu_w.f.fresh_mask == FW_ALL_LEGS); /* booting at once: the old fault is over */
    CHECK(!fw_power(&pu_w.f, pu_w.now, FW_POWER_RELEASE) && !fw_reboot(&pu_w.f, pu_w.now, 0)); /* and no power command is taken into the boot */
    pu_run(pu_t_on + 0.9);
    CHECK(pu_w.f.state == FW_BOOTING); /* (some drives are up, some not: one boot, not a fault and a recovery) */
    pu_run(pu_t_on + 2.6);
    CHECK(pu_w.f.state == FW_BOOTING && pu_w.f.qok_mask == 0); /* every drive has said enabled, some have ended their power-up: none is touched before its own wait is over */
    for (int i = 0; i < FW_N; i++) CHECK(pu_sent(i, 0xF3) + pu_sent(i, 0x92) == 0 && pu_sent(i, 0x3A) > 20); /* only asked 0x3A, again and again */
    pu_run(pu_t_on + pu_last_en() + BOOTED);
    CHECK(pu_w.f.state == FW_OFF && !pu_w.f.has_fault && pu_w.f.qok_mask == FW_ALL_LEGS && pu_w.f.booted_mask == FW_ALL_LEGS);
    CHECK(pu_w.f.adopted_mask == 0 && pu_w.f.fresh_mask == 0 && pu_w.f.reboot_mask == 0);
    CHECK(pu_wrote_enabled == 0); /* nothing was written to a drive, zeroed or sent while it was enabled */
    CHECK(pu_wrote_early == 0); /* and nothing at all before its power-up had ended */
    double q[FW_N];
    for (int i = 0; i < FW_N; i++) q[i] = pu_w.f.leg[i].q;
    pu_run(pu_w.now + 2.0);
    CHECK(pu_w.f.state == FW_OFF && !pu_w.f.has_fault && pu_w.f.qok_mask == FW_ALL_LEGS); /* and the origins stand: no drive's count moves under them afterwards */
    for (int i = 0; i < FW_N; i++) CHECK(fabs(pu_w.f.leg[i].q - q[i]) < 1e-9);
    for (int i = 0; i < FW_N; i++) {
        CHECK(!pu_b.d[i].enabled && pu_sent(i, 0xF3) == 1 && pu_sent(i, 0x92) == 1); /* disabled once, by the core; its origin taken once */
        CHECK(pu_sent(i, 0xF7) == 0 && pu_sent(i, 0xF5) == 0); /* not held, not moved: not adopted */
        CHECK(pu_w.f.leg[i].drive == DV_OFF && !pu_w.f.leg[i].up);
    }
    CHECK(fw_power(&pu_w.f, pu_w.now, FW_POWER_ENABLE)); /* the machine is the one a cold boot leaves: Enable is taken */
}

static void a_drive_that_comes_up_enabled_in_the_middle_of_another_legs_boot_changes_nothing_for_that_leg(void) {
    /* the 12-11 deadlock's order: legs 0-2 are up and booting when 3-5 come up enabled. Each leg's boot is its own */
    pu_unpowered();
    for (int i = 0; i < FW_N; i++) pu_ans[i] = i < 3 ? 0.5 : 0.8, pu_en[i] = pu_ans[i] + 0.1;
    pu_switch_on();
    pu_run(pu_t_on + 0.6 + BOOTED);
    CHECK((pu_w.f.qok_mask & 7u) == 7u && (pu_w.f.qok_mask & 56u) == 0 && pu_w.f.state == FW_BOOTING); /* the first three have their origins, the others' power-ups are not over yet */
    pu_run(pu_t_on + 0.9 + BOOTED);
    CHECK(pu_w.f.state == FW_OFF && pu_w.f.qok_mask == FW_ALL_LEGS && pu_w.f.adopted_mask == 0 && pu_wrote_enabled == 0 && pu_wrote_early == 0);
}

static void a_drive_that_powers_up_disabled_is_booted_as_it_stands_when_the_wait_is_over(void) {
    pu_unpowered();
    for (int i = 0; i < FW_N; i++) pu_ans[i] = 0.5; /* (en < 0: never enabled by itself) */
    pu_switch_on();
    pu_run(pu_t_on + 0.5 + FW_UP_HEARD - 0.05);
    CHECK(pu_w.f.state == FW_BOOTING && pu_w.f.qok_mask == 0); /* still waiting for a power-up state none of them will reach */
    for (int i = 0; i < FW_N; i++) CHECK(pu_sent(i, 0x92) == 0 && pu_sent(i, 0x8C) + pu_sent(i, 0x82) == 0); /* and nothing was written meanwhile */
    pu_run(pu_t_on + 0.5 + FW_UP_HEARD + 0.5); /* each one's wait is FW_UP_HEARD from its own first answer */
    CHECK(pu_w.f.state == FW_OFF && pu_w.f.qok_mask == FW_ALL_LEGS);
    for (int i = 0; i < FW_N; i++) CHECK(pu_sent(i, 0xF3) == 0); /* nothing to disable */
    CHECK(pu_wrote_early == 0);
}

/* leg 3's drive gets its supply after the others (its own connector): it first answers `first` s after the switch and says enabled at `enabled`.
 * Until 12-11 evening the wait was cut FW_MPWR_UP_S after the switch for a drive that still said 0 there, and that drive was written inside its power-up */
static void late(double first, double enabled) {
    pu_unpowered();
    pu_staggered();
    pu_ans[3] = first, pu_en[3] = enabled;
    pu_switch_on();
    pu_run(pu_t_on + enabled + 1.0);
    CHECK(pu_sent(3, 0xF3) + pu_sent(3, 0x92) == 0 && (pu_w.f.qok_mask >> 3 & 1) == 0 && pu_wrote_early == 0); /* a second into its power-up nothing was written to it */
    pu_run(pu_t_on + enabled + BOOTED);
    CHECK(pu_w.f.state == FW_OFF && !pu_w.f.has_fault && pu_w.f.qok_mask == FW_ALL_LEGS && pu_w.f.adopted_mask == 0 && pu_w.f.fresh_mask == 0);
    CHECK(pu_wrote_early == 0 && pu_wrote_enabled == 0 && !pu_b.d[3].enabled && !pu_w.f.leg[3].enabled && pu_sent(3, 0xF3) == 1 && pu_sent(3, 0x92) == 1);
    double q = pu_w.f.leg[3].q;
    pu_run(pu_w.now + 2.0);
    CHECK(pu_w.f.state == FW_OFF && !pu_w.f.has_fault && fabs(pu_w.f.leg[3].q - q) < 1e-9); /* and its origin stands */
}

static void a_drive_whose_supply_comes_late_is_waited_out_from_its_own_answers(void) {
    late(2.77, 3.01); /* first heard inside the wait for an answer, enabled just after it */
    late(2.96, 3.20);
    late(2.98, 3.50);
    late(3.20, 3.44); /* first heard by its boot's own 0x3A, after the wait for an answer had ended: waited out from there all the same */
    late(3.30, 3.30); /* (and one whose first answer already says enabled; a drive later still is the no-reply fault's, booted when the host says: the next test but one) */
}

static void the_waits_cover_the_measured_power_up_with_a_margin_and_are_not_longer_than_they_need_be(void) {
    /* the bench's numbers as literals (12-11: enabled to the power-up's end 1.44-1.46 s; first acknowledge to the end at most 1.70 s), not the core's own
     * constants: a wait shortened to the measured time, or grown to seconds, is seen here */
    CHECK(FW_UP_READY >= 1.46 + 0.3 && FW_UP_READY <= 2.5);
    CHECK(FW_UP_HEARD >= 1.70 + 0.3 && FW_UP_HEARD <= 2.75);
    CHECK(FW_MPWR_UP_S >= 0.95 + 1.0 && FW_MPWR_UP_S <= 4.0); /* (a drive's first answer: 0.91-0.95 s after the switch) */
}

static void a_fresh_drive_first_heard_by_its_boot_that_does_not_say_enabled_is_waited_out_too(void) {
    pu_unpowered();
    pu_staggered();
    pu_ans[3] = 3.2, pu_en[3] = -1; /* (rdy: 3.2 + UP_END_0) */
    pu_switch_on();
    pu_run(pu_t_on + 3.2 + UP_END_0);
    CHECK(pu_sent(3, 0x92) == 0 && pu_sent(3, 0x8C) + pu_sent(3, 0x82) == 0 && pu_wrote_early == 0 && pu_w.f.leg[3].up);
    pu_run(pu_t_on + 3.2 + FW_UP_HEARD + 0.5);
    CHECK(pu_w.f.state == FW_OFF && !pu_w.f.has_fault && pu_w.f.qok_mask == FW_ALL_LEGS && pu_wrote_early == 0 && pu_sent(3, 0xF3) == 0);
}

static void a_drive_that_misses_a_question_late_in_its_power_up_is_still_waited_out(void) {
    /* a slow drive: it says enabled 2.5 s after the switch, so its power-up ends after FW_MPWR_UP_S; some of its answers are lost on the way */
    pu_unpowered();
    pu_staggered();
    pu_ans[0] = 2.3, pu_en[0] = 2.5;
    pu_hush_leg = 0, pu_hush[0] = FW_MPWR_UP_S + 0.1, pu_hush[1] = FW_MPWR_UP_S + 0.3;
    pu_switch_on();
    pu_run(pu_t_on + 2.5 + BOOTED);
    CHECK(pu_w.f.state == FW_OFF && pu_w.f.qok_mask == FW_ALL_LEGS && pu_wrote_early == 0 && pu_wrote_enabled == 0); /* the lost answers ended no wait: its own FW_UP_READY did */
    pu_hush_leg = -1;
}

static void with_the_switch_off_nothing_is_asked_of_a_drive_and_no_power_command_but_stop_is_taken(void) {
    pu_unpowered();
    pu_staggered();
    pu_switch_on();
    pu_run(pu_t_on + pu_last_en() + BOOTED);
    CHECK(fw_power(&pu_w.f, pu_w.now, FW_POWER_ENABLE));
    pu_run(pu_w.now + 0.2); /* (short of the host-silence watchdog: this test sends no stream) */
    CHECK(pu_w.f.state == FW_ON);
    double q[FW_N];
    for (int i = 0; i < FW_N; i++) q[i] = pu_w.f.leg[i].q;
    fw_supply(&pu_w.f, pu_w.now, false);
    pu_t_on = INFINITY;
    long stood[FW_N];
    for (int i = 0; i < FW_N; i++) stood[i] = pu_b.d[i].pos, pu_b.d[i].enabled = false, pu_ans[i] = pu_en[i] = pu_rdy[i] = -1;
    int at = pu_w.n;
    CHECK(pu_w.f.state == FW_FAULT && strstr(pu_w.f.fault, "motor power off") != NULL && pu_w.f.qok_mask == 0 && pu_w.f.booted_mask == 0);
    for (int i = 0; i < FW_N; i++) CHECK(pu_w.f.leg[i].drive == DV_OFF && fabs(pu_w.f.leg[i].q_ref - q[i]) < 1e-12); /* no drive is on; each angle is the next origin's reference */
    fw_status_t st;
    fw_status(&pu_w.f, pu_w.now, &st);
    CHECK(st.back == 0); /* a drive heard a moment ago is not `back`: the host is not told to recover a leg whose supply is off */
    pu_run(pu_w.now + 5.0);
    CHECK(pu_w.n == at); /* not one frame: no read, no heartbeat, no F5 */
    fw_status(&pu_w.f, pu_w.now, &st);
    CHECK(st.back == 0 && strstr(st.fault, "no reply") == NULL); /* and no fault of silence on top */
    CHECK(!fw_power(&pu_w.f, pu_w.now, FW_POWER_ENABLE) && strstr(pu_w.f.err, "the motor supply is off") != NULL);
    CHECK(!fw_power(&pu_w.f, pu_w.now, FW_POWER_RELEASE) && !fw_power(&pu_w.f, pu_w.now, FW_POWER_CLEAR) && !fw_reboot(&pu_w.f, pu_w.now, 0));
    CHECK(fw_power(&pu_w.f, pu_w.now, FW_POWER_STOP) && pu_w.f.state == FW_FAULT && pu_w.n == at); /* a Stop is never refused; it has nothing to brake */
    /* on again: every leg's whole turn is the one nearest the angle it had (the cranks did not move) */
    pu_staggered();
    pu_switch_on();
    (void)stood;
    pu_run(pu_t_on + pu_last_en() + BOOTED);
    CHECK(pu_w.f.state == FW_OFF && pu_w.f.qok_mask == FW_ALL_LEGS && pu_wrote_early == 0);
    for (int i = 0; i < FW_N; i++) CHECK(fabs(pu_w.f.leg[i].q - q[i]) < 2e-3); /* (the scripted shaft stood where its F5 left it) */
}

static void a_supply_switched_off_in_the_wait_and_on_again_starts_every_wait_anew(void) {
    pu_unpowered();
    pu_staggered();
    pu_switch_on();
    pu_run(pu_t_on + pu_last_en() + 0.6); /* every drive has said enabled, none's power-up is over */
    CHECK(pu_w.f.state == FW_BOOTING && pu_w.f.qok_mask == 0);
    for (int i = 0; i < FW_N; i++) CHECK(pu_w.f.leg[i].up && !isnan(pu_w.f.leg[i].up_en));
    fw_supply(&pu_w.f, pu_w.now, false);
    pu_t_on = INFINITY;
    for (int i = 0; i < FW_N; i++) pu_b.d[i].enabled = false, pu_powering[i] = false, pu_rdy[i] = -1;
    CHECK(pu_w.f.state == FW_FAULT && strstr(pu_w.f.fault, "motor power off") != NULL && pu_w.f.fresh_mask == 0);
    int at = pu_w.n;
    pu_run(pu_w.now + 3.2);
    CHECK(pu_w.n == at); /* nothing is asked of a drive that was in its wait when its supply went */
    pu_staggered();
    pu_switch_on();
    for (int i = 0; i < FW_N; i++) CHECK(pu_w.f.leg[i].up && isnan(pu_w.f.leg[i].up_en) && isnan(pu_w.f.leg[i].up_heard)); /* the times of the power-up before are not this one's */
    pu_run(pu_t_on + pu_last_en() + 1.0);
    CHECK(pu_w.f.state == FW_BOOTING && pu_w.f.qok_mask == 0 && pu_wrote_early == 0);
    pu_run(pu_t_on + pu_last_en() + BOOTED);
    CHECK(pu_w.f.state == FW_OFF && !pu_w.f.has_fault && pu_w.f.qok_mask == FW_ALL_LEGS && pu_wrote_early == 0 && pu_wrote_enabled == 0);
    for (int i = 0; i < FW_N; i++) CHECK(!pu_b.d[i].enabled && pu_sent(i, 0xF3) == 1 && pu_sent(i, 0x92) == 1);
}

/* the supply switch closes only a diagnosis that is open (fw_run.c fw_supply): with none open the last
 * diagnosis' record (what the host reads by FDIAG) stands untouched, at both edges of the switch */
static void a_supply_switch_with_no_diagnosis_open_leaves_the_last_record_alone(void) {
    pu_unpowered();
    pu_staggered();
    pu_switch_on();
    pu_run(pu_t_on + pu_last_en() + BOOTED);
    CHECK(pu_w.f.state == FW_OFF);
    pu_w.f.dg.done = 12345.678;
    pu_w.f.dg.end = DE_COMPLETE;
    fw_supply(&pu_w.f, pu_w.now, false);
    CHECK(pu_w.f.dg.done == 12345.678 && pu_w.f.dg.end == DE_COMPLETE);
    fw_supply(&pu_w.f, pu_w.now, true);
    CHECK(pu_w.f.dg.done == 12345.678 && pu_w.f.dg.end == DE_COMPLETE);
}

static void a_supply_switch_closes_an_open_diagnosis_at_the_switchs_time(void) {
    pu_unpowered();
    pu_staggered();
    pu_switch_on();
    pu_run(pu_t_on + pu_last_en() + BOOTED);
    CHECK(pu_w.f.state == FW_OFF);
    pu_w.f.leg[3].diag = 1; /* a follow diagnosis open on leg 3 */
    double t = pu_w.now + 5.0;
    fw_supply(&pu_w.f, t, false);
    CHECK(pu_w.f.dg.done == t && pu_w.f.dg.end == DE_SUPPLY_OFF && pu_w.f.leg[3].diag == 0);
}

void ut_powerup(void) {
    the_switch_on_boots_every_leg_whatever_order_the_drives_come_up_in_and_the_host_sends_nothing();
    a_drive_that_comes_up_enabled_in_the_middle_of_another_legs_boot_changes_nothing_for_that_leg();
    a_drive_that_powers_up_disabled_is_booted_as_it_stands_when_the_wait_is_over();
    the_waits_cover_the_measured_power_up_with_a_margin_and_are_not_longer_than_they_need_be();
    a_drive_whose_supply_comes_late_is_waited_out_from_its_own_answers();
    a_fresh_drive_first_heard_by_its_boot_that_does_not_say_enabled_is_waited_out_too();
    a_drive_that_misses_a_question_late_in_its_power_up_is_still_waited_out();
    with_the_switch_off_nothing_is_asked_of_a_drive_and_no_power_command_but_stop_is_taken();
    a_supply_switched_off_in_the_wait_and_on_again_starts_every_wait_anew();
    a_supply_switch_with_no_diagnosis_open_leaves_the_last_record_alone();
    a_supply_switch_closes_an_open_diagnosis_at_the_switchs_time();
}
#else
UT_NOT_RUN(ut_powerup, "six legs (the Stewart's numbers)")
#endif
