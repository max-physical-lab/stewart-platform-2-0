/* The hardened boot (controller-g474 §6 step 2) against scripted drives: every setting the machine relies on is read
 * back and written when it differs, each write is checked, and a refusal is a fault, never a machine that runs on
 * settings it does not have. (The ack-mode collision with real Drive models: tests/test_g474c_provision.py.) */
#include <string.h>

#include "ut.h"
#include "ut_drive.h"

static uw w;
static ubus b;

static void start(bool hardened) {
    uw_init_cfg(&w, hardened);
    uw_identity_cal(&w);
    b.done = 0;
}

/* leg i's writes in the order they went out */
static int writes_of(int leg, uint8_t *codes) {
    int n = 0;
    for (int k = 0; k < w.n; k++) {
        uint8_t c = w.fr[k].d[0];
        if (w.fr[k].id != leg + 1) continue;
        if (c == 0x8C || c == 0x82 || c == 0x83 || c == 0x96 || c == 0x95 || c == 0x9D || c == 0x98 || c == 0x4A || c == 0x01 || c == 0x92)
            codes[n++] = c;
    }
    return n;
}

static void a_fresh_drive_is_provisioned_in_order(void) {
    memset(&b, 0, sizeof b);
    start(true);
    ud_run(&w, &b, 1.0);
    static const uint8_t want[] = {0x8C, 0x82, 0x83, 0x96, 0x96, 0x95, 0x9D, 0x98, 0x4A, 0x01, 0x92};
    for (int i = 0; i < FW_N; i++) {
        uint8_t got[64];
        int n = writes_of(i, got);
        CHECK(n == (int)sizeof want && memcmp(got, want, sizeof want) == 0);
        CHECK(b.d[i].reg[0x8C][0][0] == 0 && b.d[i].reg[0x8C][0][1] == 0); /* ack mode off: 8C 00 00 */
        CHECK(b.d[i].reg[0x82][0][0] == 5 && b.d[i].reg[0x96][1][3] == 0);
        CHECK(b.d[i].sent[0x40] == 1); /* the firmware version, once */
    }
    CHECK(w.f.state == FW_OFF && w.f.booted_mask == 63);
}

static void a_provisioned_drive_is_not_written(void) {
    udrive keep[FW_N];
    memset(&b, 0, sizeof b);
    start(true);
    ud_run(&w, &b, 1.0);
    memcpy(keep, b.d, sizeof keep);
    memset(&b, 0, sizeof b); /* power cycle: the drives keep their settings (C4: no flash write for nothing) */
    memcpy(b.d, keep, sizeof keep);
    for (int i = 0; i < FW_N; i++) { b.d[i].writes = 0; b.d[i].sent[0x92] = 0; }
    start(true);
    ud_run(&w, &b, 1.0);
    for (int i = 0; i < FW_N; i++) {
        uint8_t got[64];
        int n = writes_of(i, got);
        /* only 0x98 (not kept), 0x01 (written blind) and the origin: no 0x8C/0x82/0x83/0x96/0x95/0x9D */
        CHECK(n == 3 && got[0] == 0x98 && got[1] == 0x01 && got[2] == 0x92);
        CHECK(b.d[i].writes == 2);
    }
    CHECK(w.f.state == FW_OFF);
}

/* the working current is the leg's own (CONFIG current_ma): each drive ends with its leg's value, and a changed value
 * rewrites that setting alone (a drive that already holds it is not written: C4) */
static void each_drive_gets_its_legs_working_current_and_a_change_rewrites_only_that(void) {
    static const uint16_t cur[FW_N] = {3000, 1000, 100, 2500, 1500, 3000};
    udrive keep[FW_N];
    memset(&b, 0, sizeof b);
    start(true);
    memcpy(w.f.current_ma, cur, sizeof cur);
    ud_run(&w, &b, 1.0);
    for (int i = 0; i < FW_N; i++) CHECK(b.d[i].reg[0x83][0][0] == cur[i] >> 8 && b.d[i].reg[0x83][0][1] == (cur[i] & 255));
    CHECK(w.f.state == FW_OFF);
    memcpy(keep, b.d, sizeof keep);
    memset(&b, 0, sizeof b); /* the G474 boots again over drives that kept their settings, leg 1 now asked for 500 mA */
    memcpy(b.d, keep, sizeof keep);
    for (int i = 0; i < FW_N; i++) { b.d[i].writes = 0; b.d[i].sent[0x92] = 0; }
    start(true);
    memcpy(w.f.current_ma, cur, sizeof cur);
    w.f.current_ma[1] = 500;
    ud_run(&w, &b, 1.0);
    for (int i = 0; i < FW_N; i++) CHECK(b.d[i].writes == (i == 1 ? 3 : 2)); /* 0x98 and 0x01 as ever, and for leg 1 the 0x83 */
    CHECK(b.d[1].reg[0x83][0][0] == 500 >> 8 && b.d[1].reg[0x83][0][1] == (500 & 255));
    CHECK(b.d[0].reg[0x83][0][0] == 3000 >> 8 && b.d[0].reg[0x83][0][1] == (3000 & 255));
}

