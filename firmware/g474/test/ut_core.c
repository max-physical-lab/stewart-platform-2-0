/* The core on its own, no drive behind it: it asks nothing until it is told the wiring, asks every address when it
 * is, gives up on a silent bus and says so, and refuses a command out of turn. */
#include <string.h>

#include "ut.h"
#include "ut_world.h"

static uw w; /* (big: static) */

#if FW_N == 6
#define LEGS "0, 1, 2, 3, 4, 5"
#else
#define LEGS "0, 1"
#endif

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
        can42d_cmd(&want, w.fr[i].id, 0x3A); /* the boot's first step: ask 0x3A before any write that could move it */
        if (w.fr[i].dlc == want.dlc && memcmp(w.fr[i].d, want.d, want.dlc) == 0) seen |= 1 << (w.fr[i].id - 1);
        CHECK(w.bus[i] == (w.fr[i].id - 1) / FW_PER_BUS);
    }
    CHECK(seen == (int)FW_ALL_LEGS);
}

static void a_silent_bus_faults_the_machine_in_the_words_the_python_uses(void) {
    uw_init(&w);
    uw_identity_cal(&w);
    #if FW_SUPPLY_SWITCH
    uw_run(&w, 1.0);
#else
    uw_run(&w, FW_BOOT_UP_S + 1.0); /* (with no switch the boot waits before it counts a miss) */
#endif
    CHECK(w.f.state == FW_FAULT && w.f.has_fault);
    CHECK(strstr(w.f.fault, "legs [" LEGS "]: no reply 3\xc3\x97 150 ms (\xc2\xa7" "6)") != NULL); /* one cause names all six, each on its own schedule (#679) */
    CHECK(!fw_power(&w.f, w.now, FW_POWER_ENABLE) && strstr(w.f.err, "have no origin (the boot failed)") != NULL); /* a fault is resumed by Enable (#953), but not one with no origins */
    CHECK(!fw_power(&w.f, w.now, FW_POWER_RELEASE) && strstr(w.f.err, "the boot failed") != NULL); /* no origins: power-cycle */
}

static void commands_out_of_turn_are_refused_with_the_reason(void) {
    uw_init(&w);
    uw_identity_cal(&w);
    CHECK(!fw_power(&w.f, 0.0, FW_POWER_ENABLE) && strcmp(w.f.err, "enable: not while booting") == 0);
    CHECK(!fw_power(&w.f, 0.0, FW_POWER_CLEAR) && strcmp(w.f.err, "clear: not while booting") == 0);
    CHECK(!fw_power(&w.f, 0.0, FW_POWER_RELEASE) && strcmp(w.f.err, "release: not while booting") == 0);
#if FW_SUPPLY_SWITCH
    CHECK(!fw_power(&w.f, 0.0, FW_POWER_STOP) && strcmp(w.f.err, "stop: not while booting") == 0);
#else
    CHECK(fw_power(&w.f, 0.0, FW_POWER_STOP)); /* a drive may be holding before the boot knows it */
#endif
}

void ut_core(void) {
    silent_until_wired();
    boot_asks_every_address();
    a_silent_bus_faults_the_machine_in_the_words_the_python_uses();
    commands_out_of_turn_are_refused_with_the_reason();
}
