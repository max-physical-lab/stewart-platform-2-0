/* The drives' power-up when the motor supply's switch goes on (firmware/g474/core/fw_run.c fw_supply, firmware/g474/core/fw_boot.c): the core boots every leg again by
 * itself, each leg on its own drive's answers, and the host sends nothing. A SERVO42D answers some time after its supply comes on, says enabled a
 * moment after that, and ends its power-up 1.44-1.46 s later still: there it loads its power-up state (its count 0 where the shaft stands, enabled),
 * whatever was written to it before, and until then its count is its raw angle and a 0x92 is not taken (bench 12-11, fw_cfg.h). The scripted drives
 * do the same, each at its own times: nothing is written to one before its power-up ended, every leg ends with its origin and the machine off. A leg
 * whose drive fails does so alone. While the switch is off nothing is asked of a drive or sent to one. */
#include <math.h>
#include <string.h>

#include "fw_log.h"
#include "ut.h"
#include "ut_drive.h"

static uw w;
static ubus b;
static double t_on;          /* when the switch went on */
static double ans[FW_N];     /* s after t_on drive i first answers (< 0: never) */
static double en[FW_N];      /* s after t_on drive i says enabled (< 0: it powers up disabled) */
static double rdy[FW_N];     /* s after t_on drive i's power-up ends: it loads its power-up state (count 0 where it stands; enabled when en >= 0) */
static double gone[FW_N];    /* s after t_on drive i stops answering (0: never) */
static int hush_leg = -1;    /* a drive whose answers are lost from hush[0] to hush[1] s after t_on (-1: none) */
static double hush[2];
static bool said_en[FW_N], up_done[FW_N];
static bool powering[FW_N];  /* drive i is between its supply's on and its power-up's end */
static int wrote_enabled;    /* settings, zeroes or F5s that reached a drive while it was enabled */
static int wrote_early;      /* settings, zeroes, F5s or F3s that reached a drive before its power-up ended (each is undone or not taken) */
#define UP_END 1.46          /* s from a drive's saying enabled to its power-up's end (the bench: 1.44-1.46; the longest) */
#define UP_END_0 1.70        /* s from the first answer of a drive that does not say enabled to its power-up's end (the bench: first acknowledge 0.79 s, end 2.4925 s) */
#define BOOTED (FW_UP_READY + 0.4) /* s after the last drive said enabled by which every leg has its origin (the wait, the F3 0 and its settle, the boot) */

static bool acts(uint8_t c) { /* a frame that writes a setting, zeroes or moves */
    return c == 0x92 || c == 0xF5 || c == 0x8C || c == 0x82 || c == 0x83 || c == 0x96 || c == 0x95 || c == 0x9D || c == 0x4A || c == 0x01;
}

static void script(void) { /* the drives at w.now, by their power-up times */
    for (int i = 0; i < FW_N; i++) {
        b.d[i].mute = ans[i] < 0 || w.now < t_on + ans[i] || (gone[i] > 0 && w.now >= t_on + gone[i]) || (i == hush_leg && w.now >= t_on + hush[0] && w.now < t_on + hush[1]);
        if (!said_en[i] && en[i] >= 0 && w.now >= t_on + en[i]) {
            said_en[i] = true;
            b.d[i].enabled = true;
            b.d[i].tgt = b.d[i].pos;
        }
        if (powering[i] && !up_done[i] && w.now >= t_on + rdy[i]) { /* its power-up state, over whatever it was sent before */
            up_done[i] = true;
            powering[i] = false;
            b.d[i].enabled = en[i] >= 0;
            b.d[i].pos = b.d[i].tgt = 0;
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
            int k = fr->id - 1;
            if (d->enabled && acts(fr->d[0])) wrote_enabled++;
            if (powering[k] && !d->mute && (acts(fr->d[0]) || fr->d[0] == 0xF3)) wrote_early++;
            if (fr->d[0] == 0x92 && !d->mute && !powering[k]) d->pos = d->tgt = 0; /* its counter is zero where the shaft stands (the shared script leaves it); not taken by a drive still powering up */
            ud_serve(&w, &b, fr);
        }
    }
}

static int sent(int leg, int code) { return b.d[leg].sent[code]; }

