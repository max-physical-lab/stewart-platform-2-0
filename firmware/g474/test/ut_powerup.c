/* The drives' power-up when the motor supply's switch goes on (firmware/g474/core/fw_run.c fw_supply, firmware/g474/core/fw_boot.c): the core boots every leg again by
 * itself, each leg on its own drive's answers, and the host sends nothing. A SERVO42D answers some time after its supply comes on and is enabled a
 * moment after that, each drive at its own time (bench 12-11): whatever the order, every leg ends with its origin and the machine off. A leg whose drive
 * fails does so alone. While the switch is off nothing is asked of a drive or sent to one. */
#include <math.h>
#include <string.h>

#include "ut.h"
#include "ut_drive.h"

static uw w;
static ubus b;
static double t_on;          /* when the switch went on */
static double ans[FW_N];     /* s after t_on drive i first answers (< 0: never) */
static double en[FW_N];      /* s after t_on drive i is enabled, its power-up state (< 0: it powers up disabled) */
static double gone[FW_N];    /* s after t_on drive i stops answering (0: never) */
static bool up_done[FW_N];
static int wrote_enabled;    /* settings, zeroes or F5s that reached a drive while it was enabled */

static bool acts(uint8_t c) { /* a frame that writes a setting, zeroes or moves */
    return c == 0x92 || c == 0xF5 || c == 0x8C || c == 0x82 || c == 0x83 || c == 0x96 || c == 0x95 || c == 0x9D || c == 0x4A || c == 0x01;
}

static void script(void) { /* the drives at w.now, by their power-up times */
    for (int i = 0; i < FW_N; i++) {
        b.d[i].mute = ans[i] < 0 || w.now < t_on + ans[i] || (gone[i] > 0 && w.now >= t_on + gone[i]);
        if (!up_done[i] && en[i] >= 0 && w.now >= t_on + en[i]) {
            up_done[i] = true;
            b.d[i].enabled = true;
            b.d[i].tgt = b.d[i].pos;
        }
    }
}

static void run(double until) {
    for (; w.now < until; w.now += 1e-4) {
        script();
        fw_run(&w.f, w.now);
        while (b.done < w.n) {
            const fw_frame *fr = &w.fr[b.done++];
            udrive *d = &b.d[fr->id - 1];
            if (d->enabled && acts(fr->d[0])) wrote_enabled++;
            if (fr->d[0] == 0x92 && !d->mute) d->pos = d->tgt = 0; /* its counter is zero where the shaft stands (the shared script leaves it) */
            ud_serve(&w, &b, fr);
        }
    }
}

static int sent(int leg, int code) { return b.d[leg].sent[code]; }

/* a G474 that reset: its supply's switch is off (the gate's pull-down), no drive answers, the boot fails (the bench before `power motor on`) */
static void unpowered_machine(void) {
    memset(&b, 0, sizeof b);
    memset(up_done, 0, sizeof up_done);
    memset(gone, 0, sizeof gone);
    wrote_enabled = 0;
    for (int i = 0; i < FW_N; i++) {
        b.d[i].pos = 12345 + 100 * i;
        b.d[i].abs = 1000 + 50 * i;
        ans[i] = en[i] = -1;
    }
    t_on = INFINITY;
    uw_init_cfg(&w, true);
    uw_identity_cal(&w);
    b.done = 0;
    run(1.0);
    CHECK(w.f.state == FW_FAULT && w.f.booted_mask == 0 && w.f.qok_mask == 0);
}

static void switch_on(void) {
    t_on = w.now;
    for (int i = 0; i < FW_N; i++) { /* a drive that had no power: nothing of its volatile state is left */
        b.d[i].enabled = b.d[i].tripped = false;
        up_done[i] = false;
    }
    fw_supply(&w.f, w.now, true);
}

static void staggered(void) { /* six drives, each at its own time: the order the bench showed is none in particular */
    static const double A[FW_N] = {0.60, 0.95, 0.70, 0.62, 0.90, 0.80}, E[FW_N] = {0.10, 0.20, 0.05, 0.30, 0.15, 0.25};
    for (int i = 0; i < FW_N; i++) ans[i] = A[i], en[i] = A[i] + E[i];
}

