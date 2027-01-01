/* B7, POWER reboot of one drive: only off or fault, only a disabled leg with no crank angle (found running and released, or its
 * boot failed), nothing sent to any other drive, the leg's boot again and its qok bit up when it has an origin; Enable then
 * works. A leg found running again is held and the machine is in fault. */
#include "fw_cfg.h"
#include "ut.h"
#if FW_N == 6
#include <string.h>

#include "ut.h"
#include "ut_drive.h"

static uw w;
static ubus b;

static void boot(unsigned enabled_mask) {
    memset(&b, 0, sizeof b);
    for (int i = 0; i < FW_N; i++) {
        b.d[i].enabled = enabled_mask >> i & 1;
        b.d[i].pos = 12345 + 100 * i;
        b.d[i].abs = 1000 + 50 * i;
    }
    uw_init(&w);
    uw_identity_cal(&w);
    b.done = 0;
}

static int count_from(int n0, int leg, int code) {
    int n = 0;
    for (int k = n0; k < w.n; k++)
        if (w.fr[k].id == leg + 1 && w.fr[k].d[0] == code) n++;
    return n;
}

static int frames_to(int n0, int leg, const uint8_t *codes) { /* frames of these first bytes (0-terminated list) to the leg since n0 */
    int n = 0;
    for (const uint8_t *c = codes; *c; c++) n += count_from(n0, leg, *c);
    return n;
}

/* every leg's drive is up at power-up (all running: all adopted), released: all off, no crank angle */
static void released_machine(void) {
    boot(0x3F);
    ud_run(&w, &b, 1.0);
    CHECK(w.f.state == FW_FAULT && w.f.adopted_mask == 63 && w.f.qok_mask == 0);
    CHECK(fw_power(&w.f, w.now, FW_POWER_RELEASE));
    ud_run(&w, &b, w.now + 0.4);
    CHECK(w.f.state == FW_OFF && fw_legs_where(&w.f, 2) == 0);
}

static void a_released_machine_gets_its_angles_back_leg_by_leg_and_then_enables(void) {
    static const uint8_t MOVING[] = {0xF3, 0x92, 0xF5, 0xF7, 0x8C, 0x82, 0x83, 0x96, 0x95, 0x9D, 0x98, 0x4A, 0x01, 0};
    released_machine();
    CHECK(!fw_power(&w.f, w.now, FW_POWER_ENABLE) && strstr(w.f.err, "have no crank angle") != NULL);
    for (int leg = 0; leg < FW_N; leg++) {
        int at = w.n;
        CHECK(fw_reboot(&w.f, w.now, leg));
        ud_run(&w, &b, w.now + 0.2);
        CHECK(w.f.qok_mask == ((2u << leg) - 1) && w.f.booted_mask == 63 && !w.f.leg[leg].adopted);
        CHECK(count_from(at, leg, 0x92) == 1 && count_from(at, leg, 0x3A) >= 1); /* its own boot: asked 0x3A, zeroed at the origin */
        for (int o = 0; o < FW_N; o++)
            if (o != leg) CHECK(frames_to(at, o, MOVING) == 0); /* nobody else was written to, zeroed, enabled or moved */
    }
    CHECK(w.f.state == FW_OFF && w.f.qok_mask == 63);
    fw_status_t st;
    fw_status(&w.f, w.now, &st);
    CHECK(st.qok == 63 && isfinite(st.q[3]) && isfinite(st.t[3]));
    CHECK(fw_power(&w.f, w.now, FW_POWER_ENABLE)); /* every angle known again */
}

