/* The leg lifecycle under random events (the port's side at the CAN exit: power commands, a drive that goes mute, frozen, tripped or
 * disabled, bus-off, a stuck frame, a USB silence). Every tick the invariants below are checked; a violation fails the unit test with
 * its seed and tick. Pure C, no bench: the drives are the scripted ones of ut_drive.h. */
#include "fw_cfg.h"
#include "ut.h"
#if FW_N == 6
#include <stdio.h>

#include "ut.h"
#include "ut_drive.h"

static uint64_t rng;
static uint32_t rnd(uint32_t n) {
    rng = rng * 6364136223846793005ULL + 1442695040888963407ULL;
    return (uint32_t)((rng >> 33) % n);
}

static int bad, capped;
static void violated(int seed, long tick, const char *what) {
    if (bad++ < 8) fprintf(stderr, "fuzz seed %d tick %ld: %s\n", seed, tick, what);
}

static void one_run(int seed, int *states_seen) {
    static uw w;
    static ubus b;
    rng = (uint64_t)seed * 2654435761ULL + 1;
    memset(&b, 0, sizeof b);
    for (int i = 0; i < FW_N; i++) b.d[i].pos = 12345 + 100 * i;
    uw_init(&w);
    uw_identity_cal(&w);
    ud_run(&w, &b, 0.6);
    double q[FW_N], tag = 10.0;
    long tick = 0;
    int f5_mark = 0;
    while (w.now < 4.0) {
        uint32_t op = rnd(100);
        if (op < 2) fw_power(&w.f, w.now, FW_POWER_ENABLE);
        else if (op < 3) fw_power(&w.f, w.now, FW_POWER_RELEASE);
        else if (op < 4) fw_power(&w.f, w.now, FW_POWER_STOP);
        else if (op < 5) fw_power(&w.f, w.now, FW_POWER_CLEAR);
        else if (op < 6) b.d[rnd(FW_N)].mute ^= 1;
        else if (op < 7) b.d[rnd(FW_N)].frozen ^= 1;
        else if (op < 8) b.d[rnd(FW_N)].tripped ^= 1;
        else if (op < 9) b.d[rnd(FW_N)].enabled ^= 1;
        else if (op < 9 + 1) fw_bus_off(&w.f, w.now, (int)rnd(2));
        for (int i = 0; i < FW_N; i++) q[i] = 0.05 * (double)((int)rnd(7) - 3);
        if (rnd(3)) { fw_usb(&w.f, w.now, q, tag, true); tag += 1.25e-3; }
        ud_run(&w, &b, w.now + 2e-3);
        tick++;
        states_seen[w.f.state]++;
        for (int k = f5_mark; k < w.n; k++)
            if (w.fr[k].d[0] == 0xF5 && (w.f.state == FW_OFF || w.f.state == FW_STOPPED || w.f.state == FW_BOOTING) && w.f.braked)
                violated(seed, tick, "an F5 left a braked machine that is off/stopped/booting");
        f5_mark = w.n;
        if (w.f.state == FW_ON)
            for (int i = 0; i < FW_N; i++)
                if (w.f.leg[i].drive == DV_ON && !isfinite(w.f.leg[i].target)) violated(seed, tick, "ON with a leg of no finite target");
        for (int i = 0; i < FW_N; i++)
            if (!isfinite(w.f.leg[i].q)) violated(seed, tick, "a leg's position is not finite");
        if (w.n == UW_MAX) {
            capped++; /* (the frame log is full: the rest of the run is not looked at, said below) */
            break;
        }
    }
}

void ut_fuzz(void) {
    int states[8] = {0};
    for (int seed = 1; seed <= 150; seed++) one_run(seed, states);
    int visited = 0;
    for (int s = 0; s < 7; s++) visited += states[s] > 0;
    CHECK(visited >= 5); /* the fuzz reaches the states it is meant to */
    CHECK(bad == 0);
    CHECK(capped == 0); /* no run ended at the frame log's cap: every seed was looked at to its end */
}
#else
UT_NOT_RUN(ut_fuzz, "six legs (the Stewart's numbers)")
#endif
