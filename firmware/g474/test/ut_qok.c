/* B3, a leg whose crank angle is unknown (qok bit 0: its drive was found enabled at power-up, its q is relative to that pose):
 * STATUS reports no pose for it, Enable is refused from off and from stopped without a frame leaving, and a TARGET is not a
 * crank angle for it (a fault, the targets held). */
#include "fw_cfg.h"
#include "ut.h"
#if FW_N == 6
#include <string.h>

#include "ut.h"
#include "ut_drive.h"

static uw w;
static ubus b;

static void booted(unsigned enabled_mask) { /* the boot against drives some of which are enabled at power-up */
    memset(&b, 0, sizeof b);
    for (int i = 0; i < FW_N; i++) b.d[i].enabled = enabled_mask >> i & 1;
    uw_init(&w);
    uw_identity_cal(&w);
    b.done = 0;
    ud_run(&w, &b, 1.0);
}

static void status_has_no_pose_for_a_leg_without_a_crank_angle(void) {
    booted(1u << 4 | 1u << 1);
    fw_status_t st;
    fw_status(&w.f, w.now, &st);
    CHECK(w.f.state == FW_FAULT && st.qok == (0x3Fu & ~(1u << 4 | 1u << 1)));
    for (int i = 0; i < FW_N; i++) {
        bool known = st.qok >> i & 1;
        CHECK(known == (isfinite(st.q[i]) && isfinite(st.t[i])));
        CHECK(known || (isnan(st.q[i]) && isnan(st.t[i])));
    }
}

static int frames_since(int n0, int *ctl) { /* frames since n0 that are not reads: the ones that would move or enable a drive */
    int n = 0;
    *ctl = 0;
    for (int k = n0; k < w.n; k++) {
        uint8_t c = w.fr[k].d[0];
        if (c == 0xF3 || c == 0x92 || c == 0xF5 || c == 0xF7) (*ctl)++;
        n++;
    }
    return n;
}

static void enable_is_refused_while_a_leg_has_no_crank_angle(void) {
    booted(0);
    CHECK(w.f.state == FW_OFF && w.f.qok_mask == 63);
    w.f.qok_mask &= ~(1u << 3); /* leg 3 lost its angle (white box: what a reboot or an adoption leaves) */
    int n0 = w.n, ctl;
    CHECK(!fw_power(&w.f, w.now, FW_POWER_ENABLE));
    CHECK(strstr(w.f.err, "enable: legs [3] have no crank angle") != NULL);
    ud_run(&w, &b, w.now + 0.05);
    frames_since(n0, &ctl);
    CHECK(ctl == 0 && w.f.state == FW_OFF); /* no 0x92, no F3 1, no F5: nothing left */
    w.f.state = FW_STOPPED; /* and from stopped (resuming a stopped machine is an Enable too) */
    CHECK(!fw_power(&w.f, w.now, FW_POWER_ENABLE) && strstr(w.f.err, "enable: legs [3]") != NULL);
    w.f.state = FW_OFF;
    w.f.qok_mask = 63;
    CHECK(fw_power(&w.f, w.now, FW_POWER_ENABLE)); /* with every angle known it goes */
}

static void a_target_is_a_fault_when_a_leg_has_no_angle(void) {
    double q[FW_N] = {0};
    booted(0);
    CHECK(fw_power(&w.f, w.now, FW_POWER_ENABLE));
    ud_run(&w, &b, w.now + 0.3);
    CHECK(w.f.state == FW_ON);
    fw_usb(&w.f, w.now, q, 10.0, true);
    CHECK(w.f.state == FW_ON);
    w.f.qok_mask &= ~(1u << 1 | 1u << 5); /* (cannot happen through Enable) */
    fw_usb(&w.f, w.now + 1.25e-3, q, 10.00125, true);
    CHECK(w.f.state == FW_FAULT && strstr(w.f.fault, "TARGET: legs [1, 5] have no crank angle (qok)") != NULL);
}

void ut_qok(void) {
    status_has_no_pose_for_a_leg_without_a_crank_angle();
    enable_is_refused_while_a_leg_has_no_crank_angle();
    a_target_is_a_fault_when_a_leg_has_no_angle();
}
#else
UT_NOT_RUN(ut_qok, "six legs (the Stewart's numbers)")
#endif
