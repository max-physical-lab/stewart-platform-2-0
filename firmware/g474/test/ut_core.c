/* The core on its own, no drive behind it: it asks nothing until it is told the wiring, asks every address when it
 * is, gives up on a silent bus and says so, and refuses a command out of turn. */
#include <string.h>

#include "ut.h"
#include "fw_can42d.h"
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
    uw_run(&w, 1.0);
    CHECK(w.f.state == FW_FAULT && w.f.has_fault);
    CHECK(strstr(w.f.fault, "legs [" LEGS "]: no reply 3\xc3\x97 150 ms (\xc2\xa7" "6)") != NULL); /* one cause names all six, each on its own schedule (#679) */
    CHECK(!fw_power(&w.f, w.now, FW_POWER_ENABLE) && strstr(w.f.err, "have no origin (the boot failed)") != NULL); /* a fault is resumed by Enable (#953), but not one with no origins */
    CHECK(!fw_power(&w.f, w.now, FW_POWER_RELEASE) && strstr(w.f.err, "the boot failed") != NULL); /* no origins: power-cycle */
}

/* an F5 waiting for its bus is in the count the drive had: when the drive turns out to have restarted, or stops answering, it is not sent */
static void a_queued_f5_dies_with_the_count_it_was_made_in(bool silent) {
    uw_init(&w);
    uw_identity_cal(&w);
    uw_run(&w, 0.01);
    w.f.state = FW_ON;
    w.f.qok_mask = FW_ALL_LEGS;
    w.f.leg[1].q = 0.1, w.f.leg[1].t_read = w.now, w.f.leg[1].c = 0.0;
    fw_frame fr;
    can42d_f5(&fr, w.f.addr[1], 100, 0, 5000);
    w.refuse = true; /* the bus does not take it: it stays queued */
    fw_ctl_push(&w.f, 1, &fr);
    CHECK(fw_ctl_pending(&w.f, 0xF5) == 2U);
    if (silent) fw_drives_silent(&w.f, 2U, "silent");
    else fw_got_pos(&w.f, 1, 200.0, w.now + 0.01);
    CHECK(w.f.state == FW_FAULT && !(fw_ctl_pending(&w.f, 0xF5) & 2U));
    w.refuse = false;
    int at = w.n;
    uw_run(&w, w.now + 0.05);
    for (int i = at; i < w.n; i++) CHECK(!(w.fr[i].d[0] == 0xF5 && w.fr[i].id == w.f.addr[1]));
}

static void commands_out_of_turn_are_refused_with_the_reason(void) {
    uw_init(&w);
    uw_identity_cal(&w);
    CHECK(!fw_power(&w.f, 0.0, FW_POWER_ENABLE) && strcmp(w.f.err, "enable: not while booting") == 0);
    CHECK(!fw_power(&w.f, 0.0, FW_POWER_CLEAR) && strcmp(w.f.err, "clear: not while booting") == 0);
    CHECK(!fw_power(&w.f, 0.0, FW_POWER_RELEASE) && strcmp(w.f.err, "release: not while booting") == 0);
    CHECK(!fw_power(&w.f, 0.0, FW_POWER_STOP) && strcmp(w.f.err, "stop: not while booting") == 0);
}

void ut_core(void) {
    silent_until_wired();
    boot_asks_every_address();
    a_silent_bus_faults_the_machine_in_the_words_the_python_uses();
    commands_out_of_turn_are_refused_with_the_reason();
    a_queued_f5_dies_with_the_count_it_was_made_in(false);
    a_queued_f5_dies_with_the_count_it_was_made_in(true);
}
