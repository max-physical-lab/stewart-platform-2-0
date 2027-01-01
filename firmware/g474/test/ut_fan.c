/* The cooling fan (firmware/g474/core/fw_fan.c, fw_app.c): the level's run window and the start-up kick as the core has them, a FAN over the wire answered by a FANST
 * (the fan as the board has it), the duty the core gives the port (the PWM the HAL writes), a level out of range refused, and HEALTH's fan tail. */
#include "fw_cfg.h"
#include "ut.h"
#if FW_FAN
#include <string.h>

#include "fw_app.h"
#include "ut.h"

typedef struct {
    fw_app a;
    uint8_t out[128][FW_WIRE_OUT];
    size_t len[128];
    int nout;
    int pwm[32];  /* every duty the port was given, in order */
    int npwm;
} rig;

static rig r;

static bool can_tx(void *ctx, int bus, const fw_frame *f) { (void)ctx; (void)bus; (void)f; return true; }
static bool usb_write(void *ctx, const uint8_t *p, size_t n, bool droppable) {
    rig *x = ctx;
    (void)droppable;
    if (x->nout < 128) memcpy(x->out[x->nout], p, n), x->len[x->nout] = n;
    x->nout++;
    return true;
}
static void can_ec(void *ctx, int bus, uint8_t *tec, uint8_t *rec) { (void)ctx; (void)bus; *tec = *rec = 0; }
static void fan_pwm(void *ctx, int pm) {
    rig *x = ctx;
    if (x->npwm < 32) x->pwm[x->npwm] = pm;
    x->npwm++;
}

static void start(bool with_fan_port) {
    memset(&r, 0, sizeof r);
    fw_cfg_t cfg;
    fw_cfg_default(&cfg);
    fw_app_port io = {&r, can_tx, usb_write, NULL, can_ec, NULL, with_fan_port ? fan_pwm : NULL, NULL, NULL};
    fw_app_init(&r.a, &cfg, &io, FW_RESET_POWER, 10.0);
}

static void send_fan(double now, uint16_t seq, uint16_t level) {
    uint8_t body[7 + 2], f[32];
    body[0] = WT_FAN;
    memcpy(body + 1, &seq, 2);
    memcpy(body + 3, &level, 2);
    uint16_t crc = fw_crc16(body, 5);
    memcpy(body + 5, &crc, 2);
    size_t k = fw_cobs_encode(body, 7, f);
    f[k++] = 0;
    fw_app_rx(&r.a, now, f, k);
}

/* frame i, unframed (CRC checked): its body */
static bool up(int i, uint8_t *body, size_t *len) {
    uint8_t raw[FW_WIRE_OUT];
    bool ok = false;
    if (i < 0 || i >= r.nout || i >= 128 || r.len[i] < 2) return false;
    size_t m = fw_cobs_decode(r.out[i], r.len[i] - 1, raw, &ok);
    if (!ok || m < 3 || fw_crc16(raw, m - 2) != (uint16_t)(raw[m - 2] | raw[m - 1] << 8)) return false;
    memcpy(body, raw, m - 2);
    *len = m - 2;
    return true;
}

static uint16_t rd16(const uint8_t *p) { uint16_t v; memcpy(&v, p, 2); return v; }

static void the_window_and_the_kick_are_the_measured_ones(void) {
    CHECK(fw_fan_pm(0) == 0 && fw_fan_pm(1) == 110 && fw_fan_pm(10) == 111 && fw_fan_pm(500) == 145 && fw_fan_pm(1000) == 180);
    for (unsigned l = 1; l <= FW_FAN_LEVEL_MAX; l++) CHECK(fw_fan_pm(l) >= fw_fan_pm(l - 1) && fw_fan_pm(l) >= FW_FAN_PM_LO && fw_fan_pm(l) <= FW_FAN_PM_HI); /* monotone, inside the window */
    fw_fan f;
    memset(&f, 0, sizeof f);
    CHECK(fw_fan_duty(&f, 5.0) == 0);
    CHECK(fw_fan_set(&f, 500, 5.0)); /* 145 per mille from off is under the kick level: 160 for a second first */
    fw_fan_state s = fw_fan_get(&f, 5.0);
    CHECK(s.level == 500 && s.pm == 145 && s.duty == FW_FAN_KICK_PM && s.kick);
    CHECK(fw_fan_get(&f, 5.0 + FW_FAN_KICK_S - 0.001).duty == FW_FAN_KICK_PM);
    s = fw_fan_get(&f, 5.0 + FW_FAN_KICK_S);
    CHECK(s.duty == 145 && !s.kick); /* the kick is over exactly at its second */
    CHECK(fw_fan_set(&f, 1000, 7.0) && fw_fan_get(&f, 7.0).duty == 180 && !fw_fan_get(&f, 7.0).kick); /* running: no kick */
    CHECK(fw_fan_set(&f, 100, 8.0) && fw_fan_get(&f, 8.0).duty == fw_fan_pm(100) && !fw_fan_get(&f, 8.0).kick); /* (a change while running is no start) */
    CHECK(fw_fan_set(&f, 0, 9.0) && fw_fan_get(&f, 9.0).duty == 0);
    CHECK(fw_fan_set(&f, 900, 9.5) && fw_fan_get(&f, 9.5).duty == fw_fan_pm(900) && !fw_fan_get(&f, 9.5).kick); /* from off to a duty at or over the kick level: no kick */
    CHECK(fw_fan_set(&f, 0, 10.0) && fw_fan_set(&f, 1, 10.1) && fw_fan_get(&f, 10.1).kick); /* off again, a start again */
    CHECK(fw_fan_set(&f, 0, 10.4) && !fw_fan_get(&f, 10.4).kick && fw_fan_get(&f, 10.4).duty == 0); /* off ends a kick at once */
    CHECK(!fw_fan_set(&f, FW_FAN_LEVEL_MAX + 1, 11.0) && f.level == 0); /* out of range: refused, nothing changed */
}