static void the_switch_on_boots_every_leg_whatever_order_the_drives_come_up_in_and_the_host_sends_nothing(void) {
    unpowered_machine();
    staggered();
    switch_on();
    CHECK(w.f.state == FW_BOOTING && !w.f.has_fault && w.f.fresh_mask == FW_ALL_LEGS); /* booting at once: the old fault is over */
    CHECK(!fw_power(&w.f, w.now, FW_POWER_RELEASE) && !fw_reboot(&w.f, w.now, 0)); /* and no power command is taken into the boot */
    run(t_on + 0.9);
    CHECK(w.f.state == FW_BOOTING); /* (some drives are up, some not: one boot, not a fault and a recovery) */
    run(t_on + 2.0);
    CHECK(w.f.state == FW_OFF && !w.f.has_fault && w.f.qok_mask == FW_ALL_LEGS && w.f.booted_mask == FW_ALL_LEGS);
    CHECK(w.f.adopted_mask == 0 && w.f.fresh_mask == 0 && w.f.reboot_mask == 0);
    CHECK(wrote_enabled == 0); /* nothing was written to a drive, zeroed or sent while it was enabled */
    for (int i = 0; i < FW_N; i++) {
        CHECK(!b.d[i].enabled && sent(i, 0xF3) == 1 && sent(i, 0x92) == 1); /* disabled once, by the core; its origin taken once */
        CHECK(sent(i, 0xF7) == 0 && sent(i, 0xF5) == 0); /* not held, not moved: not adopted */
        CHECK(w.f.leg[i].drive == DV_OFF && !w.f.leg[i].up);
    }
    CHECK(fw_power(&w.f, w.now, FW_POWER_ENABLE)); /* the machine is the one a cold boot leaves: Enable is taken */
}

static void a_drive_that_comes_up_enabled_in_the_middle_of_another_legs_boot_changes_nothing_for_that_leg(void) {
    /* the 12-11 deadlock's order: legs 0-2 are up and booting when 3-5 come up enabled. Each leg's boot is its own */
    unpowered_machine();
    for (int i = 0; i < FW_N; i++) ans[i] = i < 3 ? 0.5 : 0.8, en[i] = ans[i] + 0.1;
    switch_on();
    run(t_on + 0.75);
    CHECK((w.f.qok_mask & 7u) == 7u && (w.f.qok_mask & 56u) == 0 && w.f.state == FW_BOOTING); /* the first three have their origins, the others are not up yet */
    run(t_on + 2.0);
    CHECK(w.f.state == FW_OFF && w.f.qok_mask == FW_ALL_LEGS && w.f.adopted_mask == 0 && wrote_enabled == 0);
}

static void a_drive_that_powers_up_disabled_is_booted_as_it_stands_when_the_wait_is_over(void) {
    unpowered_machine();
    for (int i = 0; i < FW_N; i++) ans[i] = 0.5; /* (en < 0: never enabled by itself) */
    switch_on();
    run(t_on + FW_MPWR_UP_S - 0.1);
    CHECK(w.f.state == FW_BOOTING && w.f.qok_mask == 0); /* still waiting for a power-up state none of them will reach */
    for (int i = 0; i < FW_N; i++) CHECK(sent(i, 0x92) == 0 && sent(i, 0x8C) + sent(i, 0x82) == 0); /* and nothing was written meanwhile */
    run(t_on + FW_MPWR_UP_S + 0.5);
    CHECK(w.f.state == FW_OFF && w.f.qok_mask == FW_ALL_LEGS);
    for (int i = 0; i < FW_N; i++) CHECK(sent(i, 0xF3) == 0); /* nothing to disable */
}

static void a_leg_whose_drive_never_answers_fails_alone_and_is_booted_when_it_comes(void) {
    unpowered_machine();
    staggered();
    ans[2] = en[2] = -1; /* (its connector is off) */
    switch_on();
    run(t_on + FW_MPWR_UP_S + 1.0);
    CHECK(w.f.state == FW_FAULT && strstr(w.f.fault, "legs [2]: no reply") != NULL);
    CHECK(w.f.qok_mask == (FW_ALL_LEGS & ~4u) && w.f.adopted_mask == 0); /* the five others have their origins all the same */
    fw_status_t st;
    fw_status(&w.f, w.now, &st);
    CHECK(st.back == 0);
    ans[2] = w.now - t_on; /* it is plugged in: it powers up as the others did, enabled */
    en[2] = ans[2] + 0.2;
    run(w.now + 1.0);
    fw_status(&w.f, w.now, &st);
    CHECK(st.back == 4u && b.d[2].enabled); /* the heartbeat says it is back */
    CHECK(fw_reboot(&w.f, w.now, 2)); /* the host's one command for it; its drive is fresh still, so its boot disables it (no Release) */
    run(w.now + 0.5);
    CHECK(w.f.qok_mask == FW_ALL_LEGS && !b.d[2].enabled && w.f.adopted_mask == 0 && wrote_enabled == 0);
}

