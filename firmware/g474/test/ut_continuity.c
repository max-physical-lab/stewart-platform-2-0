/* A drive that went silent may have restarted: its 0x31 begins again at 0 at wherever its shaft is, while the core's c (the q at the last 0x92)
 * is the old one, so every leg's q silently became its pose at that 0x92 (bench 2026-11-28: after a supply cut legs 3 and 5, 4.4 deg above their
 * landing, read their landing). So silence takes the angles away (qok 0) and keeps the last q as the reference; the POWER reboot that finds them
 * again takes the 0x35 residue and picks its whole turn by continuity with that reference, not from the CONFIG window (right only near the pose
 * it was made at: leg 3 at q = +1.4 deg reads a whole turn low in the window [-22.5, 0)). A boot with no reference is still the window. */
#include "fw_cfg.h"
#include "ut.h"
#if FW_N == 6
#include <math.h>
#include <string.h>

#include "ut.h"
#include "ut_drive.h"
#include "landing_fixture.h"

static uw w;
static ubus b;

static const uint8_t ADDR[] = {1, 2, 3, 4, 5, 6};
static const int8_t SIGN[] = {1, 1, 1, 1, 1, 1};
static const int16_t TURNS[] = {0, -1, -1, -1, 0, -1}; /* the bench's calibration: the window of each leg is [turns, turns + 1) x 22.5 deg */
static const uint16_t CURRENT[] = {1000, 1000, 1000, 1000, 1000, 1000};
static const double TURN_DEG = 22.5;

static int64_t counts_of(double q_deg) { /* the drive's 0x35 for a crank angle: the residue in [0, one turn), times the ratio, 16384 a motor turn */
    double r = fmod(fmod(q_deg, TURN_DEG) + TURN_DEG, TURN_DEG);
    return (int64_t)nearbyint(r * 16.0 / 360.0 * 16384.0);
}

static void boot_at(const double *q_deg) {
    memset(&b, 0, sizeof b);
    for (int i = 0; i < FW_N; i++) b.d[i].abs = counts_of(q_deg[i]);
    uw_init(&w);
    CHECK(fw_config(&w.f, 0.0, ADDR, SIGN, TURNS, CURRENT));
    b.done = 0;
    ud_run(&w, &b, 1.0);
}

static double q_deg(int leg) { return w.f.leg[leg].q * (180.0 / M_PI); }

static void silence_then_restart(double *where) { /* the supply goes away for a while and comes back: the shafts are where they were, the drives' 0x31 is 0 again */
    for (int i = 0; i < FW_N; i++) { b.d[i].mute = true; b.d[i].abs = counts_of(where[i]); }
    for (double t = w.now + 1.0; w.now < t;) ud_run(&w, &b, w.now + 0.05);
    CHECK(w.f.state == FW_FAULT && strstr(w.f.fault, "no reply") != NULL);
    for (int i = 0; i < FW_N; i++) { b.d[i].mute = false; b.d[i].pos = 0; }
    ud_run(&w, &b, w.now + 0.5);
}

static void a_boot_with_no_reference_takes_the_window_of_the_config(void) {
    double where[FW_N] = {LANDING[0], LANDING[1], LANDING[2], 1.4, LANDING[4], -0.84}; /* legs 3 and 5 higher than at the calibration; 3 above its window, 5 inside */
    boot_at(where);
    CHECK(w.f.state == FW_OFF && w.f.qok_mask == 63);
    CHECK(fabs(q_deg(3) - (1.4 - TURN_DEG)) < 0.05); /* a whole turn low: the host's to notice (its last pose), not the window's */
    CHECK(fabs(q_deg(5) - (-0.84)) < 0.05);
}

static void silence_takes_every_angle_and_keeps_the_last_q_as_the_reference(void) {
    boot_at(LANDING);
    CHECK(w.f.state == FW_OFF && w.f.qok_mask == 63 && fabs(q_deg(3) - LANDING[3]) < 0.05);
    w.f.leg[3].q = 1.4 * (M_PI / 180.0); /* the plate has been lifted since: its q as the reads followed it */
    w.f.leg[5].q = -0.84 * (M_PI / 180.0);
    double where[FW_N] = {LANDING[0], LANDING[1], LANDING[2], 1.4, LANDING[4], -0.84};
    silence_then_restart(where);
    CHECK(w.f.qok_mask == 0); /* a drive that answers again reads 0 + the old c: not an angle */
    fw_status_t st;
    fw_status(&w.f, w.now, &st);
    CHECK(st.qok == 0 && isnan(st.q[3]));
    CHECK(fabs(w.f.leg[3].q_ref * (180.0 / M_PI) - 1.4) < 0.05 && fabs(w.f.leg[5].q_ref * (180.0 / M_PI) + 0.84) < 0.05);
}

static void the_reboot_that_takes_the_angles_again_picks_the_turn_by_continuity(void) {
    boot_at(LANDING);
    w.f.leg[3].q = 1.4 * (M_PI / 180.0);
    w.f.leg[5].q = -0.84 * (M_PI / 180.0);
    double where[FW_N] = {LANDING[0], LANDING[1], LANDING[2], 1.4, LANDING[4], -0.84};
    silence_then_restart(where);
    for (int leg = 0; leg < FW_N; leg++) {
        CHECK(fw_reboot(&w.f, w.now, leg));
        ud_run(&w, &b, w.now + 0.2);
    }
    CHECK(w.f.qok_mask == 63);
    for (int i = 0; i < FW_N; i++) CHECK(fabs(q_deg(i) - where[i]) < 0.05); /* where they are: leg 3 +1.4, not -21.1 (the window), not -3.34 (the old zero) */
    for (int i = 0; i < FW_N; i++) CHECK(isnan(w.f.leg[i].q_ref)); /* used once */
}

