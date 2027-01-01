/* One leg's own power-up and the wiring the host tells while the drives power up (ut_powerup_fix.c is the drives): a leg whose drive
 * never answers, a fault of one leg, a leg that falls silent in its boot, a reboot of a leg after its wait, the wiring told during a
 * wait, a config that comes while the switch is off. The boot after the switch (the waits, the switch off and on) is ut_powerup.c. */
#include "fw_cfg.h"
#include "ut.h"
#if FW_N == 6
#include <math.h>
#include <string.h>

#include "ut.h"
#include "ut_powerup_fix.h"

/* the wiring the host tells (fw_config: the origin is the whole turn nearest the leg's reference, else the CONFIG's window) */
static void wired(const int16_t *turns, int sign0, bool want) {
    uint8_t addr[FW_N];
    int8_t sign[FW_N];
    uint16_t cur[FW_N];
    for (int i = 0; i < FW_N; i++) addr[i] = (uint8_t)(i + 1), sign[i] = 1, cur[i] = FW_CURRENT_MA_DEFAULT;
    sign[0] = (int8_t)sign0;
    CHECK(fw_config(&pu_w.f, pu_w.now, addr, sign, turns, cur) == want);
}

/* the wiring with legs 0 and 4 exchanging their drives' addresses: the physical drives stay, the legs that read them change */
static void swapped(bool want) {
    static const int16_t T0[FW_N];
    uint8_t addr[FW_N] = {5, 2, 3, 4, 1, 6};
    int8_t sign[FW_N] = {1, 1, 1, 1, 1, 1};
    uint16_t cur[FW_N];
    for (int i = 0; i < FW_N; i++) cur[i] = FW_CURRENT_MA_DEFAULT;
    CHECK(fw_config(&pu_w.f, pu_w.now, addr, sign, T0, cur) == want);
}

static void a_wiring_that_gives_a_drives_address_to_another_leg_takes_that_drives_wait_with_it(void) {
    /* drive 5 (address 5) powers up late, drive 1 early: when the CONFIG moves them between legs, the wait of each stays with its drive. Until
     * 12-11 night the times and the fresh mark went by leg number: the leg now reading drive 5 inherited drive 1's finished wait and wrote to it
     * (10 frames) 1.5 s inside its power-up. */
    pu_unpowered();
    pu_staggered();
    pu_ans[4] = 2.0, pu_en[4] = 2.3;
    pu_switch_on();
    pu_run(pu_t_on + 2.9); /* drive 1's wait is over (its leg is disabling it or booting), drive 5's has 1.4 s to go */
    swapped(true);
    CHECK(pu_w.f.leg[0].up && (pu_w.f.fresh_mask & 1u)); /* the leg that reads drive 5 now waits for it */
    pu_run(pu_t_on + 2.3 + BOOTED);
    CHECK(pu_w.f.state == FW_OFF && !pu_w.f.has_fault && pu_w.f.qok_mask == FW_ALL_LEGS && pu_w.f.adopted_mask == 0);
    CHECK(pu_wrote_early == 0 && pu_wrote_enabled == 0);
    for (int i = 0; i < FW_N; i++) CHECK(!pu_b.d[i].enabled);
}

static void a_reboot_of_a_fresh_leg_whose_wait_had_ended_waits_again_for_the_drive_that_restarted(void) {
    /* leg 2's boot fails after its wait (a setting refused), its connector then makes the drive power up again, and the host reboots the leg:
     * the times of the first wait are over, so without a new wait the reboot would write to the drive inside its second power-up */
    pu_unpowered();
    pu_staggered();
    pu_b.d[2].refuse = 0x82;
    pu_switch_on();
    pu_run(pu_t_on + pu_last_en() + BOOTED);
    CHECK(pu_w.f.state == FW_FAULT && strstr(pu_w.f.fault, "leg 2: setting 0x82 refused") != NULL && (pu_w.f.fresh_mask >> 2 & 1) && !(pu_w.f.qok_mask >> 2 & 1));
    pu_b.d[2].refuse = 0;
    double now_s = pu_w.now - pu_t_on;
    pu_ans[2] = now_s, pu_en[2] = now_s + 0.05, pu_rdy[2] = pu_en[2] + UP_END; /* it powers up again */
    pu_b.d[2].enabled = false;
    pu_b.d[2].pos = pu_b.d[2].tgt = 4700;
    pu_up_done[2] = pu_said_en[2] = false;
    pu_powering[2] = true;
    int early = pu_wrote_early, f3 = pu_sent(2, 0xF3); /* (its first wait ended with the F3 0 that comes before the refused setting) */
    CHECK(fw_reboot(&pu_w.f, pu_w.now, 2));
    pu_run(pu_w.now + 0.1 + UP_END);
    CHECK((pu_w.f.qok_mask >> 2 & 1) == 0 && pu_wrote_early == early && pu_sent(2, 0xF3) == f3); /* nothing written while it powers up */
    pu_run(pu_w.now + 2.0 + BOOTED);
    CHECK(pu_w.f.qok_mask == FW_ALL_LEGS && pu_wrote_early == early && !pu_b.d[2].enabled && pu_sent(2, 0xF3) == f3 + 1); /* then disabled once, as a fresh drive is */
}