static void a_fault_of_one_leg_does_not_end_the_boot_of_another(void) {
    unpowered_machine();
    for (int i = 0; i < FW_N; i++) ans[i] = i == 0 ? 0.5 : 0.9, en[i] = ans[i] + 0.1;
    b.d[0].refuse = 0x82; /* leg 0's drive refuses a setting: its boot fails while the others are not up yet */
    switch_on();
    run(t_on + 0.8);
    CHECK(w.f.state == FW_FAULT && strstr(w.f.fault, "leg 0: setting 0x82 refused") != NULL && w.f.qok_mask == 0);
    run(t_on + 2.0);
    CHECK(w.f.state == FW_FAULT && w.f.qok_mask == (FW_ALL_LEGS & ~1u) && w.f.adopted_mask == 0); /* the five boots went on to their origins */
    int n = sent(0, 0x82);
    run(w.now + 1.0);
    CHECK(sent(0, 0x82) == n); /* and the failed one is not asked again by itself */
}

static void a_leg_that_falls_silent_in_its_boot_does_not_end_the_boots_of_legs_not_up_yet(void) {
    unpowered_machine();
    for (int i = 0; i < FW_N; i++) ans[i] = i == 0 ? 0.5 : 1.6, en[i] = ans[i] + 0.1;
    gone[0] = 0.78; /* leg 0 is up, disabled by the core (heard within a reply's wait of 0.5, enabled 0.6), and then its connector comes off in the middle of its boot */
    switch_on();
    run(t_on + 1.5);
    CHECK(w.f.state == FW_FAULT && strstr(w.f.fault, "legs [0]: no reply") != NULL && w.f.qok_mask == 0);
    run(t_on + 2.6);
    CHECK(w.f.state == FW_FAULT && w.f.qok_mask == (FW_ALL_LEGS & ~1u) && w.f.adopted_mask == 0 && wrote_enabled == 0); /* the five came up after the fault and have their origins */
    for (int i = 1; i < FW_N; i++) CHECK(!b.d[i].enabled && sent(i, 0xF3) == 1);
}

static void a_fresh_drive_that_stays_enabled_is_held_as_one_found_running(void) {
    unpowered_machine();
    staggered();
    b.d[4].stuck_on = true; /* F3 0 is not taken */
    switch_on();
    run(t_on + 2.5);
    CHECK(sent(4, 0xF3) == FW_UP_OFF_TRIES && w.f.adopted_mask == 16u && sent(4, 0xF7) == 1 && sent(4, 0x92) == 0);
    CHECK(w.f.state == FW_FAULT && strstr(w.f.fault, "legs [4]: enabled at power-up") != NULL && w.f.qok_mask == (FW_ALL_LEGS & ~16u));
    CHECK(wrote_enabled == 0);
}

static void with_the_switch_off_nothing_is_asked_of_a_drive_and_no_power_command_but_stop_is_taken(void) {
    unpowered_machine();
    staggered();
    switch_on();
    run(t_on + 2.0);
    CHECK(fw_power(&w.f, w.now, FW_POWER_ENABLE));
    run(w.now + 0.2); /* (short of the host-silence watchdog: this test sends no stream) */
    CHECK(w.f.state == FW_ON);
    double q[FW_N];
    for (int i = 0; i < FW_N; i++) q[i] = w.f.leg[i].q;
    fw_supply(&w.f, w.now, false);
    t_on = INFINITY;
    for (int i = 0; i < FW_N; i++) b.d[i].enabled = false, ans[i] = en[i] = -1;
    int at = w.n;
    CHECK(w.f.state == FW_FAULT && strstr(w.f.fault, "motor power off") != NULL && w.f.qok_mask == 0 && w.f.booted_mask == 0);
    for (int i = 0; i < FW_N; i++) CHECK(w.f.leg[i].drive == DV_OFF && fabs(w.f.leg[i].q_ref - q[i]) < 1e-12); /* no drive is on; each angle is the next origin's reference */
    fw_status_t st;
    fw_status(&w.f, w.now, &st);
    CHECK(st.back == 0); /* a drive heard a moment ago is not `back`: the host is not told to recover a leg whose supply is off */
    run(w.now + 5.0);
    CHECK(w.n == at); /* not one frame: no read, no heartbeat, no F5 */
    fw_status(&w.f, w.now, &st);
    CHECK(st.back == 0 && strstr(st.fault, "no reply") == NULL); /* and no fault of silence on top */
    CHECK(!fw_power(&w.f, w.now, FW_POWER_ENABLE) && strstr(w.f.err, "the motor supply is off") != NULL);
    CHECK(!fw_power(&w.f, w.now, FW_POWER_RELEASE) && !fw_power(&w.f, w.now, FW_POWER_CLEAR) && !fw_reboot(&w.f, w.now, 0));
    CHECK(fw_power(&w.f, w.now, FW_POWER_STOP) && w.f.state == FW_FAULT && w.n == at); /* a Stop is never refused; it has nothing to brake */
    /* on again: every leg's whole turn is the one nearest the angle it had (the cranks did not move) */
    staggered();
    switch_on();
    run(t_on + 2.0);
    CHECK(w.f.state == FW_OFF && w.f.qok_mask == FW_ALL_LEGS);
    for (int i = 0; i < FW_N; i++) CHECK(fabs(w.f.leg[i].q - q[i]) < 2e-3); /* (the scripted shaft stood where its F5 left it) */
}

