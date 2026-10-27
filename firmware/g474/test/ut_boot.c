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

void ut_boot(void) {
    a_fresh_drive_is_provisioned_in_order();
    a_provisioned_drive_is_not_written();
    a_refused_write_is_a_fault_naming_it();
    a_mute_drive_faults_the_boot();
    the_unhardened_boot_is_the_pythons();
}
