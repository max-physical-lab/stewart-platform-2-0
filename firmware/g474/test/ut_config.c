/* The CONFIG (host/link/wire.py): which address is which leg, which way +q turns it, the turn counts. */
#include "fw_cfg.h"
#include "ut.h"
#if FW_N == 6
#include <string.h>

#include "ut.h"
#include "ut_world.h"
#include "vectors.h"

static uw w;
static const uint8_t ADDR[] = {3, 1, 2, 4, 5, 6};
static const int8_t SIGN[] = {1, -1, 1, -1, 1, -1};
static const int16_t TURNS[] = {0, -3, 5, 0, 1, 40};
static const uint16_t CURRENT[] = {3000, 1000, 100, 2500, 1500, 3000};

static void accepted_and_applied(void) {
    uw_init(&w);
    CHECK(fw_config(&w.f, 0.0, ADDR, SIGN, TURNS, CURRENT));
    CHECK(w.f.cfg_crc == V_CONFIG_CRC); /* the crc the host expects back in every STATUS */
    CHECK(w.f.cal_valid && w.f.use_turns);
    CHECK(fw_bus_of(&w.f, 0) == 0 && fw_bus_of(&w.f, 1) == 0 && fw_bus_of(&w.f, 2) == 0 && fw_bus_of(&w.f, 4) == 1);
    CHECK(w.f.bus[0].nlegs == 3 && w.f.bus[0].legs[0] == 0 && w.f.bus[0].legs[1] == 1 && w.f.bus[0].legs[2] == 2 && w.f.bus[1].legs[0] == 3 && w.f.bus[1].legs[2] == 5);
    CHECK(fw_leg_of(&w.f, 0, 3) == 0 && fw_leg_of(&w.f, 0, 1) == 1 && fw_leg_of(&w.f, 1, 3) == -1 && fw_leg_of(&w.f, 1, 9) == -1);
    CHECK(w.f.cfg.sign[1] == -1.0 && w.f.turns[5] == 40);
    uw_run(&w, 0.01);
    for (int i = 0; i < w.n; i++) CHECK(w.bus[i] == (w.fr[i].id - 1) / 3); /* every frame on the bus its address is wired to */
    CHECK(w.n >= 6);
    CHECK(fw_config(&w.f, 0.02, ADDR, SIGN, TURNS, CURRENT) && w.f.boot_sent); /* again: nothing restarts */
}

static void refused_with_the_reason(void) {
    uint8_t addr[6];
    int8_t sign[6];
    int16_t turns[6];
    memcpy(addr, ADDR, 6); memcpy(sign, SIGN, 6); memcpy(turns, TURNS, sizeof turns);
    uw_init(&w);
    addr[0] = 1; /* 1 twice */
    CHECK(!fw_config(&w.f, 0.0, addr, sign, turns, CURRENT) && strcmp(w.f.err, "config: addresses must be 1-6, each once") == 0);
    memcpy(addr, ADDR, 6);
    addr[5] = 0;
    CHECK(!fw_config(&w.f, 0.0, addr, sign, turns, CURRENT) && strcmp(w.f.err, "config: addresses must be 1-6, each once") == 0);
    memcpy(addr, ADDR, 6);
    sign[2] = 0;
    CHECK(!fw_config(&w.f, 0.0, addr, sign, turns, CURRENT) && strcmp(w.f.err, "config: a sign is +1 or -1") == 0);
    sign[2] = 1;
    turns[3] = -41;
    CHECK(!fw_config(&w.f, 0.0, addr, sign, turns, CURRENT) && strcmp(w.f.err, "config: a turn count is within +-40") == 0);
    uint16_t cur[6];
    memcpy(cur, CURRENT, sizeof cur);
    turns[3] = 0;
    cur[4] = 99; /* below the 42D's useful range */
    CHECK(!fw_config(&w.f, 0.0, addr, sign, turns, cur) && strcmp(w.f.err, "config: a working current is within 100-3000 mA") == 0);
    cur[4] = 3001; /* above its 3000 mA */
    CHECK(!fw_config(&w.f, 0.0, addr, sign, turns, cur) && strcmp(w.f.err, "config: a working current is within 100-3000 mA") == 0);
    CHECK(!w.f.cal_valid && w.f.cfg_crc == 0); /* nothing was taken */
}

static void another_current_is_another_config_and_restarts_the_boot_with_it(void) {
    uw_init(&w);
    CHECK(fw_config(&w.f, 0.0, ADDR, SIGN, TURNS, CURRENT) && w.f.current_ma[1] == 1000 && w.f.current_ma[2] == 100);
    uint32_t crc = w.f.cfg_crc;
    uint16_t other[6] = {1000, 1000, 1000, 1000, 1000, 1000};
    w.f.state = FW_OFF;
    CHECK(fw_config(&w.f, 1.0, ADDR, SIGN, TURNS, other) && w.f.cfg_crc != crc && w.f.current_ma[0] == 1000 && w.f.current_ma[5] == 1000);
    CHECK(w.f.state == FW_BOOTING && !w.f.boot_sent); /* as another wiring: the boot provisions every drive again */
}

static void a_change_restarts_the_core_only_while_booting_or_off(void) {
    uw_init(&w);
    CHECK(fw_config(&w.f, 0.0, ADDR, SIGN, TURNS, CURRENT));
    int16_t other[6];
    memcpy(other, TURNS, sizeof other);
    other[0] = 7;
    w.f.state = FW_ON; /* (a state reached with drives behind it in the co-simulation) */
    CHECK(!fw_config(&w.f, 1.0, ADDR, SIGN, other, CURRENT) && strcmp(w.f.err, "config: the machine is not off or booting: Release first") == 0);
    CHECK(w.f.turns[0] == 0 && w.f.state == FW_ON);
    w.f.state = FW_OFF;
    CHECK(fw_config(&w.f, 1.0, ADDR, SIGN, other, CURRENT) && w.f.turns[0] == 7 && w.f.state == FW_BOOTING && !w.f.boot_sent);
}

