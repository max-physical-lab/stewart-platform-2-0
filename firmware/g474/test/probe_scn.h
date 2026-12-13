/* #939: one scenario for two builds. The measurement hooks of the HAL_PROF image (firmware/g474/core/fw_core.h FW_PROBE_*) are empty in every other build; this runs the same
 * locked, streaming machine with a stall in the middle (the tick event arriving 1.1 ms after the slot it should have served) in both, so that the digest of
 * every frame it sent and the skips it counted are the same with the hooks and without (firmware/g474/test/ut_probe.c, firmware/g474/test/probe_prof.c): a probe that only measures.
 * PROBE_ARMED(t): the compare's target at that moment, said to the hooks (nothing in the plain build). */
#ifndef PROBE_SCN_H
#define PROBE_SCN_H
#include <math.h>
#include <string.h>

#include "ut.h"
#include "ut_drive.h"

#ifndef PROBE_ARMED
#define PROBE_ARMED(t) ((void)0)
#endif

/* what the stalled machine does, measured: the same with the hooks and without (a change of the core's sending moves these: re-measure with `make -C firmware/g474 probe`, which prints them) */
#define PROBE_SKIPS 11
#define PROBE_FRAMES 2050
#define PROBE_DIGEST_EXPECTED 3922077276u

typedef struct {
    uint32_t digest;
    int skips, frames;
    double slot_t; /* the stalled leg's tick */
} probe_run;

static uw pw;
static ubus pb;

static double probe_tick[FW_N]; /* each drive's next command tick (the drive model of ut_drive.h has none: the tick fit is fed here, as the replies of a real drive feed it) */

static void probe_stream(double seconds, int *k) { /* the host's TARGETs every 1.25 ms */
    double end = pw.now + seconds, qq[FW_N] = {0};
    while (pw.now < end) {
        for (int i = 0; i < FW_N; i++)
            for (; probe_tick[i] <= pw.now; probe_tick[i] += FW_DRIVE_TICK) fw_tick_sample(&pw.f.leg[i].tick, probe_tick[i]);
        fw_usb(&pw.f, pw.now, qq, 10.0 + (*k)++ * 1.25e-3, true);
        ud_run(&pw, &pb, pw.now + 1.25e-3);
    }
}

static probe_run probe_scenario(void) {
    probe_run r = {0};
    int k = 0;
    memset(&pb, 0, sizeof pb);
    for (int i = 0; i < FW_N; i++) probe_tick[i] = 0.7e-3 + 0.13e-3 * i;
    for (int i = 0; i < FW_N; i++) pb.d[i].pos = 12345 + 100 * i, pb.d[i].frozen = true;
    uw_init_cfg(&pw, true);
    uw_identity_cal(&pw);
    ud_run(&pw, &pb, 0.6);
    CHECK(fw_power(&pw.f, pw.now, FW_POWER_ENABLE));
    ud_run(&pw, &pb, pw.now + 0.08);
    CHECK(pw.f.state == FW_ON);
    probe_stream(0.3, &k);
    /* the stall: the core is not run from just before leg 0's send_at until 1.1 ms past its tick */
    CHECK(isfinite(pw.f.leg[0].slot_t));
    ud_run(&pw, &pb, pw.f.leg[0].send_at - 0.3e-3);
    r.slot_t = pw.f.leg[0].slot_t;
    PROBE_ARMED(fw_next_wake(&pw.f));
    pw.now = r.slot_t + 1.1e-3;
    fw_run(&pw.f, pw.now);
    while (pb.done < pw.n) ud_serve(&pw, &pb, &pw.fr[pb.done++]);
    pw.now += 1e-4;
    probe_stream(0.3, &k);
    uint32_t h = 2166136261u;
    for (int n = 0; n < pw.n; n++) {
        uint32_t v[3] = {pw.fr[n].id, pw.fr[n].dlc, (uint32_t)(pw.t[n] * 1e6)};
        for (int j = 0; j < 3; j++) h = (h ^ v[j]) * 16777619u;
        for (int j = 0; j < 8; j++) h = (h ^ pw.fr[n].d[j]) * 16777619u;
    }
    r.digest = h;
    r.frames = pw.n;
    for (int i = 0; i < FW_N; i++) r.skips += (int)pw.f.leg[i].skips;
    return r;
}
#endif
