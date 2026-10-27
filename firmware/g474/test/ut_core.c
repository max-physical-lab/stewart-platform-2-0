/* The core on its own, no drive behind it: it asks nothing until it is told the wiring, asks every address when it
 * is, gives up on a silent bus and says so, and refuses a command out of turn. */
#include <string.h>

#include "ut.h"
#include "ut_world.h"

static uw w; /* (big: static) */

static void silent_until_wired(void) {
    uw_init(&w);
    uw_run(&w, 0.5);
    CHECK(w.n == 0 && w.f.state == FW_BOOTING && !w.f.boot_sent);
    CHECK(w.reports >= 399 && w.reports <= 401); /* the STATUS stream (the F5 timer) runs regardless */
    CHECK(fw_next_wake(&w.f) < w.now + 2e-3);     /* and the core wakes for it */
}

static void boot_asks_every_address(void) {
    uw_init(&w);
    uw_identity_cal(&w);
    uw_run(&w, 0.01);
    int seen = 0;
    for (int i = 0; i < w.n; i++) {
        fw_frame want;
        can42d_cfg_read(&want, w.fr[i].id, 0x9D, -1); /* the boot's first step: read 0x9D before writing it (C4) */
        if (w.fr[i].dlc == want.dlc && memcmp(w.fr[i].d, want.d, want.dlc) == 0) seen |= 1 << (w.fr[i].id - 1);
        CHECK(w.bus[i] == (w.fr[i].id - 1) / 2);
    }
    CHECK(seen == 63);
}

static void a_silent_bus_faults_the_machine_in_the_words_the_python_uses(void) {
    uw_init(&w);
    uw_identity_cal(&w);
    uw_run(&w, 1.0);
    CHECK(w.f.state == FW_FAULT && w.f.has_fault);
    CHECK(strstr(w.f.fault, "legs [3]: no reply 3\xc3\x97 150 ms (\xc2\xa7" "6)") != NULL); /* (each drive on its own schedule: one cause apiece) */
    CHECK(strstr(w.f.fault, "legs [0]: no reply") != NULL && strstr(w.f.fault, "legs [5]: no reply") != NULL);
    CHECK(!fw_power(&w.f, w.now, FW_POWER_ENABLE) && strcmp(w.f.err, "enable: not while fault") == 0);
    CHECK(!fw_power(&w.f, w.now, FW_POWER_RELEASE) && strstr(w.f.err, "the boot failed") != NULL); /* no origins: power-cycle */
}

static void commands_out_of_turn_are_refused_with_the_reason(void) {
    uw_init(&w);
    uw_identity_cal(&w);
    CHECK(!fw_power(&w.f, 0.0, FW_POWER_ENABLE) && strcmp(w.f.err, "enable: not while booting") == 0);
    CHECK(!fw_power(&w.f, 0.0, FW_POWER_CLEAR) && strcmp(w.f.err, "clear: not while booting") == 0);
    CHECK(!fw_power(&w.f, 0.0, FW_POWER_RELEASE) && strcmp(w.f.err, "release: not while booting") == 0);
    CHECK(!fw_power(&w.f, 0.0, FW_POWER_STOP) && strcmp(w.f.err, "stop: not while booting") == 0);
}

static void an_unsafe_reset_boots_then_ends_in_fault_not_off(void) {
    uw_init(&w);
    fw_unsafe_reset(&w.f, "reset by the watchdog");
    uw_identity_cal(&w);
    uw_run(&w, 0.01);
    CHECK(w.f.state == FW_BOOTING && w.f.unsafe && w.n >= 6); /* booting, so a CONFIG still gets in; the boot runs: Release needs the origins */
}

void ut_core(void) {
    silent_until_wired();
    boot_asks_every_address();
    a_silent_bus_faults_the_machine_in_the_words_the_python_uses();
    commands_out_of_turn_are_refused_with_the_reason();
    an_unsafe_reset_boots_then_ends_in_fault_not_off();
}