static void a_change_waits_for_a_step_under_way_or_a_held_drive_and_keeps_the_bus_off_history(void) {
    int16_t other[6];
    uw_init(&w);
    CHECK(fw_config(&w.f, 0.0, ADDR, SIGN, TURNS, CURRENT));
    memcpy(other, TURNS, sizeof other);
    other[0] = 7;
    fw_bus_off(&w.f, 1.0, 1); /* bus 1 went bus-off a moment ago */
    w.f.state = FW_OFF;
    w.f.ndue = 1; /* a Release's F3 0 still to go */
    CHECK(!fw_config(&w.f, 1.01, ADDR, SIGN, other, CURRENT) && strstr(w.f.err, "still being carried out") != NULL && w.f.turns[0] == 0);
    w.f.ndue = 0;
    w.f.leg[4].drive = DV_ON; /* a drive held */
    CHECK(!fw_config(&w.f, 1.01, ADDR, SIGN, other, CURRENT) && w.f.turns[0] == 0);
    w.f.leg[4].drive = DV_OFF;
    CHECK(fw_config(&w.f, 1.01, ADDR, SIGN, other, CURRENT) && w.f.turns[0] == 7 && w.f.state == FW_BOOTING);
    CHECK(w.f.bus[1].bus_offs[2] == 1000 && w.f.bus_fault_n == 1 && w.f.bus[1].quiet_until > 1.05); /* the 3-in-10-s count survives the restart */
}

static void origin_sets_a_legs_whole_turn_absolutely_and_moves_nothing(void) {
    uw_init(&w);
    CHECK(fw_config(&w.f, 0.0, ADDR, SIGN, TURNS, CURRENT));
    const double T = FW_TWO_PI / 16;
    int16_t k[6] = {FW_NO_TURN, FW_NO_TURN, FW_NO_TURN, FW_NO_TURN, FW_NO_TURN, FW_NO_TURN};
    k[1] = 5;
    CHECK(!fw_origin(&w.f, 1.0, k) && strstr(w.f.err, "not while booting") != NULL);
    w.f.state = FW_STOPPED;
    CHECK(!fw_origin(&w.f, 1.0, k) && strstr(w.f.err, "no crank angle") != NULL); /* legs without a q: no */
    w.f.qok_mask = 0x3F;
    w.f.state = FW_ON;
    CHECK(!fw_origin(&w.f, 1.0, k) && strstr(w.f.err, "not while on") != NULL);
    w.f.state = FW_STOPPED;
    for (int i = 0; i < FW_N; i++) { w.f.leg[i].q = 0.3 * i - 0.7; w.f.leg[i].c = 0.02 * i; w.f.leg[i].cmd = w.f.leg[i].q; }
    double q1 = w.f.leg[1].q, m1 = fw_motor(&w.f, 1, q1), frac = q1 - floor(q1 / T) * T;
    CHECK(fw_origin(&w.f, 1.1, k) && w.f.state == FW_STOPPED);
    CHECK(fabs(w.f.leg[1].q - (frac + 5 * T)) < 1e-12 && w.f.turns[1] == 5 && w.f.leg[1].cmd == w.f.leg[1].q);
    CHECK(fabs(fw_motor(&w.f, 1, w.f.leg[1].q) - m1) < 1e-9); /* what the drive is told: the same */
    CHECK(w.f.leg[0].q == -0.7 && w.f.turns[0] == TURNS[0] && w.f.turns[2] == TURNS[2]); /* the others stay */
    int16_t again[6];
    memcpy(again, TURNS, sizeof again);
    again[1] = 5;
    uint32_t crc = w.f.cfg_crc;
    CHECK(crc != V_CONFIG_CRC && fw_origin(&w.f, 1.2, k) && w.f.cfg_crc == crc && fabs(w.f.leg[1].q - (frac + 5 * T)) < 1e-12); /* asked again: the same */
    w.f.state = FW_OFF;
    CHECK(fw_config(&w.f, 1.3, ADDR, SIGN, again, CURRENT) && w.f.state == FW_OFF && w.f.cfg_crc == crc);
    w.f.state = FW_STOPPED;
    k[1] = 41;
    CHECK(!fw_origin(&w.f, 1.4, k) && strstr(w.f.err, "within +-40") != NULL && w.f.turns[1] == 5);
    k[1] = 3;
    w.f.state = FW_OFF;
    w.f.ndue = 1;
    CHECK(!fw_origin(&w.f, 1.5, k) && strstr(w.f.err, "still being carried out") != NULL);
    w.f.ndue = 0;
    CHECK(fw_origin(&w.f, 1.6, k) && w.f.turns[1] == 3 && fabs(w.f.leg[1].q - (frac + 3 * T)) < 1e-12); /* off: ok too */
}

void ut_config(void) {
    origin_sets_a_legs_whole_turn_absolutely_and_moves_nothing();
    a_change_waits_for_a_step_under_way_or_a_held_drive_and_keeps_the_bus_off_history();
    accepted_and_applied();
    refused_with_the_reason();
    another_current_is_another_config_and_restarts_the_boot_with_it();
    a_change_restarts_the_core_only_while_booting_or_off();
}
#else
UT_NOT_RUN(ut_config, "six legs (the Stewart's numbers)")
#endif
