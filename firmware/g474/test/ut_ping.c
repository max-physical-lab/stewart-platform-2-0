/* #412, the drive heartbeat: a leg with no crank angle is pinged at a low rate while the machine is off or in fault, and a drive that answers is
 * reported `back` (fw_status_t.back, the STATUS flags). The unanswered ping costs nothing: no miss, no giveup, no new fault. A leg whose boot is
 * under way, or that has its angle, is not reported; a booted leg is not pinged (its reads are the evidence); the unhardened core has none of it. */
#include <string.h>

#include "ut.h"
#include "ut_drive.h"

static uw w;
static ubus b;

static void power_up(unsigned muted, bool hardened) { /* a G474 that just reset; the drives of `muted` are without motor power */
    memset(&b, 0, sizeof b);
    for (int i = 0; i < FW_N; i++) {
        b.d[i].pos = 12345 + 100 * i;
        b.d[i].abs = 1000 + 50 * i;
        b.d[i].mute = muted >> i & 1;
    }
    uw_init_cfg(&w, hardened);
    uw_identity_cal(&w);
    b.done = 0;
}

static unsigned back_now(void) {
    fw_status_t st;
    fw_status(&w.f, w.now, &st);
    return st.back;
}

static int pings(int leg, int from) { /* 0x40 frames to the leg since frame `from` */
    int n = 0;
    for (int k = from; k < w.n; k++) n += w.fr[k].id == leg + 1 && w.fr[k].d[0] == 0x40;
    return n;
}

static void a_machine_with_no_motor_power_pings_each_silent_leg_at_a_low_rate_and_costs_no_fault(void) {
    power_up(FW_ALL_LEGS, true); /* the 24 V supply is off: no drive answers */
    ud_run(&w, &b, 1.0);
    CHECK(w.f.state == FW_FAULT && w.f.qok_mask == 0 && w.f.booted_mask == 0);
    fw_status_t st;
    fw_status(&w.f, w.now, &st);
    CHECK(st.pings && st.back == 0); /* the capability is reported, and nobody is back */
    char fault[FW_FAULT_LEN];
    memcpy(fault, w.f.fault, sizeof fault);
    int at = w.n;
    int64_t giveups[FW_N], asks[FW_N];
    for (int i = 0; i < FW_N; i++) giveups[i] = w.f.leg[i].giveups, asks[i] = w.f.leg[i].asks;
    ud_run(&w, &b, w.now + 4.0);
    for (int i = 0; i < FW_N; i++) {
        int n = pings(i, at);
        CHECK(n >= 7 && n <= 9); /* a period of FW_PING_PERIOD (0.5 s) a leg, plus the answer wait: ~2 Hz over 4 s */
        CHECK(w.f.leg[i].giveups == giveups[i] && w.f.leg[i].misses == 0 && w.f.leg[i].asks > asks[i]); /* a ping unanswered is no giveup and no miss */
    }
    CHECK(w.f.state == FW_FAULT && strcmp(w.f.fault, fault) == 0 && w.f.qok_mask == 0); /* no new fault, nothing enabled or released by itself */
    CHECK(back_now() == 0);
}

static void the_first_pings_of_the_legs_are_a_sixth_of_a_period_apart(void) {
    power_up(FW_ALL_LEGS, true);
    ud_run(&w, &b, 0.7);
    CHECK(w.f.state == FW_FAULT);
    int at = w.n; /* the boot's own 0x40 (its version step) are before the fault */
    ud_run(&w, &b, w.now + 0.6);
    double first[FW_N];
    for (int i = 0; i < FW_N; i++) first[i] = INFINITY;
    for (int k = at; k < w.n; k++)
        if (w.fr[k].d[0] == 0x40 && w.t[k] < first[w.fr[k].id - 1]) first[w.fr[k].id - 1] = w.t[k];
    for (int i = 0; i < FW_N; i++) CHECK(isfinite(first[i]));
    double lo = first[0], hi = first[0];
    for (int i = 1; i < FW_N; i++) lo = first[i] < lo ? first[i] : lo, hi = first[i] > hi ? first[i] : hi;
    CHECK(hi - lo > 0.2); /* staggered over the period, not six frames at once */
}

