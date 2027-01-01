/* #939: the HAL_PROF build of the core (`make probe`): the same stalled scenario as firmware/g474/test/ut_probe.c with the hooks in, implemented here as hal_prof.c does (the arithmetic is firmware/g474/include/hal_skip.h's),
 * so the probe is shown to fill the two timing fields and to leave what the core sends as it was. */
#include <stdio.h>
#include "fw_cfg.h"
#if FW_N == 6
#include <stdio.h>

#include "hal_skip.h"

#include "fw_core.h"

int ut_failures, ut_checks;
static double armed_s, arm_at_s;
#define PROBE_ARMED(t) (armed_s = (t), arm_at_s = pw.now) /* (the machine's time at that call: when the wake was armed, by the compare path, in a tick event) */
#include "probe_scn.h"

static skip_send snd[FW_N];
static struct { int leg, f5; double send_at, slot_t, t; skip_why why; } rec[16];
static int nrec, nfree, nsend;

void prof_free(int bus, unsigned cause) { (void)bus, (void)cause, nfree++; }
void prof_send(int leg, double now, unsigned site) {
    snd[leg].at = now;
    snd[leg].site = (uint8_t)site;
    nsend++;
}
void prof_skip(int bus, int leg, bool f5, double t, double go, double wire, double dead, double send_at, double slot_t) {
    (void)bus, (void)go, (void)wire, (void)dead;
    if (nrec < 16) {
        rec[nrec].leg = leg, rec[nrec].f5 = f5, rec[nrec].send_at = send_at, rec[nrec].slot_t = slot_t, rec[nrec].t = t;
        skip_arm a = {arm_at_s, arm_at_s, 0, SKIP_CTX_TICK};
        rec[nrec].why = skip_explain(&snd[leg], armed_s, send_at, slot_t, &a);
    }
    nrec++;
}

int main(void) {
    probe_run r = probe_scenario();
    printf("probe scenario: digest %u skips %d frames %d (hooks: %d skips, %d sends, %d frees)\n", (unsigned)r.digest, r.skips, r.frames, nrec, nsend, nfree);
    CHECK(r.skips >= 2 && r.skips == PROBE_SKIPS);
    CHECK(r.frames == PROBE_FRAMES && r.digest == PROBE_DIGEST_EXPECTED); /* the same as ut_probe.c: the hooks changed nothing the core sent */
    CHECK(nrec == r.skips && nsend > 1000 && nfree > 1000);              /* every skip seen, the sends and the bus frees of a second of F5s */
    /* the stall's first skip: leg 0 (the earliest tick), an F5, 1.1 ms past its tick. Its send_at was set in time, a slot before, by slot(): the compare was armed for it or earlier */
    CHECK(rec[0].leg == 0 && rec[0].f5 && rec[0].why.site == SKIP_SITE_SLOT);
    CHECK(rec[0].why.asg_late < 0 && rec[0].why.asg_lead > 1500 && rec[0].why.arm_gap <= 0);
    CHECK(rec[0].why.arm_late < 0 && rec[0].why.arm_late > -400 && rec[0].why.prev_end < 0 && !rec[0].why.arm_due && rec[0].why.arm_ctx == SKIP_CTX_TICK); /* armed 0.3 ms before send_at */
    CHECK(rec[0].t - rec[0].slot_t > 1.0e-3 && rec[0].t - rec[0].slot_t < 1.2e-3);
    /* the skips behind it: the slot a skip moves a leg to was due before the stalled event began, so its send_at is set after it was due (asg_late > 0, the tick sometimes already past: asg_lead < 0) */
    int after_due = 0;
    for (int j = 0; j < nrec && j < 16; j++) after_due += rec[j].why.asg_late > 500 && rec[j].why.site == SKIP_SITE_SLOT;
    CHECK(after_due >= 3);
    printf("%d checks, %d failed\n", ut_checks, ut_failures);
    return ut_failures ? 1 : 0;
}
#else
int main(void) {
    puts("probe: not run on this machine: needs six legs");
    return 0;
}
#endif