static void a_refused_write_is_a_fault_naming_it(void) {
    static const int codes[] = {0x8C, 0x82, 0x83, 0x96, 0x95, 0x4A, 0x9D, 0x98, 0x01};
    for (size_t k = 0; k < sizeof codes / sizeof codes[0]; k++) {
        memset(&b, 0, sizeof b);
        b.d[2].refuse = codes[k];
        start(true);
        ud_run(&w, &b, 1.0);
        char want[40];
        snprintf(want, sizeof want, "leg 2: setting 0x%02X refused", codes[k]);
        CHECK(w.f.state == FW_FAULT && strstr(w.f.fault, want) != NULL);
        CHECK(w.f.booted_mask != 63); /* never off with a drive unprovisioned */
    }
}

static void a_mute_drive_faults_the_boot(void) {
    memset(&b, 0, sizeof b);
    b.d[4].mute = true;
    start(true);
    ud_run(&w, &b, 2.0);
    CHECK(w.f.state == FW_FAULT && strstr(w.f.fault, "legs [4]") != NULL);
}

static void the_unhardened_boot_is_the_pythons(void) {
    memset(&b, 0, sizeof b);
    start(false);
    ud_run(&w, &b, 1.0);
    uint8_t got[64];
    int n = writes_of(0, got);
    CHECK(n == 3 && got[0] == 0x9D && got[1] == 0x98 && got[2] == 0x92);
    CHECK(w.f.state == FW_OFF);
}

static bool last_f5(int leg, int *rpm, int *acc, int32_t *counts) {
    for (int k = w.n - 1; k >= 0; k--)
        if (w.fr[k].id == leg + 1 && w.fr[k].d[0] == 0xF5) {
            *rpm = (w.fr[k].d[1] << 8) | w.fr[k].d[2];
            *acc = w.fr[k].d[3];
            *counts = (int32_t)(((uint32_t)w.fr[k].d[4] << 16 | (uint32_t)w.fr[k].d[5] << 8 | w.fr[k].d[6]) << 8) >> 8;
            return true;
        }
    return false;
}

/* B2: the drive's own 0x3A decides, not a reset flag: an enabled drive is adopted (nothing written, no 0x92), held
 * where it stands with a slow F5, its q relative (qok 0), the rest of the machine booted, and the boot ends in fault */
static void an_enabled_drive_is_adopted_and_held_not_written_or_zeroed(void) {
    memset(&b, 0, sizeof b);
    b.d[2].enabled = true;
    b.d[2].pos = 12345;
    start(true);
    ud_run(&w, &b, 1.0);
    CHECK(w.f.state == FW_FAULT && strstr(w.f.fault, "legs [2]: enabled at power-up") != NULL && w.f.booted_mask == 63);
    CHECK(w.f.adopted_mask == 4 && w.f.qok_mask == 0x3B);
    CHECK(b.d[2].writes == 1 && b.d[2].sent[0x92] == 0 && b.d[2].sent[0x9D] == 0 && b.d[2].sent[0x8C] == 0 && b.d[2].sent[0x98] == 1);
    for (int i = 0; i < FW_N; i++)
        if (i != 2) CHECK(b.d[i].writes == 10 && b.d[i].sent[0x92] == 1 && b.d[i].sent[0xF5] == 0); /* the rest is provisioned, left disabled */
    int rpm, acc;
    int32_t counts;
    CHECK(last_f5(2, &rpm, &acc, &counts) && rpm == FW_ADOPT_RPM && acc == FW_ADOPT_ACC && counts == 12345); /* held where it was read */
    fw_status_t st;
    fw_status(&w.f, w.now, &st);
    CHECK(st.qok == 0x3B && isnan(st.q[2]) && isnan(st.t[2]) && isfinite(st.q[0]) && isfinite(st.t[0])); /* STATUS: no pose for it */
    CHECK(fabs(w.f.leg[2].q - 12345 * (FW_TWO_PI / FW_ABS_AXIS) / 16) < 1e-9); /* (inside: relative to its power-up pose) */
    CHECK(!fw_power(&w.f, w.now, FW_POWER_ENABLE)); /* faults refuse, and so would an off machine with no crank angle for leg 2 */
}

static void the_reset_cause_decides_nothing_all_disabled_boots_to_off(void) {
    memset(&b, 0, sizeof b);
    start(true);
    ud_run(&w, &b, 1.0);
    CHECK(w.f.state == FW_OFF && w.f.adopted_mask == 0 && w.f.qok_mask == 63);
    CHECK(fw_power(&w.f, w.now, FW_POWER_ENABLE));
}

static void an_enabled_drive_that_stays_silent_still_faults_the_boot(void) {
    memset(&b, 0, sizeof b);
    b.d[1].enabled = true;
    b.d[1].mute = true;
    start(true);
    ud_run(&w, &b, 2.0);
    CHECK(w.f.state == FW_FAULT && strstr(w.f.fault, "no reply") != NULL);
}

void ut_boot(void) {
    an_enabled_drive_is_adopted_and_held_not_written_or_zeroed();
    the_reset_cause_decides_nothing_all_disabled_boots_to_off();
    an_enabled_drive_that_stays_silent_still_faults_the_boot();
    a_fresh_drive_is_provisioned_in_order();
    a_provisioned_drive_is_not_written();
    each_drive_gets_its_legs_working_current_and_a_change_rewrites_only_that();
    a_refused_write_is_a_fault_naming_it();
    a_mute_drive_faults_the_boot();
    the_unhardened_boot_is_the_pythons();
}
