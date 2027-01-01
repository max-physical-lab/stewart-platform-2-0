/* #939: the skip probe only measures. Without HAL_PROF the hooks are empty; this runs the stalled scenario (firmware/g474/test/probe_scn.h) and checks the digest of every frame sent and
 * the skips against the values the HAL_PROF build must give as well (firmware/g474/test/probe_prof.c, `make probe`), and the arithmetic of the two timing fields (firmware/g474/include/hal_skip.h). */
#include "fw_cfg.h"
#include "ut.h"
#if FW_N == 6
#include <math.h>
#include <stdint.h>
#include <stdlib.h>

#include "hal_skip.h"
#include "probe_scn.h"

#define NEAR(a, b) (abs((int)(a) - (int)(b)) <= 1) /* (a double's microseconds truncate: one off is the same) */

static void the_stalled_machine_is_what_the_probe_build_gives_too(void) {
    probe_run r = probe_scenario();
    printf("probe scenario: digest %u skips %d frames %d\n", (unsigned)r.digest, r.skips, r.frames);
    CHECK(r.skips >= 2 && r.skips == PROBE_SKIPS);
    CHECK(r.frames == PROBE_FRAMES && r.digest == PROBE_DIGEST_EXPECTED);
}

static void the_two_timings_are_plain_differences(void) {
    skip_send s = {10.0, SKIP_SITE_PUSH};
    skip_arm a = {10.0003, 9.9995, 1, SKIP_CTX_OTHER};
    skip_why y = skip_explain(&s, 10.0002, 9.9990, 10.0008, &a); /* armed 1.2 ms after send_at, send_at set 1.0 ms after it was due, the tick 0.8 ms after it was set */
    CHECK(NEAR(y.arm_gap, 1200) && NEAR(y.asg_late, 1000) && NEAR(y.asg_lead, 800) && y.site == SKIP_SITE_PUSH);
    CHECK(NEAR(y.arm_late, 1300) && NEAR(y.prev_end, 500) && y.arm_due == 1 && y.arm_ctx == SKIP_CTX_OTHER); /* the wake armed 1.3 ms after send_at, the previous tick event ended 0.5 ms after it */
    skip_arm b = {9.9900, 9.9899, 0, SKIP_CTX_THREAD};
    skip_why z = skip_explain(&s, 9.99, 10.0010, 10.0025, &b); /* armed before send_at, set 1.0 ms before it, the tick 2.5 ms after the setting */
    CHECK(NEAR(z.arm_gap, -11000) && NEAR(z.asg_late, -1000) && NEAR(z.asg_lead, 2500));
    CHECK(NEAR(z.arm_late, -11000) && NEAR(z.prev_end, -11100) && z.arm_due == 0 && z.arm_ctx == SKIP_CTX_THREAD);
    CHECK(skip_ctx(0, 44) == SKIP_CTX_THREAD && skip_ctx(44, 44) == SKIP_CTX_TICK && skip_ctx(35, 44) == SKIP_CTX_OTHER);
    /* the compare's target from the TIM2 count it was armed for (read before the receives re-arm it): 25 us before the event's time, across the 32-bit wrap */
    double now = 100.0;
    uint32_t cnt = (uint32_t)(uint64_t)(now * 1e7);
    double armed = skip_armed(now, cnt, cnt - 250U, 1e7);
    CHECK(fabs((now - armed) - 25e-6) < 1e-9);
    uint32_t wrapped = 0xFFFFFF00u;
    armed = skip_armed(now, wrapped + 300U, wrapped, 1e7);
    CHECK(fabs((now - armed) - 30e-6) < 1e-9);
}

void ut_probe(void) {
    the_stalled_machine_is_what_the_probe_build_gives_too();
    the_two_timings_are_plain_differences();
}
#else
UT_NOT_RUN(ut_probe, "six legs (the Stewart's numbers)")
#endif