/* a G474 that reset: its supply's switch is off (the gate's pull-down), no drive answers, the boot fails (the bench before `power motor on`) */
static void unpowered_machine(void) {
    memset(&b, 0, sizeof b);
    memset(up_done, 0, sizeof up_done);
    memset(said_en, 0, sizeof said_en);
    memset(powering, 0, sizeof powering);
    memset(gone, 0, sizeof gone);
    hush_leg = -1;
    wrote_enabled = wrote_early = 0;
    for (int i = 0; i < FW_N; i++) {
        b.d[i].pos = 12345 + 100 * i;
        b.d[i].abs = 1000 + 50 * i;
        ans[i] = en[i] = rdy[i] = -1;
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
    for (int i = 0; i < FW_N; i++) { /* a drive that had no power: nothing of its volatile state is left, and its count is its raw angle until its power-up ends */
        b.d[i].enabled = b.d[i].tripped = false;
        b.d[i].pos = b.d[i].tgt = 4000 + 700 * i;
        up_done[i] = said_en[i] = false;
        powering[i] = true;
        if (rdy[i] < 0) rdy[i] = en[i] >= 0 ? en[i] + UP_END : ans[i] + UP_END_0;
    }
    fw_supply(&w.f, w.now, true);
}

static double last_en(void) { /* s after t_on the last drive said enabled */
    double m = 0;
    for (int i = 0; i < FW_N; i++) m = fmax(m, en[i]);
    return m;
}

static void staggered(void) { /* six drives, each at its own time: the order the bench showed is none in particular */
    static const double A[FW_N] = {0.60, 0.95, 0.70, 0.62, 0.90, 0.80}, E[FW_N] = {0.10, 0.20, 0.05, 0.30, 0.15, 0.25};
    for (int i = 0; i < FW_N; i++) ans[i] = A[i], en[i] = A[i] + E[i], rdy[i] = -1;
}

static void the_switch_on_boots_every_leg_whatever_order_the_drives_come_up_in_and_the_host_sends_nothing(void) {
    unpowered_machine();
    staggered();
    switch_on();
    CHECK(w.f.state == FW_BOOTING && !w.f.has_fault && w.f.fresh_mask == FW_ALL_LEGS); /* booting at once: the old fault is over */
    CHECK(!fw_power(&w.f, w.now, FW_POWER_RELEASE) && !fw_reboot(&w.f, w.now, 0)); /* and no power command is taken into the boot */
    run(t_on + 0.9);
    CHECK(w.f.state == FW_BOOTING); /* (some drives are up, some not: one boot, not a fault and a recovery) */
    run(t_on + 2.6);
    CHECK(w.f.state == FW_BOOTING && w.f.qok_mask == 0); /* every drive has said enabled, some have ended their power-up: none is touched before its own wait is over */
    for (int i = 0; i < FW_N; i++) CHECK(sent(i, 0xF3) + sent(i, 0x92) == 0 && sent(i, 0x3A) > 20); /* only asked 0x3A, again and again */
    run(t_on + last_en() + BOOTED);
    CHECK(w.f.state == FW_OFF && !w.f.has_fault && w.f.qok_mask == FW_ALL_LEGS && w.f.booted_mask == FW_ALL_LEGS);
    CHECK(w.f.adopted_mask == 0 && w.f.fresh_mask == 0 && w.f.reboot_mask == 0);
    CHECK(wrote_enabled == 0); /* nothing was written to a drive, zeroed or sent while it was enabled */
    CHECK(wrote_early == 0); /* and nothing at all before its power-up had ended */
    double q[FW_N];
    for (int i = 0; i < FW_N; i++) q[i] = w.f.leg[i].q;
    run(w.now + 2.0);
    CHECK(w.f.state == FW_OFF && !w.f.has_fault && w.f.qok_mask == FW_ALL_LEGS); /* and the origins stand: no drive's count moves under them afterwards */
    for (int i = 0; i < FW_N; i++) CHECK(fabs(w.f.leg[i].q - q[i]) < 1e-9);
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
    run(t_on + 0.6 + BOOTED);
    CHECK((w.f.qok_mask & 7u) == 7u && (w.f.qok_mask & 56u) == 0 && w.f.state == FW_BOOTING); /* the first three have their origins, the others' power-ups are not over yet */
    run(t_on + 0.9 + BOOTED);
    CHECK(w.f.state == FW_OFF && w.f.qok_mask == FW_ALL_LEGS && w.f.adopted_mask == 0 && wrote_enabled == 0 && wrote_early == 0);
}

static void a_drive_that_powers_up_disabled_is_booted_as_it_stands_when_the_wait_is_over(void) {
    unpowered_machine();
    for (int i = 0; i < FW_N; i++) ans[i] = 0.5; /* (en < 0: never enabled by itself) */
    switch_on();
    run(t_on + 0.5 + FW_UP_HEARD - 0.05);
    CHECK(w.f.state == FW_BOOTING && w.f.qok_mask == 0); /* still waiting for a power-up state none of them will reach */
    for (int i = 0; i < FW_N; i++) CHECK(sent(i, 0x92) == 0 && sent(i, 0x8C) + sent(i, 0x82) == 0); /* and nothing was written meanwhile */
    run(t_on + 0.5 + FW_UP_HEARD + 0.5); /* each one's wait is FW_UP_HEARD from its own first answer */
    CHECK(w.f.state == FW_OFF && w.f.qok_mask == FW_ALL_LEGS);
    for (int i = 0; i < FW_N; i++) CHECK(sent(i, 0xF3) == 0); /* nothing to disable */
    CHECK(wrote_early == 0);
}

/* leg 3's drive gets its supply after the others (its own connector): it first answers `first` s after the switch and says enabled at `enabled`.
 * Until 12-11 evening the wait was cut FW_MPWR_UP_S after the switch for a drive that still said 0 there, and that drive was written inside its power-up */
static void late(double first, double enabled) {
    unpowered_machine();
    staggered();
    ans[3] = first, en[3] = enabled;
    switch_on();
    run(t_on + enabled + 1.0);
    CHECK(sent(3, 0xF3) + sent(3, 0x92) == 0 && (w.f.qok_mask >> 3 & 1) == 0 && wrote_early == 0); /* a second into its power-up nothing was written to it */
    run(t_on + enabled + BOOTED);
    CHECK(w.f.state == FW_OFF && !w.f.has_fault && w.f.qok_mask == FW_ALL_LEGS && w.f.adopted_mask == 0 && w.f.fresh_mask == 0);
    CHECK(wrote_early == 0 && wrote_enabled == 0 && !b.d[3].enabled && !w.f.leg[3].enabled && sent(3, 0xF3) == 1 && sent(3, 0x92) == 1);
    double q = w.f.leg[3].q;
    run(w.now + 2.0);
    CHECK(w.f.state == FW_OFF && !w.f.has_fault && fabs(w.f.leg[3].q - q) < 1e-9); /* and its origin stands */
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
    unpowered_machine();
    staggered();
    ans[3] = 3.2, en[3] = -1; /* (rdy: 3.2 + UP_END_0) */
    switch_on();
    run(t_on + 3.2 + UP_END_0);
    CHECK(sent(3, 0x92) == 0 && sent(3, 0x8C) + sent(3, 0x82) == 0 && wrote_early == 0 && w.f.leg[3].up);
    run(t_on + 3.2 + FW_UP_HEARD + 0.5);
    CHECK(w.f.state == FW_OFF && !w.f.has_fault && w.f.qok_mask == FW_ALL_LEGS && wrote_early == 0 && sent(3, 0xF3) == 0);
}

/* the wiring the host tells (fw_config: the origin is the whole turn nearest the leg's reference, else the CONFIG's window) */
static void wired(const int16_t *turns, int sign0, bool want) {
    uint8_t addr[FW_N];
    int8_t sign[FW_N];
    uint16_t cur[FW_N];
    for (int i = 0; i < FW_N; i++) addr[i] = (uint8_t)(i + 1), sign[i] = 1, cur[i] = FW_CURRENT_MA_DEFAULT;
    sign[0] = (int8_t)sign0;
    CHECK(fw_config(&w.f, w.now, addr, sign, turns, cur) == want);
}

/* the wiring with legs 0 and 4 exchanging their drives' addresses: the physical drives stay, the legs that read them change */
static void swapped(bool want) {
    static const int16_t T0[FW_N];
    uint8_t addr[FW_N] = {5, 2, 3, 4, 1, 6};
    int8_t sign[FW_N] = {1, 1, 1, 1, 1, 1};
    uint16_t cur[FW_N];
    for (int i = 0; i < FW_N; i++) cur[i] = FW_CURRENT_MA_DEFAULT;
    CHECK(fw_config(&w.f, w.now, addr, sign, T0, cur) == want);
}

static void a_wiring_that_gives_a_drives_address_to_another_leg_takes_that_drives_wait_with_it(void) {
    /* drive 5 (address 5) powers up late, drive 1 early: when the CONFIG moves them between legs, the wait of each stays with its drive. Until
     * 12-11 night the times and the fresh mark went by leg number: the leg now reading drive 5 inherited drive 1's finished wait and wrote to it
     * (10 frames) 1.5 s inside its power-up. */
    unpowered_machine();
    staggered();
    ans[4] = 2.0, en[4] = 2.3;
    switch_on();
    run(t_on + 2.9); /* drive 1's wait is over (its leg is disabling it or booting), drive 5's has 1.4 s to go */
    swapped(true);
    CHECK(w.f.leg[0].up && (w.f.fresh_mask & 1u)); /* the leg that reads drive 5 now waits for it */
    run(t_on + 2.3 + BOOTED);
    CHECK(w.f.state == FW_OFF && !w.f.has_fault && w.f.qok_mask == FW_ALL_LEGS && w.f.adopted_mask == 0);
    CHECK(wrote_early == 0 && wrote_enabled == 0);
    for (int i = 0; i < FW_N; i++) CHECK(!b.d[i].enabled);
}

static void a_reboot_of_a_fresh_leg_whose_wait_had_ended_waits_again_for_the_drive_that_restarted(void) {
    /* leg 2's boot fails after its wait (a setting refused), its connector then makes the drive power up again, and the host reboots the leg:
     * the times of the first wait are over, so without a new wait the reboot would write to the drive inside its second power-up */
    unpowered_machine();
    staggered();
    b.d[2].refuse = 0x82;
    switch_on();
    run(t_on + last_en() + BOOTED);
    CHECK(w.f.state == FW_FAULT && strstr(w.f.fault, "leg 2: setting 0x82 refused") != NULL && (w.f.fresh_mask >> 2 & 1) && !(w.f.qok_mask >> 2 & 1));
    b.d[2].refuse = 0;
    double now_s = w.now - t_on;
    ans[2] = now_s, en[2] = now_s + 0.05, rdy[2] = en[2] + UP_END; /* it powers up again */
    b.d[2].enabled = false;
    b.d[2].pos = b.d[2].tgt = 4700;
    up_done[2] = said_en[2] = false;
    powering[2] = true;
    int early = wrote_early, f3 = sent(2, 0xF3); /* (its first wait ended with the F3 0 that comes before the refused setting) */
    CHECK(fw_reboot(&w.f, w.now, 2));
    run(w.now + 0.1 + UP_END);
    CHECK((w.f.qok_mask >> 2 & 1) == 0 && wrote_early == early && sent(2, 0xF3) == f3); /* nothing written while it powers up */
    run(w.now + 2.0 + BOOTED);
    CHECK(w.f.qok_mask == FW_ALL_LEGS && wrote_early == early && !b.d[2].enabled && sent(2, 0xF3) == f3 + 1); /* then disabled once, as a fresh drive is */
}

static void another_wiring_told_in_the_wait_is_taken_and_each_leg_keeps_the_angle_it_had(void) {
    static const int16_t T0[FW_N], T2[FW_N] = {2, 2, 2, 2, 2, 2};
    memset(&b, 0, sizeof b);
    memset(up_done, 0, sizeof up_done);
    memset(said_en, 0, sizeof said_en);
    memset(powering, 0, sizeof powering);
    memset(gone, 0, sizeof gone);
    hush_leg = -1;
    wrote_enabled = wrote_early = 0;
    for (int i = 0; i < FW_N; i++) b.d[i].pos = 12345 + 100 * i, b.d[i].abs = 1000 + 50 * i, rdy[i] = -1;
    uw_init_cfg(&w, true);
    b.done = 0;
    w.now = 0.0;
    wired(T0, 1, true);
    staggered();
    switch_on();
    run(t_on + last_en() + BOOTED);
    CHECK(w.f.state == FW_OFF && w.f.qok_mask == FW_ALL_LEGS);
    double q[FW_N];
    for (int i = 0; i < FW_N; i++) q[i] = w.f.leg[i].q;
    fw_supply(&w.f, w.now, false);
    for (int i = 0; i < FW_N; i++) b.d[i].enabled = false, rdy[i] = -1;
    t_on = INFINITY;
    run(w.now + 3.2);
    switch_on();
    run(t_on + last_en() + 0.1);
    for (int i = 0; i < FW_N; i++) CHECK(w.f.leg[i].enabled && w.f.leg[i].up); /* every drive says enabled (its power-up state) and is waited out */
    /* the host's calibration changed meanwhile: a window two turns from where each leg stands. It is taken (a fresh drive's enabled is not a drive
     * held: until 12-11 evening this was refused with "Release it", which a boot does not take), and each leg's origin is still the whole turn
     * nearest the angle it had before its supply went off (until 12-11 evening the new wiring forgot that angle: the origin took the window, two
     * whole turns off, with no fault) */
    wired(T2, 1, true);
    for (int i = 0; i < FW_N; i++) CHECK(fabs(w.f.leg[i].q_ref - q[i]) < 1e-12 && w.f.leg[i].up);
    run(t_on + last_en() + BOOTED);
    CHECK(w.f.state == FW_OFF && w.f.qok_mask == FW_ALL_LEGS && wrote_early == 0 && wrote_enabled == 0);
    for (int i = 0; i < FW_N; i++) CHECK(fabs(w.f.leg[i].q - q[i]) < 2e-3 && !b.d[i].enabled && sent(i, 0x92) == 2);
    CHECK(strstr(w.f.fault, "by continuity, window 2") != NULL); /* and the console says the window was not the one taken */
    /* a wiring that reads a leg the other way is another frame: that leg's angle is not its reference any more */
    fw_supply(&w.f, w.now, false);
    for (int i = 0; i < FW_N; i++) b.d[i].enabled = false, rdy[i] = -1;
    t_on = INFINITY;
    run(w.now + 3.2);
    switch_on();
    run(t_on + 0.3);
    CHECK(isfinite(w.f.leg[0].q_ref) && isfinite(w.f.leg[1].q_ref));
    wired(T2, -1, true); /* (before any drive answered: each one's wait for an answer is the switch's still) */
    CHECK(isnan(w.f.leg[0].q_ref) && isfinite(w.f.leg[1].q_ref));
    for (int i = 0; i < FW_N; i++) CHECK(w.f.leg[i].up);
    run(t_on + last_en() + BOOTED);
    CHECK(w.f.state == FW_OFF && w.f.qok_mask == FW_ALL_LEGS && wrote_early == 0 && wrote_enabled == 0);
    for (int i = 1; i < FW_N; i++) CHECK(fabs(w.f.leg[i].q - q[i]) < 2e-3);
}

static void the_console_line_of_a_power_up_holds_a_time_past_a_long(void) { /* (a long is 32 bits on the G474: 2^31 ms is 24.8 days of uptime) */
    char line[64];
    fw_log_up(line, sizeof line, 2, 0.79, NAN, 3.0e6, 1);
    CHECK(strcmp(line, "U 2 790 -1 2147483647 1\n") == 0);
    fw_log_up(line, sizeof line, 5, -3.0e6, 1.03, 3.03, 0);
    CHECK(strcmp(line, "U 5 -2147483647 1030 3030 0\n") == 0);
}

static void a_full_fault_text_drops_its_oldest_causes_and_keeps_an_ambiguous_leg_and_the_newest(void) {
    /* the lane of #508 needs "leg N ambiguous: ..." in the text; six legs' "no reply" (and more) filled FW_FAULT_LEN first and the newest cause was lost */
    uw_init_cfg(&w, true);
    char m[FW_FAULT_LEN];
    snprintf(m, sizeof m, "leg 2 ambiguous: \xce\x94+9.7 deg from the last angle (over 25%% of a turn): no crank angle, CONFIG its q_ref, reboot it");
    fw_say(&w.f, "legs [0]: no reply 3\xc3\x97 150 ms (\xc2\xa7" "6)");
    fw_say(&w.f, m);
    for (int i = 1; i < FW_N; i++) {
        char t[64];
        snprintf(t, sizeof t, "legs [%d]: no reply 3\xc3\x97 150 ms (\xc2\xa7" "6)", i);
        fw_say(&w.f, t);
    }
    fw_say(&w.f, "leg 4: turn 1 by continuity, window 0");
    CHECK(strlen(w.f.fault) < FW_FAULT_LEN);
    CHECK(strstr(w.f.fault, m) != NULL); /* the ambiguous leg stays while older causes of another kind go */
    CHECK(strstr(w.f.fault, "leg 4: turn 1 by continuity, window 0") != NULL && strstr(w.f.fault, "legs [5]: no reply") != NULL); /* and the newest are there */
    CHECK(strstr(w.f.fault, "legs [0]: no reply") == NULL); /* the oldest went */
    size_t n = strlen(w.f.fault);
    fw_say(&w.f, "legs [5]: no reply 3\xc3\x97 150 ms (\xc2\xa7" "6)"); /* a cause already said is not added again */
    CHECK(strlen(w.f.fault) == n);
}

static void a_leg_whose_drive_never_answers_fails_alone_and_is_booted_when_it_comes(void) {
    unpowered_machine();
    staggered();
    ans[2] = en[2] = -1; /* (its connector is off) */
    switch_on();
    run(t_on + FW_MPWR_UP_S + 1.5);
    CHECK(w.f.state == FW_FAULT && strstr(w.f.fault, "legs [2]: no reply") != NULL);
    CHECK(w.f.qok_mask == (FW_ALL_LEGS & ~4u) && w.f.adopted_mask == 0); /* the five others have their origins all the same */
    fw_status_t st;
    fw_status(&w.f, w.now, &st);
    CHECK(st.back == 0);
    ans[2] = w.now - t_on; /* it is plugged in: it powers up as the others did */
    en[2] = ans[2] + 0.2;
    rdy[2] = en[2] + UP_END;
    powering[2] = true, up_done[2] = said_en[2] = false;
    b.d[2].pos = b.d[2].tgt = 5400;
    run(w.now + 1.0);
    fw_status(&w.f, w.now, &st);
    CHECK(st.back == 4u && b.d[2].enabled && powering[2]); /* the heartbeat says it is back; its power-up is not over */
    CHECK(fw_reboot(&w.f, w.now, 2)); /* the host's one command for it; its drive is fresh still: its power-up is waited out from here, then its boot disables it (no Release) */
    run(w.now + 1.0);
    CHECK((w.f.qok_mask & 4u) == 0 && sent(2, 0xF3) == 0); /* (when its power-up began is not known to the core: nothing is written for FW_UP_READY) */
    run(w.now + FW_UP_READY);
    CHECK(w.f.qok_mask == FW_ALL_LEGS && !b.d[2].enabled && w.f.adopted_mask == 0 && wrote_enabled == 0 && wrote_early == 0);
}

static void a_fault_of_one_leg_does_not_end_the_boot_of_another(void) {
    unpowered_machine();
    for (int i = 0; i < FW_N; i++) ans[i] = i == 0 ? 0.5 : 0.9, en[i] = ans[i] + 0.1;
    b.d[0].refuse = 0x82; /* leg 0's drive refuses a setting: its boot fails while the others are not up yet */
    switch_on();
    run(t_on + 0.6 + FW_UP_READY + 0.25);
    CHECK(w.f.state == FW_FAULT && strstr(w.f.fault, "leg 0: setting 0x82 refused") != NULL && w.f.qok_mask == 0);
    run(t_on + 1.0 + BOOTED);
    CHECK(w.f.state == FW_FAULT && w.f.qok_mask == (FW_ALL_LEGS & ~1u) && w.f.adopted_mask == 0 && wrote_early == 0); /* the five boots went on to their origins */
    int n = sent(0, 0x82);
    run(w.now + 1.0);
    CHECK(sent(0, 0x82) == n); /* and the failed one is not asked again by itself */
}

static void a_leg_that_falls_silent_in_its_boot_does_not_end_the_boots_of_legs_not_up_yet(void) {
    unpowered_machine();
    for (int i = 0; i < FW_N; i++) ans[i] = i == 0 ? 0.5 : 1.6, en[i] = ans[i] + 0.1;
    gone[0] = 0.6 + FW_UP_READY + 0.18; /* leg 0's power-up is over, it is disabled by the core, and then its connector comes off in the middle of its boot */
    switch_on();
    run(t_on + 0.6 + FW_UP_READY + 0.9);
    CHECK(w.f.state == FW_FAULT && strstr(w.f.fault, "legs [0]: no reply") != NULL && w.f.qok_mask == 0 && sent(0, 0xF3) == 1);
    run(t_on + 1.7 + BOOTED);
    CHECK(w.f.state == FW_FAULT && w.f.qok_mask == (FW_ALL_LEGS & ~1u) && w.f.adopted_mask == 0 && wrote_enabled == 0 && wrote_early == 0); /* the five came up after the fault and have their origins */
    for (int i = 1; i < FW_N; i++) CHECK(!b.d[i].enabled && sent(i, 0xF3) == 1);
}

static void a_drive_that_misses_a_question_late_in_its_power_up_is_still_waited_out(void) {
    /* a slow drive: it says enabled 2.5 s after the switch, so its power-up ends after FW_MPWR_UP_S; some of its answers are lost on the way */
    unpowered_machine();
    staggered();
    ans[0] = 2.3, en[0] = 2.5;
    hush_leg = 0, hush[0] = FW_MPWR_UP_S + 0.1, hush[1] = FW_MPWR_UP_S + 0.3;
    switch_on();
    run(t_on + 2.5 + BOOTED);
    CHECK(w.f.state == FW_OFF && w.f.qok_mask == FW_ALL_LEGS && wrote_early == 0 && wrote_enabled == 0); /* the lost answers ended no wait: its own FW_UP_READY did */
    hush_leg = -1;
}

static void a_fresh_drive_that_stays_enabled_is_held_as_one_found_running(void) {
    unpowered_machine();
    staggered();
    b.d[4].stuck_on = true; /* F3 0 is not taken */
    switch_on();
    run(t_on + last_en() + BOOTED + 0.5);
    CHECK(sent(4, 0xF3) == FW_UP_OFF_TRIES && w.f.adopted_mask == 16u && sent(4, 0xF7) == 1 && sent(4, 0x92) == 0);
    CHECK(w.f.state == FW_FAULT && strstr(w.f.fault, "legs [4]: enabled at power-up") != NULL && w.f.qok_mask == (FW_ALL_LEGS & ~16u));
    CHECK(wrote_enabled == 0);
}

static void with_the_switch_off_nothing_is_asked_of_a_drive_and_no_power_command_but_stop_is_taken(void) {
    unpowered_machine();
    staggered();
    switch_on();
    run(t_on + last_en() + BOOTED);
    CHECK(fw_power(&w.f, w.now, FW_POWER_ENABLE));
    run(w.now + 0.2); /* (short of the host-silence watchdog: this test sends no stream) */
    CHECK(w.f.state == FW_ON);
    double q[FW_N];
    for (int i = 0; i < FW_N; i++) q[i] = w.f.leg[i].q;
    fw_supply(&w.f, w.now, false);
    t_on = INFINITY;
    long stood[FW_N];
    for (int i = 0; i < FW_N; i++) stood[i] = b.d[i].pos, b.d[i].enabled = false, ans[i] = en[i] = rdy[i] = -1;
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
    (void)stood;
    run(t_on + last_en() + BOOTED);
    CHECK(w.f.state == FW_OFF && w.f.qok_mask == FW_ALL_LEGS && wrote_early == 0);
    for (int i = 0; i < FW_N; i++) CHECK(fabs(w.f.leg[i].q - q[i]) < 2e-3); /* (the scripted shaft stood where its F5 left it) */
}

static void a_supply_switched_off_in_the_wait_and_on_again_starts_every_wait_anew(void) {
    unpowered_machine();
    staggered();
    switch_on();
    run(t_on + last_en() + 0.6); /* every drive has said enabled, none's power-up is over */
    CHECK(w.f.state == FW_BOOTING && w.f.qok_mask == 0);
    for (int i = 0; i < FW_N; i++) CHECK(w.f.leg[i].up && !isnan(w.f.leg[i].up_en));
    fw_supply(&w.f, w.now, false);
    t_on = INFINITY;
    for (int i = 0; i < FW_N; i++) b.d[i].enabled = false, powering[i] = false, rdy[i] = -1;
    CHECK(w.f.state == FW_FAULT && strstr(w.f.fault, "motor power off") != NULL && w.f.fresh_mask == 0);
    int at = w.n;
    run(w.now + 3.2);
    CHECK(w.n == at); /* nothing is asked of a drive that was in its wait when its supply went */
    staggered();
    switch_on();
    for (int i = 0; i < FW_N; i++) CHECK(w.f.leg[i].up && isnan(w.f.leg[i].up_en) && isnan(w.f.leg[i].up_heard)); /* the times of the power-up before are not this one's */
    run(t_on + last_en() + 1.0);
    CHECK(w.f.state == FW_BOOTING && w.f.qok_mask == 0 && wrote_early == 0);
    run(t_on + last_en() + BOOTED);
    CHECK(w.f.state == FW_OFF && !w.f.has_fault && w.f.qok_mask == FW_ALL_LEGS && wrote_early == 0 && wrote_enabled == 0);
    for (int i = 0; i < FW_N; i++) CHECK(!b.d[i].enabled && sent(i, 0xF3) == 1 && sent(i, 0x92) == 1);
}

static void a_switch_on_before_the_wiring_is_known_boots_when_the_config_comes(void) {
    memset(&b, 0, sizeof b);
    memset(up_done, 0, sizeof up_done);
    memset(said_en, 0, sizeof said_en);
    wrote_enabled = wrote_early = 0;
    for (int i = 0; i < FW_N; i++) b.d[i].pos = 12345 + 100 * i, b.d[i].abs = 1000 + 50 * i;
    uw_init_cfg(&w, true);
    b.done = 0;
    staggered();
    w.now = 0.0;
    switch_on();
    run(1.5);
    CHECK(w.n == 0 && w.f.state == FW_BOOTING); /* no wiring: nothing is asked of any address */
    uw_identity_cal(&w);
    run(1.5 + BOOTED); /* (every drive says enabled at the first question: each is waited out from there) */
    CHECK(w.f.state == FW_OFF && w.f.qok_mask == FW_ALL_LEGS && wrote_enabled == 0 && wrote_early == 0);
    for (int i = 0; i < FW_N; i++) CHECK(!b.d[i].enabled && sent(i, 0xF3) == 1);
}

static void the_unhardened_core_boots_again_at_once(void) { /* the Python model's core: its drives are in the state the boot wants, no wait */
    memset(&b, 0, sizeof b);
    for (int i = 0; i < FW_N; i++) b.d[i].pos = 12345 + 100 * i, b.d[i].abs = 1000 + 50 * i, ans[i] = 0.0, en[i] = rdy[i] = -1;
    memset(up_done, 0, sizeof up_done);
    memset(said_en, 0, sizeof said_en);
    memset(powering, 0, sizeof powering);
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
    memset(said_en, 0, sizeof said_en);
    memset(powering, 0, sizeof powering);
    wrote_enabled = wrote_early = 0;
    for (int i = 0; i < FW_N; i++) b.d[i].pos = 12345 + 100 * i, b.d[i].abs = 1000 + 50 * i, ans[i] = en[i] = rdy[i] = -1;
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
    run(t_on + last_en() + BOOTED);
    CHECK(w.f.state == FW_OFF && w.f.qok_mask == FW_ALL_LEGS && wrote_enabled == 0 && wrote_early == 0);
}

void ut_powerup(void) {
    the_switch_on_boots_every_leg_whatever_order_the_drives_come_up_in_and_the_host_sends_nothing();
    a_drive_that_comes_up_enabled_in_the_middle_of_another_legs_boot_changes_nothing_for_that_leg();
    a_drive_that_powers_up_disabled_is_booted_as_it_stands_when_the_wait_is_over();
    the_waits_cover_the_measured_power_up_with_a_margin_and_are_not_longer_than_they_need_be();
    a_drive_whose_supply_comes_late_is_waited_out_from_its_own_answers();
    a_fresh_drive_first_heard_by_its_boot_that_does_not_say_enabled_is_waited_out_too();
    a_wiring_that_gives_a_drives_address_to_another_leg_takes_that_drives_wait_with_it();
    a_reboot_of_a_fresh_leg_whose_wait_had_ended_waits_again_for_the_drive_that_restarted();
    another_wiring_told_in_the_wait_is_taken_and_each_leg_keeps_the_angle_it_had();
    the_console_line_of_a_power_up_holds_a_time_past_a_long();
    a_full_fault_text_drops_its_oldest_causes_and_keeps_an_ambiguous_leg_and_the_newest();
    a_leg_whose_drive_never_answers_fails_alone_and_is_booted_when_it_comes();
    a_fault_of_one_leg_does_not_end_the_boot_of_another();
    a_leg_that_falls_silent_in_its_boot_does_not_end_the_boots_of_legs_not_up_yet();
    a_drive_that_misses_a_question_late_in_its_power_up_is_still_waited_out();
    a_fresh_drive_that_stays_enabled_is_held_as_one_found_running();
    with_the_switch_off_nothing_is_asked_of_a_drive_and_no_power_command_but_stop_is_taken();
    a_supply_switched_off_in_the_wait_and_on_again_starts_every_wait_anew();
    a_switch_on_before_the_wiring_is_known_boots_when_the_config_comes();
    a_config_that_comes_while_the_switch_is_off_boots_nothing();
    the_unhardened_core_boots_again_at_once();
}