static void reboot_is_refused_where_it_could_hurt(void) {
    boot(0x04);
    ud_run(&w, &b, 1.0); /* leg 2 found running: held, fault, no angle for it */
    CHECK(w.f.state == FW_FAULT);
    int at = w.n;
    CHECK(!fw_reboot(&w.f, w.now, 2) && strstr(w.f.err, "reboot: leg 2 is not disabled") != NULL); /* held and running: Release first */
    CHECK(!fw_reboot(&w.f, w.now, 0) && strstr(w.f.err, "reboot: leg 0's crank angle is known") != NULL); /* a known angle is not retaken */
    CHECK(!fw_reboot(&w.f, w.now, 6) && strstr(w.f.err, "no leg 6") != NULL && !fw_reboot(&w.f, w.now, -1));
    ud_run(&w, &b, w.now + 0.05);
    CHECK(count_from(at, 2, 0x92) == 0 && count_from(at, 2, 0x8C) == 0); /* nothing written to it, not zeroed */
    CHECK(w.f.qok_mask == 0x3B && w.f.adopted_mask == 4);
    boot(0);
    ud_run(&w, &b, 0.6);
    CHECK(fw_power(&w.f, w.now, FW_POWER_ENABLE));
    CHECK(!fw_reboot(&w.f, w.now, 1) && strstr(w.f.err, "reboot: not while enabling (off or fault only)") != NULL);
    ud_run(&w, &b, w.now + 0.08);
    CHECK(w.f.state == FW_ON && !fw_reboot(&w.f, w.now, 1) && strstr(w.f.err, "reboot: not while on (off or fault only)") != NULL);
    CHECK(fw_power(&w.f, w.now, FW_POWER_STOP) && !fw_reboot(&w.f, w.now, 1) && strstr(w.f.err, "not while stopped") != NULL);
}

static void a_failed_boot_leg_reboots_while_the_others_are_held(void) {
    static const uint8_t MOVING[] = {0xF3, 0x92, 0xF7, 0x8C, 0x82, 0x83, 0x96, 0x95, 0x9D, 0x98, 0x4A, 0x01, 0};
    boot(0x01); /* leg 0 found running: held. Leg 5 never answers: the boot fails */
    b.d[5].mute = true;
    ud_run(&w, &b, 1.0);
    CHECK(w.f.state == FW_FAULT && strstr(w.f.fault, "legs [5]: no reply") != NULL && w.f.booted_mask == 31);
    CHECK(!fw_power(&w.f, w.now, FW_POWER_RELEASE) && strstr(w.f.err, "the boot failed") != NULL); /* (reboot or power-cycle) */
    b.d[5].mute = false;
    int at = w.n;
    CHECK(fw_reboot(&w.f, w.now, 5)); /* leg 5 only: state stays fault, leg 0 stays held */
    ud_run(&w, &b, w.now + 0.3);
    CHECK(w.f.booted_mask == 63 && (w.f.qok_mask >> 5 & 1) && w.f.state == FW_FAULT);
    CHECK(frames_to(at, 0, MOVING) == 0 && count_from(at, 0, 0xF5) == 0 && w.f.leg[0].drive == DV_ON); /* still held, by its own reference (an adopted drive gets no F5) */
    for (int o = 1; o < 5; o++) CHECK(frames_to(at, o, MOVING) == 0);
}

static void a_reboot_that_fails_stops_as_a_boot_does_and_one_that_finds_it_running_holds_it(void) {
    released_machine();
    b.d[1].mute = true;
    CHECK(fw_reboot(&w.f, w.now, 1));
    ud_run(&w, &b, w.now + 1.0);
    CHECK(w.f.state == FW_FAULT && strstr(w.f.fault, "legs [1]: no reply") != NULL && !(w.f.qok_mask >> 1 & 1) && w.f.reboot_mask == 0);
    b.d[1].mute = false;
    b.d[1].enabled = true; /* it comes back enabled */
    CHECK(fw_reboot(&w.f, w.now, 1));
    ud_run(&w, &b, w.now + 0.3);
    CHECK(w.f.state == FW_FAULT && w.f.leg[1].adopted && w.f.leg[1].drive == DV_ON && !(w.f.qok_mask >> 1 & 1));
    CHECK(strstr(w.f.fault, "leg 1: enabled at reboot") != NULL);
}

#define RUN(f) do { f(); CHECK(w.n < UW_MAX); } while (0) /* (a full frame log would refuse the core's frames: the run would mean nothing) */

void ut_reboot(void) {
    RUN(a_released_machine_gets_its_angles_back_leg_by_leg_and_then_enables);
    RUN(reboot_is_refused_where_it_could_hurt);
    RUN(a_failed_boot_leg_reboots_while_the_others_are_held);
    RUN(a_reboot_that_fails_stops_as_a_boot_does_and_one_that_finds_it_running_holds_it);
}
#else
UT_NOT_RUN(ut_reboot, "six legs (the Stewart's numbers)")
#endif