static void a_fan_frame_sets_the_pin_and_is_answered_with_the_boards_state(void) {
    uint8_t b[FW_WIRE_OUT];
    size_t n;
    start(true);
    CHECK(r.npwm == 0 && r.a.fan_pin == 0); /* (the pin starts low: the port's init, not a call) */
    send_fan(10.5, 7, 500);
    CHECK(r.npwm == 1 && r.pwm[0] == FW_FAN_KICK_PM && r.a.ack == 7);
    CHECK(r.nout == 1 && up(0, b, &n) && b[0] == WT_FANST && n == 10);
    CHECK(rd16(b + 1) == 7 && rd16(b + 3) == 500 && rd16(b + 5) == 145 && rd16(b + 7) == FW_FAN_KICK_PM && b[9] == 1); /* seq, level, pm, duty now, kick */
    send_fan(10.6, 8, FW_FAN_QUERY); /* a query changes nothing and the port is not touched */
    CHECK(r.npwm == 1 && up(1, b, &n) && rd16(b + 1) == 8 && rd16(b + 3) == 500 && rd16(b + 7) == FW_FAN_KICK_PM && b[9] == 1);
    r.a.core.now = 11.4; /* a STATUS tick before the kick's end leaves the pin; the one after it brings the target */
    fw_app_report(&r.a);
    CHECK(r.npwm == 1);
    r.a.core.now = 11.5;
    fw_app_report(&r.a);
    CHECK(r.npwm == 2 && r.pwm[1] == 145);
    send_fan(12.0, 9, 0);
    CHECK(r.npwm == 3 && r.pwm[2] == 0);
    uint8_t z[FW_WIRE_OUT];
    size_t zn;
    bool found = false;
    for (int i = 0; i < r.nout; i++) found |= up(i, z, &zn) && z[0] == WT_FANST && rd16(z + 1) == 9 && rd16(z + 3) == 0 && rd16(z + 7) == 0 && z[9] == 0;
    CHECK(found);
}

static void a_level_out_of_range_is_refused_and_changes_nothing(void) {
    uint8_t b[FW_WIRE_OUT];
    size_t n;
    start(true);
    send_fan(10.5, 3, 1001);
    CHECK(r.npwm == 0 && r.a.fan.level == 0 && r.a.ack == 3);
    CHECK(r.nout == 1 && up(0, b, &n) && b[0] == WT_REPLY && rd16(b + 1) == 3 && b[3] == 0 && strstr((char *)b + 5, "fan: a level is 0-1000") != NULL);
    send_fan(10.6, 4, 65534);
    CHECK(r.npwm == 0 && r.nout == 2 && up(1, b, &n) && b[0] == WT_REPLY && b[3] == 0);
}

static void a_machine_with_no_fan_port_still_answers(void) {
    uint8_t b[FW_WIRE_OUT];
    size_t n;
    start(false);
    send_fan(10.5, 1, 1000);
    CHECK(r.nout == 1 && up(0, b, &n) && b[0] == WT_FANST && rd16(b + 5) == 180 && rd16(b + 7) == 180 && b[9] == 0);
}

static void health_carries_the_fan_as_its_last_tail(void) {
    uint8_t b[FW_WIRE_OUT];
    size_t n = 0;
    start(true);
    send_fan(10.5, 1, 500);
    r.nout = 0;
    r.a.core.now = 10.7;
    for (int i = 0; i < FW_HEALTH_TICKS; i++) fw_app_report(&r.a);
    bool found = false;
    for (int i = 0; i < r.nout; i++)
        if (up(i, b, &n) && b[0] == WT_HEALTH) {
            found = true;
            CHECK(n >= 62 && rd16(b + n - 62) == 500 && rd16(b + n - 60) == 145 && rd16(b + n - 58) == FW_FAN_KICK_PM && b[n - 56] == 1); /* level, pm, duty (the kick runs), kick: before the motor's 7 bytes, the ambiguity's 13, the downlink's 16, the host silences' 7 and the TARGET drops' 12 (#1158) */
        }
    CHECK(found);
}

void ut_fan(void) {
    the_window_and_the_kick_are_the_measured_ones();
    a_fan_frame_sets_the_pin_and_is_answered_with_the_boards_state();
    a_level_out_of_range_is_refused_and_changes_nothing();
    a_machine_with_no_fan_port_still_answers();
    health_carries_the_fan_as_its_last_tail();
}
#else
UT_NOT_RUN(ut_fan, "a fan")
#endif