static void a_switch_on_before_the_wiring_is_known_boots_when_the_config_comes(void) {
    memset(&b, 0, sizeof b);
    memset(up_done, 0, sizeof up_done);
    wrote_enabled = 0;
    for (int i = 0; i < FW_N; i++) b.d[i].pos = 12345 + 100 * i, b.d[i].abs = 1000 + 50 * i;
    uw_init_cfg(&w, true);
    b.done = 0;
    staggered();
    t_on = 0.0;
    fw_supply(&w.f, 0.0, true);
    run(1.5);
    CHECK(w.n == 0 && w.f.state == FW_BOOTING); /* no wiring: nothing is asked of any address */
    uw_identity_cal(&w);
    run(2.5);
    CHECK(w.f.state == FW_OFF && w.f.qok_mask == FW_ALL_LEGS && wrote_enabled == 0);
    for (int i = 0; i < FW_N; i++) CHECK(!b.d[i].enabled && sent(i, 0xF3) == 1);
}

static void the_unhardened_core_boots_again_at_once(void) { /* the Python model's core: its drives are in the state the boot wants, no wait */
    memset(&b, 0, sizeof b);
    for (int i = 0; i < FW_N; i++) b.d[i].pos = 12345 + 100 * i, b.d[i].abs = 1000 + 50 * i, ans[i] = 0.0, en[i] = -1;
    memset(up_done, 0, sizeof up_done);
    uw_init_cfg(&w, false);
    uw_identity_cal(&w);
    b.done = 0;
    t_on = 0.0;
    run(0.5);
    CHECK(w.f.state == FW_OFF && w.f.qok_mask == FW_ALL_LEGS);
    int asked[FW_N];
    for (int i = 0; i < FW_N; i++) asked[i] = sent(i, 0x3A);
    fw_supply(&w.f, w.now, false);
    CHECK(w.f.state == FW_FAULT);
    fw_supply(&w.f, w.now, true);
    run(w.now + 0.5);
    CHECK(w.f.state == FW_OFF && w.f.qok_mask == FW_ALL_LEGS);
    for (int i = 0; i < FW_N; i++) CHECK(sent(i, 0x3A) == 2 * asked[i] && sent(i, 0xF3) == 0); /* the boot's own questions, no more: no power-up wait */
}

static void a_config_that_comes_while_the_switch_is_off_boots_nothing(void) {
    memset(&b, 0, sizeof b);
    memset(up_done, 0, sizeof up_done);
    wrote_enabled = 0;
    for (int i = 0; i < FW_N; i++) b.d[i].pos = 12345 + 100 * i, b.d[i].abs = 1000 + 50 * i, ans[i] = en[i] = -1;
    uw_init_cfg(&w, true);
    b.done = 0;
    t_on = INFINITY;
    fw_supply(&w.f, 0.0, true);
    fw_supply(&w.f, 0.5, false); /* on, then off, before the host told the wiring */
    w.now = 0.5;
    uw_identity_cal(&w);
    run(3.0);
    CHECK(w.n == 0 && w.f.state == FW_FAULT && strstr(w.f.fault, "motor power off") != NULL); /* nobody is there to boot */
    staggered();
    switch_on();
    run(t_on + 2.0);
    CHECK(w.f.state == FW_OFF && w.f.qok_mask == FW_ALL_LEGS && wrote_enabled == 0);
}

void ut_powerup(void) {
    the_switch_on_boots_every_leg_whatever_order_the_drives_come_up_in_and_the_host_sends_nothing();
    a_drive_that_comes_up_enabled_in_the_middle_of_another_legs_boot_changes_nothing_for_that_leg();
    a_drive_that_powers_up_disabled_is_booted_as_it_stands_when_the_wait_is_over();
    a_leg_whose_drive_never_answers_fails_alone_and_is_booted_when_it_comes();
    a_fault_of_one_leg_does_not_end_the_boot_of_another();
    a_leg_that_falls_silent_in_its_boot_does_not_end_the_boots_of_legs_not_up_yet();
    a_fresh_drive_that_stays_enabled_is_held_as_one_found_running();
    with_the_switch_off_nothing_is_asked_of_a_drive_and_no_power_command_but_stop_is_taken();
    a_switch_on_before_the_wiring_is_known_boots_when_the_config_comes();
    a_config_that_comes_while_the_switch_is_off_boots_nothing();
    the_unhardened_core_boots_again_at_once();
}