static void another_wiring_told_in_the_wait_is_taken_and_each_leg_keeps_the_angle_it_had(void) {
    static const int16_t T0[FW_N], T2[FW_N] = {2, 2, 2, 2, 2, 2};
    memset(&pu_b, 0, sizeof pu_b);
    memset(pu_up_done, 0, sizeof pu_up_done);
    memset(pu_said_en, 0, sizeof pu_said_en);
    memset(pu_powering, 0, sizeof pu_powering);
    memset(pu_gone, 0, sizeof pu_gone);
    pu_hush_leg = -1;
    pu_wrote_enabled = pu_wrote_early = 0;
    for (int i = 0; i < FW_N; i++) pu_b.d[i].pos = 12345 + 100 * i, pu_b.d[i].abs = 1000 + 50 * i, pu_rdy[i] = -1;
    uw_init(&pu_w);
    pu_b.done = 0;
    pu_w.now = 0.0;
    wired(T0, 1, true);
    pu_staggered();
    pu_switch_on();
    pu_run(pu_t_on + pu_last_en() + BOOTED);
    CHECK(pu_w.f.state == FW_OFF && pu_w.f.qok_mask == FW_ALL_LEGS);
    double q[FW_N];
    for (int i = 0; i < FW_N; i++) q[i] = pu_w.f.leg[i].q;
    fw_supply(&pu_w.f, pu_w.now, false);
    for (int i = 0; i < FW_N; i++) pu_b.d[i].enabled = false, pu_rdy[i] = -1;
    pu_t_on = INFINITY;
    pu_run(pu_w.now + 3.2);
    pu_switch_on();
    pu_run(pu_t_on + pu_last_en() + 0.1);
    for (int i = 0; i < FW_N; i++) CHECK(pu_w.f.leg[i].enabled && pu_w.f.leg[i].up); /* every drive says enabled (its power-up state) and is waited out */
    /* the host's calibration changed meanwhile: a window two turns from where each leg stands. It is taken (a fresh drive's enabled is not a drive
     * held: until 12-11 evening this was refused with "Release it", which a boot does not take), and each leg's origin is still the whole turn
     * nearest the angle it had before its supply went off (until 12-11 evening the new wiring forgot that angle: the origin took the window, two
     * whole turns off, with no fault) */
    wired(T2, 1, true);
    for (int i = 0; i < FW_N; i++) CHECK(fabs(pu_w.f.leg[i].q_ref - q[i]) < 1e-12 && pu_w.f.leg[i].up);
    pu_run(pu_t_on + pu_last_en() + BOOTED);
    CHECK(pu_w.f.state == FW_OFF && pu_w.f.qok_mask == FW_ALL_LEGS && pu_wrote_early == 0 && pu_wrote_enabled == 0);
    for (int i = 0; i < FW_N; i++) CHECK(fabs(pu_w.f.leg[i].q - q[i]) < 2e-3 && !pu_b.d[i].enabled && pu_sent(i, 0x92) == 2);
    CHECK(strstr(pu_w.log, " 2\n") != NULL && strstr(pu_w.f.fault, "by continuity") == NULL); /* the console says the window (2) was not the one taken; the fault does not (#517) */
    /* a wiring that reads a leg the other way is another frame: that leg's angle is not its reference any more */
    fw_supply(&pu_w.f, pu_w.now, false);
    for (int i = 0; i < FW_N; i++) pu_b.d[i].enabled = false, pu_rdy[i] = -1;
    pu_t_on = INFINITY;
    pu_run(pu_w.now + 3.2);
    pu_switch_on();
    pu_run(pu_t_on + 0.3);
    CHECK(isfinite(pu_w.f.leg[0].q_ref) && isfinite(pu_w.f.leg[1].q_ref));
    wired(T2, -1, true); /* (before any drive answered: each one's wait for an answer is the switch's still) */
    CHECK(isnan(pu_w.f.leg[0].q_ref) && isfinite(pu_w.f.leg[1].q_ref));
    for (int i = 0; i < FW_N; i++) CHECK(pu_w.f.leg[i].up);
    pu_run(pu_t_on + pu_last_en() + BOOTED);
    CHECK(pu_w.f.state == FW_OFF && pu_w.f.qok_mask == FW_ALL_LEGS && pu_wrote_early == 0 && pu_wrote_enabled == 0);
    for (int i = 1; i < FW_N; i++) CHECK(fabs(pu_w.f.leg[i].q - q[i]) < 2e-3);
}