static void a_drive_that_returns_is_reported_within_one_period_and_dropped_when_it_goes_again(void) {
    power_up(FW_ALL_LEGS, true);
    ud_run(&w, &b, 1.0);
    CHECK(w.f.state == FW_FAULT && back_now() == 0);
    b.d[2].mute = false; /* the motor power comes (leg 2's drive first) */
    double t0 = w.now;
    unsigned seen = 0;
    while (w.now < t0 + 1.0 && !(seen = back_now())) ud_run(&w, &b, w.now + 0.01);
    CHECK(seen == 1u << 2);
    CHECK(w.now - t0 <= FW_PING_PERIOD + 0.05); /* within one period of the power (+ a status tick) */
    CHECK(w.f.state == FW_FAULT && w.f.qok_mask == 0); /* it reports, it recovers nothing by itself */
    ud_run(&w, &b, w.now + 1.0);
    CHECK(back_now() == 1u << 2); /* and stays reported while it answers, the others not */
    b.d[2].mute = true; /* the power goes again */
    t0 = w.now;
    while (w.now < t0 + 1.5 && back_now()) ud_run(&w, &b, w.now + 0.01);
    CHECK(back_now() == 0 && w.now - t0 <= FW_BACK_WINDOW + 0.01); /* dropped within the window */
    CHECK(w.f.state == FW_FAULT);
}

static void a_reported_leg_reboots_into_its_angle_and_is_then_neither_reported_nor_pinged(void) {
    power_up(FW_ALL_LEGS, true);
    ud_run(&w, &b, 1.0);
    for (int i = 0; i < FW_N; i++) b.d[i].mute = false;
    ud_run(&w, &b, w.now + 0.7);
    CHECK(back_now() == FW_ALL_LEGS && w.f.state == FW_FAULT);
    CHECK(fw_reboot(&w.f, w.now, 4));
    CHECK((back_now() & (1u << 4)) == 0); /* its boot is the recovery: not reported while it runs */
    ud_run(&w, &b, w.now + 0.3);
    CHECK(w.f.qok_mask == 1u << 4 && (back_now() & (1u << 4)) == 0); /* it has its angle */
    int at = w.n;
    ud_run(&w, &b, w.now + 2.0);
    CHECK(pings(4, at) == 0 && (back_now() & (1u << 4)) == 0); /* and is not asked again */
    for (int i = 0; i < FW_N; i++)
        if (i != 4) CHECK(!(w.f.qok_mask >> i & 1)); /* nothing else was recovered */
}

static void a_booted_leg_is_not_pinged_its_reads_are_the_evidence(void) {
    power_up(0, true);
    ud_run(&w, &b, 0.6);
    CHECK(w.f.state == FW_OFF && w.f.qok_mask == FW_ALL_LEGS && back_now() == 0);
    b.d[3].mute = true; /* a booted leg goes silent: no reply 3x, its angle forgotten, the machine in fault */
    ud_run(&w, &b, w.now + 1.0);
    CHECK(w.f.state == FW_FAULT && !(w.f.qok_mask >> 3 & 1) && back_now() == 0);
    int at = w.n;
    ud_run(&w, &b, w.now + 1.0);
    CHECK(pings(3, at) == 0); /* the read slots ask it already */
    b.d[3].mute = false;
    ud_run(&w, &b, w.now + 0.3);
    CHECK(back_now() == 1u << 3 && !(w.f.qok_mask >> 3 & 1)); /* its reads are answered again: back, with no angle */
}

static void no_ping_and_no_report_while_the_machine_is_on_or_for_the_unhardened_core(void) {
    power_up(0, true);
    ud_run(&w, &b, 0.6);
    CHECK(fw_power(&w.f, w.now, FW_POWER_ENABLE));
    ud_run(&w, &b, w.now + 0.1);
    CHECK(w.f.state == FW_ON && back_now() == 0);
    power_up(FW_ALL_LEGS, false); /* the Python model's core: no heartbeat, and its STATUS does not claim one */
    ud_run(&w, &b, 3.0);
    fw_status_t st;
    fw_status(&w.f, w.now, &st);
    CHECK(!st.pings && st.back == 0 && pings(0, 0) == 0);
}

void ut_ping(void) {
    a_machine_with_no_motor_power_pings_each_silent_leg_at_a_low_rate_and_costs_no_fault();
    the_first_pings_of_the_legs_are_a_sixth_of_a_period_apart();
    a_drive_that_returns_is_reported_within_one_period_and_dropped_when_it_goes_again();
    a_reported_leg_reboots_into_its_angle_and_is_then_neither_reported_nor_pinged();
    a_booted_leg_is_not_pinged_its_reads_are_the_evidence();
    no_ping_and_no_report_while_the_machine_is_on_or_for_the_unhardened_core();
}