static void a_leg_that_never_had_an_angle_has_no_reference(void) {
    boot_at(LANDING);
    w.f.qok_mask &= ~(1u << 2); /* white box: leg 2 was adopted, its q is relative to a pose nobody knows */
    double where[FW_N];
    memcpy(where, LANDING, sizeof where);
    silence_then_restart(where);
    CHECK(isnan(w.f.leg[2].q_ref) && !isnan(w.f.leg[1].q_ref));
}

static float rad(double deg) { return (float)(deg * (M_PI / 180.0)); }

static void boot_with_ref(const double *q_deg_at, unsigned mask, const float *ref) { /* a G474 that just reset, and a CONFIG that carries the host's last poses */
    memset(&b, 0, sizeof b);
    for (int i = 0; i < FW_N; i++) b.d[i].abs = counts_of(q_deg_at[i]);
    uw_init(&w);
    CHECK(fw_config_ref(&w.f, 0.0, ADDR, SIGN, TURNS, CURRENT, mask, ref));
    b.done = 0;
    ud_run(&w, &b, 1.0);
}

static void a_config_that_carries_the_last_poses_boots_at_them_not_in_the_window(void) {
    double where[FW_N] = {LANDING[0], LANDING[1], LANDING[2], 1.4, LANDING[4], -0.84}; /* the reset found leg 3 above its window: the window alone reads it -21.1 */
    const float ref[FW_N] = {rad(LANDING[0]), rad(LANDING[1]), rad(LANDING[2]), rad(1.4), rad(LANDING[4]), rad(-0.84)};
    boot_with_ref(where, 0x3F, ref);
    CHECK(w.f.state == FW_OFF && w.f.qok_mask == 63);
    for (int i = 0; i < FW_N; i++) CHECK(fabs(q_deg(i) - where[i]) < 0.05);
    for (int i = 0; i < FW_N; i++) CHECK(isnan(w.f.leg[i].q_ref)); /* used once */
    const float some[FW_N] = {0, 0, 0, rad(1.4), 0, 0}; /* only the legs the mask names: the others take the window as before */
    boot_with_ref(where, 1u << 3, some);
    CHECK(fabs(q_deg(3) - 1.4) < 0.05 && fabs(q_deg(5) - (-0.84)) < 0.05);
}

static void a_reference_is_a_hint_the_leg_may_already_have_a_better_one(void) {
    double where[FW_N] = {LANDING[0], LANDING[1], LANDING[2], 1.4, LANDING[4], -0.84};
    boot_at(where);
    for (int i = 0; i < FW_N; i++) w.f.leg[i].q_ref = NAN;
    w.f.leg[0].q_ref = 0.3; /* what fw_q_forget kept: the memory of the machine itself */
    w.f.qok_mask = 1u << 1; /* white box: leg 1 has its angle, the rest are to be read */
    const float ref[FW_N] = {1.0f, 1.0f, 1.0f, 1.0f, 1.0f, 1.0f};
    CHECK(fw_config_ref(&w.f, w.now, ADDR, SIGN, TURNS, CURRENT, 0x3F, ref)); /* the same wiring again: accepted, idempotent */
    CHECK(w.f.leg[0].q_ref == 0.3 && isnan(w.f.leg[1].q_ref) && w.f.leg[2].q_ref == 1.0 && w.f.leg[5].q_ref == 1.0);
}

static void a_bad_reference_refuses_the_whole_config(void) {
    uw_init(&w);
    float ref[FW_N] = {0, 0, 0, 0, 0, 0};
    ref[2] = NAN;
    CHECK(!fw_config_ref(&w.f, 0.0, ADDR, SIGN, TURNS, CURRENT, 1u << 2, ref) && !w.f.cal_valid);
    ref[2] = 17.0f; /* beyond 41 turns of 22.5 deg (16.1 rad) */
    CHECK(!fw_config_ref(&w.f, 0.0, ADDR, SIGN, TURNS, CURRENT, 1u << 2, ref) && !w.f.cal_valid && strstr(w.f.err, "q_ref") != NULL);
    CHECK(fw_config_ref(&w.f, 0.0, ADDR, SIGN, TURNS, CURRENT, 1u << 3, ref) && w.f.cal_valid); /* a bad entry the mask does not name is not looked at */
}

void ut_continuity(void) {
    a_config_that_carries_the_last_poses_boots_at_them_not_in_the_window();
    a_reference_is_a_hint_the_leg_may_already_have_a_better_one();
    a_bad_reference_refuses_the_whole_config();
    a_boot_with_no_reference_takes_the_window_of_the_config();
    silence_takes_every_angle_and_keeps_the_last_q_as_the_reference();
    the_reboot_that_takes_the_angles_again_picks_the_turn_by_continuity();
    a_leg_that_never_had_an_angle_has_no_reference();
}
#else
UT_NOT_RUN(ut_continuity, "six legs (the Stewart's numbers)")
#endif