static void a_leg_whose_drive_never_answers_fails_alone_and_is_booted_when_it_comes(void) {
    pu_unpowered();
    pu_staggered();
    pu_ans[2] = pu_en[2] = -1; /* (its connector is off) */
    pu_switch_on();
    pu_run(pu_t_on + FW_MPWR_UP_S + 1.5);
    CHECK(pu_w.f.state == FW_FAULT && strstr(pu_w.f.fault, "legs [2]: no reply") != NULL);
    CHECK(pu_w.f.qok_mask == (FW_ALL_LEGS & ~4u) && pu_w.f.adopted_mask == 0); /* the five others have their origins all the same */
    fw_status_t st;
    fw_status(&pu_w.f, pu_w.now, &st);
    CHECK(st.back == 0);
    pu_ans[2] = pu_w.now - pu_t_on; /* it is plugged in: it powers up as the others did */
    pu_en[2] = pu_ans[2] + 0.2;
    pu_rdy[2] = pu_en[2] + UP_END;
    pu_powering[2] = true, pu_up_done[2] = pu_said_en[2] = false;
    pu_b.d[2].pos = pu_b.d[2].tgt = 5400;
    pu_run(pu_w.now + 1.0);
    fw_status(&pu_w.f, pu_w.now, &st);
    CHECK(st.back == 4u && pu_b.d[2].enabled && pu_powering[2]); /* the heartbeat says it is back; its power-up is not over */
    CHECK(fw_reboot(&pu_w.f, pu_w.now, 2)); /* the host's one command for it; its drive is fresh still: its power-up is waited out from here, then its boot disables it (no Release) */
    pu_run(pu_w.now + 1.0);
    CHECK((pu_w.f.qok_mask & 4u) == 0 && pu_sent(2, 0xF3) == 0); /* (when its power-up began is not known to the core: nothing is written for FW_UP_READY) */
    pu_run(pu_w.now + FW_UP_READY);
    CHECK(pu_w.f.qok_mask == FW_ALL_LEGS && !pu_b.d[2].enabled && pu_w.f.adopted_mask == 0 && pu_wrote_enabled == 0 && pu_wrote_early == 0);
}

static void a_fault_of_one_leg_does_not_end_the_boot_of_another(void) {
    pu_unpowered();
    for (int i = 0; i < FW_N; i++) pu_ans[i] = i == 0 ? 0.5 : 0.9, pu_en[i] = pu_ans[i] + 0.1;
    pu_b.d[0].refuse = 0x82; /* leg 0's drive refuses a setting: its boot fails while the others are not up yet */
    pu_switch_on();
    pu_run(pu_t_on + 0.6 + FW_UP_READY + 0.25);
    CHECK(pu_w.f.state == FW_FAULT && strstr(pu_w.f.fault, "leg 0: setting 0x82 refused") != NULL && pu_w.f.qok_mask == 0);
    pu_run(pu_t_on + 1.0 + BOOTED);
    CHECK(pu_w.f.state == FW_FAULT && pu_w.f.qok_mask == (FW_ALL_LEGS & ~1u) && pu_w.f.adopted_mask == 0 && pu_wrote_early == 0); /* the five boots went on to their origins */
    int n = pu_sent(0, 0x82);
    pu_run(pu_w.now + 1.0);
    CHECK(pu_sent(0, 0x82) == n); /* and the failed one is not asked again by itself */
}

static void a_leg_that_falls_silent_in_its_boot_does_not_end_the_boots_of_legs_not_up_yet(void) {
    pu_unpowered();
    for (int i = 0; i < FW_N; i++) pu_ans[i] = i == 0 ? 0.5 : 1.6, pu_en[i] = pu_ans[i] + 0.1;
    pu_gone[0] = 0.6 + FW_UP_READY + 0.18; /* leg 0's power-up is over, it is disabled by the core, and then its connector comes off in the middle of its boot */
    pu_switch_on();
    pu_run(pu_t_on + 0.6 + FW_UP_READY + 0.9);
    CHECK(pu_w.f.state == FW_FAULT && strstr(pu_w.f.fault, "legs [0]: no reply") != NULL && pu_w.f.qok_mask == 0 && pu_sent(0, 0xF3) == 1);
    pu_run(pu_t_on + 1.7 + BOOTED);
    CHECK(pu_w.f.state == FW_FAULT && pu_w.f.qok_mask == (FW_ALL_LEGS & ~1u) && pu_w.f.adopted_mask == 0 && pu_wrote_enabled == 0 && pu_wrote_early == 0); /* the five came up after the fault and have their origins */
    for (int i = 1; i < FW_N; i++) CHECK(!pu_b.d[i].enabled && pu_sent(i, 0xF3) == 1);
}

