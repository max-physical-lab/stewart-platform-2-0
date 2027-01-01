/* The two-axis machine without fan, lamp or ESP link (the gimbal): their commands are refused with the reason, what its header
 * states differently from the Stewart's holds (current cap, endless turns, rest speed, check direction, acceleration), and its
 * motor supply, switched by the host after the state this board reports, is ruled as the Stewart's switch is. */
#include <string.h>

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

static void a_target_beyond_the_f5_window_is_refused(double past, bool taken) {
    uw_init(&w);
    w.f.state = FW_ON;
    w.f.qok_mask = FW_ALL_LEGS;
    w.f.host_quiet = false;
    for (int i = 0; i < FW_N; i++) w.f.leg[i].c = 0.0, w.f.leg[i].q = FW_Q_HI_OF(i, 0.0) - 0.001;
    fw_admit_reset(&w.f);
    double q[FW_N] = {w.f.leg[0].q + past, w.f.leg[1].q};
    CHECK(fw_usb(&w.f, 0.01, q, 0.0, false) == taken);
    CHECK((w.f.state == FW_ON) == taken);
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

#define CHECK_BOOTED() CHECK(w.f.state == FW_OFF && !w.f.has_fault && w.f.qok_mask == FW_ALL_LEGS)

static void power_that_comes_long_after_the_config_is_no_fault(double relay_lag) {
    board_reset(false);
    ud_run(&w, &b, 30.0);
    CHECK(w.n == 0 && w.f.unpowered); /* nothing is asked of a drive while the board says off */
    fw_supply(&w.f, w.now, true);
    drives_get_power(w.now + relay_lag);
    CHECK_BOOTED();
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

void ut_boards(void) {
    CHECK(fabs(FW_SLEW(0) - 26.179938779914941) < 1e-12); /* pan, rad/s: 1500 motor rpm through 6 */
    CHECK(fabs(FW_SLEW(1) - 39.269908169872416) < 1e-12); /* tilt, through 4 */
    power_that_comes_long_after_the_config_is_no_fault(0.0);
    power_that_comes_long_after_the_config_is_no_fault(2.0);
    off_and_on_again_boots_again_once_the_dwell_has_passed();
    a_board_reset_over_live_drives_moves_nothing_and_takes_them_over_at_on();
    a_relay_that_does_not_follow_is_a_no_reply_fault_and_reboot_recovers();
    boards();
    config_current_and_turns();
    rest_speed_is_a_motor_speed();
    the_check_stroke_has_a_fixed_direction();
    addresses_of_different_gears_are_not_swapped();
    a_target_beyond_the_f5_window_is_refused(0.0005, true);
    a_target_beyond_the_f5_window_is_refused(0.002, false);
    the_first_target_after_an_enable_is_held_to_the_acceleration_limit(0, 0.0015, true);  /* pan, 860 deg/s^2 */
    the_first_target_after_an_enable_is_held_to_the_acceleration_limit(0, 0.005, false);  /* pan, 2,865 */
    the_first_target_after_an_enable_is_held_to_the_acceleration_limit(1, 0.005, true);   /* tilt, 2,865 */
    the_first_target_after_an_enable_is_held_to_the_acceleration_limit(1, 0.012, false);  /* tilt, 6,875 */
}
#else
UT_NOT_RUN(ut_boards, "a two-axis machine without fan, lamp and ESP link")
#endif
