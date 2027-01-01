/* A machine without supply switch, fan, lamp or ESP link (the gimbal): their commands are refused with the reason, and what its
 * header states differently from the Stewart's holds (current cap, endless turns, rest speed, check direction, acceleration). */
#include <string.h>

#include "ut.h"
#include "ut_app_fix.h"
#include "ut_world.h"

#if !FW_SUPPLY_SWITCH && !FW_FAN && !FW_LIGHT && !FW_ESP
static uw w;

static void refused(const uint8_t *body, size_t n, const char *why) {
    ua_start_link(FW_RESET_POWER, false, true); /* (a port that offers an ESP link all the same) */
    ua_send(10.0, body, n, false);
    CHECK(ua_reply_is(0, 7, false, why));
}

static void boards(void) {
    uint8_t b[32] = {WT_MPWR, 7, 0, 1, 0};
    refused(b, 4, "motor power: no supply switch on this machine");
    b[0] = WT_FAN;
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

static void bus_offs_while_the_transceiver_comes_up_are_no_fault(double since_boot, bool fault) {
    uw_init(&w);
    w.f.up_at = 100.0;
    for (int k = 0; k < 3; k++) fw_bus_off(&w.f, 100.0 + since_boot + 0.1 * k, 0);
    CHECK((w.f.state == FW_FAULT) == fault);
}

void ut_boards(void) {
    CHECK(fabs(FW_SLEW(0) - 26.179938779914941) < 1e-12); /* pan, rad/s: 1500 motor rpm through 6 */
    CHECK(fabs(FW_SLEW(1) - 39.269908169872416) < 1e-12); /* tilt, through 4 */
    bus_offs_while_the_transceiver_comes_up_are_no_fault(1.0, false);
    bus_offs_while_the_transceiver_comes_up_are_no_fault(FW_BOOT_UP_S + 1.0, true);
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
UT_NOT_RUN(ut_boards, "a machine without supply switch, fan, lamp and ESP link")
#endif