static void a_fresh_drive_that_stays_enabled_is_held_as_one_found_running(void) {
    pu_unpowered();
    pu_staggered();
    pu_b.d[4].stuck_on = true; /* F3 0 is not taken */
    pu_switch_on();
    pu_run(pu_t_on + pu_last_en() + BOOTED + 0.5);
    CHECK(pu_sent(4, 0xF3) == FW_UP_OFF_TRIES && pu_w.f.adopted_mask == 16u && pu_sent(4, 0xF7) == 1 && pu_sent(4, 0x92) == 0);
    CHECK(pu_w.f.state == FW_FAULT && strstr(pu_w.f.fault, "legs [4]: enabled at power-up") != NULL && pu_w.f.qok_mask == (FW_ALL_LEGS & ~16u));
    CHECK(pu_wrote_enabled == 0);
}

static void a_switch_on_before_the_wiring_is_known_boots_when_the_config_comes(void) {
    memset(&pu_b, 0, sizeof pu_b);
    memset(pu_up_done, 0, sizeof pu_up_done);
    memset(pu_said_en, 0, sizeof pu_said_en);
    pu_wrote_enabled = pu_wrote_early = 0;
    for (int i = 0; i < FW_N; i++) pu_b.d[i].pos = 12345 + 100 * i, pu_b.d[i].abs = 1000 + 50 * i;
    uw_init(&pu_w);
    pu_b.done = 0;
    pu_staggered();
    pu_w.now = 0.0;
    pu_switch_on();
    pu_run(1.5);
    CHECK(pu_w.n == 0 && pu_w.f.state == FW_BOOTING); /* no wiring: nothing is asked of any address */
    uw_identity_cal(&pu_w);
    pu_run(1.5 + BOOTED); /* (every drive says enabled at the first question: each is waited out from there) */
    CHECK(pu_w.f.state == FW_OFF && pu_w.f.qok_mask == FW_ALL_LEGS && pu_wrote_enabled == 0 && pu_wrote_early == 0);
    for (int i = 0; i < FW_N; i++) CHECK(!pu_b.d[i].enabled && pu_sent(i, 0xF3) == 1);
}

static void a_config_that_comes_while_the_switch_is_off_boots_nothing(void) {
    memset(&pu_b, 0, sizeof pu_b);
    memset(pu_up_done, 0, sizeof pu_up_done);
    memset(pu_said_en, 0, sizeof pu_said_en);
    memset(pu_powering, 0, sizeof pu_powering);
    pu_wrote_enabled = pu_wrote_early = 0;
    for (int i = 0; i < FW_N; i++) pu_b.d[i].pos = 12345 + 100 * i, pu_b.d[i].abs = 1000 + 50 * i, pu_ans[i] = pu_en[i] = pu_rdy[i] = -1;
    uw_init(&pu_w);
    pu_b.done = 0;
    pu_t_on = INFINITY;
    fw_supply(&pu_w.f, 0.0, true);
    fw_supply(&pu_w.f, 0.5, false); /* on, then off, before the host told the wiring */
    pu_w.now = 0.5;
    uw_identity_cal(&pu_w);
    pu_run(3.0);
    CHECK(pu_w.n == 0 && pu_w.f.state == FW_FAULT && strstr(pu_w.f.fault, "motor power off") != NULL); /* nobody is there to boot */
    pu_staggered();
    pu_switch_on();
    pu_run(pu_t_on + pu_last_en() + BOOTED);
    CHECK(pu_w.f.state == FW_OFF && pu_w.f.qok_mask == FW_ALL_LEGS && pu_wrote_enabled == 0 && pu_wrote_early == 0);
}

void ut_powerup_legs(void) {
    a_wiring_that_gives_a_drives_address_to_another_leg_takes_that_drives_wait_with_it();
    a_reboot_of_a_fresh_leg_whose_wait_had_ended_waits_again_for_the_drive_that_restarted();
    another_wiring_told_in_the_wait_is_taken_and_each_leg_keeps_the_angle_it_had();
    a_leg_whose_drive_never_answers_fails_alone_and_is_booted_when_it_comes();
    a_fault_of_one_leg_does_not_end_the_boot_of_another();
    a_leg_that_falls_silent_in_its_boot_does_not_end_the_boots_of_legs_not_up_yet();
    a_fresh_drive_that_stays_enabled_is_held_as_one_found_running();
    a_switch_on_before_the_wiring_is_known_boots_when_the_config_comes();
    a_config_that_comes_while_the_switch_is_off_boots_nothing();
}
#else
UT_NOT_RUN(ut_powerup_legs, "six legs (the Stewart's numbers)")
#endif
