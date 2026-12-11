/* Whole-turn continuity against drives that behave like the bench's (2026-11-28): each shaft stands somewhere; 0x35 is its single-turn angle
 * (never reset); 0x31 counts from the shaft at the drive's last 0x92, and from where the shaft stood when the drive restarted (its supply
 * cut: 0x31 at 0 again while the core's c is the old one). Signs -1 and +1, a q_ref below the window, the quarter-turn ambiguity band, a
 * reply between give-ups that is already the restarted 0x31, two no-reply faults in a row, and what a leg with no angle may not do. */
#include <math.h>
#include <string.h>

#include "ut.h"
#include "ut_drive.h"

static uw w;
static ubus b;
static double shaft[FW_N], zero92[FW_N]; /* motor counts (the drive's own direction): where each shaft is; where its 0x31 counts from */

static const uint8_t ADDR[] = {1, 2, 3, 4, 5, 6};
static const int8_t SIGN[] = {1, -1, 1, -1, 1, -1};
static const int16_t TURNS[] = {0, -1, -1, -1, 0, -1}; /* the bench's calibration: leg i's window is [turns, turns + 1) x 22.5 deg */
static const uint16_t CURRENT[] = {1000, 1000, 1000, 1000, 1000, 1000};
static const double LANDING[FW_N] = {9.13, -5.11, -0.98, -3.34, 1.57, -5.12}; /* crank deg */
#define TURN 22.5
#define CPD (16.0 * 16384.0 / 360.0) /* motor counts per crank degree (ratio 16, 16384 a motor turn) */

static void place(int i, double q_deg) { shaft[i] = SIGN[i] * q_deg * CPD; }
static void restart(int i) { zero92[i] = shaft[i]; } /* the drive came back: its 0x31 is 0 where its shaft is */
static double q_deg(int i) { return w.f.leg[i].q * (180.0 / M_PI); }

static void sync(int i) {
    int64_t s = (int64_t)llround(shaft[i]);
    b.d[i].abs = ((s % 16384) + 16384) % 16384;
    b.d[i].pos = (int64_t)llround(shaft[i] - zero92[i]);
    b.d[i].frozen = true; /* (this model's 0x31 is the shaft's own; the F5 target does not move it) */
}

static void run_to(double until) { /* the core at 0.1 ms steps; each frame answered by its drive as the shafts are now */
    for (; w.now < until; w.now += 1e-4) {
        fw_run(&w.f, w.now);
        while (b.done < w.n) {
            const fw_frame *fr = &w.fr[b.done++];
            int i = fr->id - 1;
            if (i < 0 || i >= FW_N) continue;
            if (fr->d[0] == 0x92 && !b.d[i].mute) zero92[i] = shaft[i];
            sync(i);
            ud_serve(&w, &b, fr);
        }
    }
}

static bool run_until(int leg, int misses, double limit) { /* until leg's misses reach `misses` */
    for (double end = w.now + limit; w.now < end; run_to(w.now + 1e-3))
        if (w.f.leg[leg].misses >= misses) return true;
    return false;
}

static void boot_win(const int16_t *win, const double *q, unsigned ref_mask, const float *ref) { /* a G474 that just reset, the drives powered at q (0x31 0 there) */
    memset(&b, 0, sizeof b);
    for (int i = 0; i < FW_N; i++) { place(i, q[i]); restart(i); }
    uw_init_cfg(&w, true);
    CHECK(fw_config_ref(&w.f, 0.0, ADDR, SIGN, win, CURRENT, ref_mask, ref));
    run_to(1.0);
}
static void boot(const double *q, unsigned ref_mask, const float *ref) { boot_win(TURNS, q, ref_mask, ref); }

static void mute(unsigned mask, bool on) {
    for (int i = 0; i < FW_N; i++)
        if (mask >> i & 1) b.d[i].mute = on;
}

static void release_twice(void) { /* a leg has no angle: the first is refused (it says so), the second confirms */
    CHECK(!fw_power(&w.f, w.now, FW_POWER_RELEASE) && strstr(w.f.err, "unknown height") != NULL);
    run_to(w.now + 0.05);
    CHECK(fw_power(&w.f, w.now, FW_POWER_RELEASE));
    run_to(w.now + 0.5);
    CHECK(w.f.state == FW_OFF);
}

static void reboot(int leg) {
    CHECK(fw_reboot(&w.f, w.now, leg));
    run_to(w.now + 0.3);
}

/* legs 1 (sign -1) and 3 were lifted; then 1 and 3 went silent, their drives restarted. The others keep their angles; the reboot puts each
 * where it is, leg 3 a whole turn off its window, and says so */
static void only_the_silent_legs_lose_their_angle_and_the_reboot_keeps_the_turn(void) {
    boot(LANDING, 0, NULL);
    CHECK(w.f.state == FW_OFF && w.f.qok_mask == 63 && fabs(q_deg(1) - LANDING[1]) < 0.01);
    place(1, -2.0);
    place(3, 1.4);
    run_to(w.now + 0.3);
    CHECK(fabs(q_deg(1) + 2.0) < 0.01 && fabs(q_deg(3) - 1.4) < 0.01); /* the reads follow the shafts */
    mute(1u << 1 | 1u << 3, true);
    run_to(w.now + 1.0);
    CHECK(w.f.state == FW_FAULT && strstr(w.f.fault, "no reply") != NULL);
    CHECK(w.f.qok_mask == (63u & ~(1u << 1 | 1u << 3))); /* F2: the healthy legs keep theirs */
    CHECK(fabs(w.f.leg[3].q_ref * (180.0 / M_PI) - 1.4) < 0.01 && fabs(w.f.leg[1].q_ref * (180.0 / M_PI) + 2.0) < 0.01);
    restart(1);
    restart(3);
    mute(1u << 1 | 1u << 3, false);
    run_to(w.now + 0.3);
    CHECK(fabs(q_deg(3) - LANDING[3]) < 0.01); /* the hazard itself: c + the restarted 0x31 reads the pose of the last 0x92 */
    fw_status_t st;
    fw_status(&w.f, w.now, &st);
    CHECK(isnan(st.q[3]) && isnan(st.q[1]) && isfinite(st.q[0]));
    w.f.state = FW_ON; /* white box: a TARGET while a leg has no angle (Enable never gets here) */
    double q[FW_N] = {0};
    CHECK(!fw_usb(&w.f, w.now, q, 1.0, true) && w.f.state == FW_FAULT);
    release_twice();
    CHECK(!fw_power(&w.f, w.now, FW_POWER_ENABLE) && strstr(w.f.err, "have no crank angle (qok 0): Release (twice), do not move the platform") != NULL);
    reboot(1);
    reboot(3);
    CHECK(w.f.qok_mask == 63 && fabs(q_deg(1) + 2.0) < 0.01 && fabs(q_deg(3) - 1.4) < 0.01); /* not -21.1 (the window), not -3.34 (the old 0x92) */
    CHECK(strstr(w.log, "T 3 0 -1\n") != NULL && strstr(w.log, "T 1 ") == NULL && strstr(w.f.fault, "by continuity") == NULL); /* the note is on the console, not in the fault (#517) */
    CHECK(w.f.picked[3] == 0 && w.f.turns[3] == -1 && w.f.picked[1] == -1 && fw_picked_crc(&w.f) != w.f.cfg_crc); /* HEALTH reports it; CONFIG's CRC stands */
    place(3, 2.4);
    run_to(w.now + 0.3);
    CHECK(fabs(q_deg(3) - 2.4) < 0.01); /* the new 0x92 is where the shaft is */
    w.f.leg[3].diag = 1; /* the follow fault's 0x35 diagnosis, in q's whole turn (F4), not the window's */
    fw_reply r = {.code = 0x35, .dlc = 8, .crc_ok = true, .val = b.d[3].abs};
    fw_boot_done(&w.f, 3, RQ_ORIGIN, &r, w.now);
    CHECK(w.f.leg[3].diag == 2 && fabs(w.f.leg[3].dg_q - 2.4) < 0.01);
}

/* F3 + the restart check (OFF): the drive restarts during a short blip. Its 0x31 starts at 0 where the shaft stands (8 deg above the landing,
 * read before the blip): the first reply reads the zero pose, 8 deg below q_pre. The angle is forgotten at that reply, q_pre is the reference */
static void a_short_blip_that_restarts_the_drive_loses_the_angle_and_keeps_the_pre_blip_reference(void) {
    boot(LANDING, 0, NULL);
    place(2, LANDING[2] + 8.0);
    run_to(w.now + 0.3);
    mute(1u << 2, true);
    CHECK(run_until(2, 1, 0.5));
    CHECK(fabs(w.f.leg[2].q_pre * (180.0 / M_PI) - (LANDING[2] + 8.0)) < 0.01);
    restart(2);
    mute(1u << 2, false);
    run_to(w.now + 0.05);
    CHECK(!(w.f.qok_mask >> 2 & 1) && w.f.state == FW_FAULT && strstr(w.f.fault, "leg 2: its drive restarted") != NULL);
    CHECK(fabs(w.f.leg[2].q_ref * (180.0 / M_PI) - (LANDING[2] + 8.0)) < 0.01);
    release_twice();
    reboot(2);
    CHECK((w.f.qok_mask >> 2 & 1) && fabs(q_deg(2) - (LANDING[2] + 8.0)) < 0.01); /* back where it was before the blip, not the window's */
}

/* the physical ceiling, with no give-up at all: 20 deg in one 10 ms read is faster than FW_SLEW allows (a restart), 5 deg is motion */
static void a_jump_past_the_ceiling_is_a_restart_and_one_within_it_is_motion(void) {
    boot(LANDING, 0, NULL);
    place(2, LANDING[2] + 5.0);
    run_to(w.now + 0.05);
    CHECK(w.f.state == FW_OFF && w.f.qok_mask == 63 && fabs(q_deg(2) - (LANDING[2] + 5.0)) < 0.01);
    place(4, LANDING[4] + 20.0);
    run_to(w.now + 0.05);
    CHECK(w.f.state == FW_FAULT && !(w.f.qok_mask >> 4 & 1) && strstr(w.f.fault, "leg 4: its drive restarted") != NULL);
}

/* The bounds of fw_restart_seen, exact: a read of leg 2 at `d` rad off its last good q, `el` s after it, on a booted (OFF) machine. Each call
 * restores the leg first (a restart forgets it and faults). The jump bound: FW_SLEW x max(el, FW_TICK) + FW_JUMP_TOL; the drift bound (OFF, after
 * a give-up): FW_REST x el + FW_JUMP_TOL. */
static bool restart_seen_at(double d, double el, bool gave, int state) {
    fw_leg *l = &w.f.leg[2];
    double q0 = LANDING[2] * (M_PI / 180.0);
    w.f.state = state;
    w.f.qok_mask |= 1u << 2;
    w.f.has_fault = false;
    l->q = q0;
    l->q_pre = q0;
    l->t_read = w.now - el;
    l->gave_up = gave;
    return fw_restart_seen(&w.f, 2, q0 + d, w.now);
}

static void the_restart_bounds_are_exact(void) {
    boot(LANDING, 0, NULL);
    const double tol = FW_JUMP_TOL, rest = FW_REST, ceil = FW_SLEW;
    const double m = FW_JUMP_MARGIN * ceil;
    CHECK(!restart_seen_at(rest * 0.5 + tol - 1e-4, 0.5, true, FW_OFF)); /* drift: just under the bound, after a give-up: kept */
    CHECK(restart_seen_at(rest * 0.5 + tol + 1e-4, 0.5, true, FW_OFF));  /* just over: a restart */
    CHECK(!restart_seen_at(rest * 0.5 + tol + 1e-4, 0.5, false, FW_OFF)); /* the same drift with no give-up behind it: motion, not judged here */
    CHECK(!restart_seen_at(rest * 0.5 + tol + 1e-4, 0.5, true, FW_ON));  /* drift is an OFF check only: a driven leg's motion is not judged by it */
    CHECK(!restart_seen_at(m * 0.01 + tol - 1e-4, 0.01, false, FW_ON));  /* jump: just under the margin's ceiling over 10 ms, kept */
    CHECK(restart_seen_at(m * 0.01 + tol + 1e-4, 0.01, false, FW_ON));   /* just over: a restart, while driven too */
    CHECK(!restart_seen_at(m * FW_TICK + tol - 1e-4, 0.0, false, FW_OFF)); /* a read at the same instant: the 800 Hz tick is the least time */
    CHECK(restart_seen_at(m * FW_TICK + tol + 1e-4, 0.0, false, FW_OFF));
    CHECK(restart_seen_at(0.5, 0.01, false, FW_STOPPED));                  /* a jump in STOPPED or FAULT (held drives) too */
    CHECK(restart_seen_at(0.5, 0.01, false, FW_FAULT));
}

/* the snapshot is let go once the leg is well again: a later fault keeps its q of then, not of a past give-up */
static void a_leg_well_again_lets_its_kept_angle_go(void) {
    boot(LANDING, 0, NULL);
    mute(1u << 4, true);
    CHECK(run_until(4, 1, 0.5) && isfinite(w.f.leg[4].q_pre));
    mute(1u << 4, false);
    run_to(w.now + 1.5);
    CHECK(isnan(w.f.leg[4].q_pre) && w.f.qok_mask == 63 && w.f.state == FW_OFF);
}

/* F2: a leg in the middle of a run of misses when another's fault fires went silent too: its angle goes with the fault's */
static void a_leg_missing_when_another_faults_loses_its_angle_too(void) {
    boot(LANDING, 0, NULL);
    mute(1u << 1, true);
    CHECK(run_until(1, 2, 0.5));
    mute(1u << 0, true);
    w.f.leg[0].q_pre = w.f.leg[0].q; /* white box: leg 0 is one give-up into its own run (as its first give-up would leave it) */
    w.f.leg[0].misses = 1;
    run_to(w.now + 0.2);
    CHECK(w.f.state == FW_FAULT && w.f.leg[0].misses > 0 && w.f.leg[0].misses < FW_MISSES); /* leg 1 out, leg 0 not yet */
    CHECK(w.f.qok_mask == (63u & ~(1u << 0 | 1u << 1)) && fabs(w.f.leg[0].q_ref * (180.0 / M_PI) - LANDING[0]) < 0.01);
}

/* two no-reply faults in a row: the second does not take a reference from a leg that has no angle; a leg silent only the second time gets its own */
static void two_no_reply_faults_in_a_row(void) {
    boot(LANDING, 0, NULL);
    place(4, LANDING[4] + 8.0);
    run_to(w.now + 0.3);
    mute(1u << 4, true);
    run_to(w.now + 1.0);
    CHECK(w.f.state == FW_FAULT && w.f.qok_mask == (63u & ~(1u << 4)));
    restart(4);
    mute(1u << 4, false);
    run_to(w.now + 0.3); /* its reads now say LANDING (c + 0) */
    place(0, LANDING[0] - 3.0);
    run_to(w.now + 0.3);
    mute(1u << 4 | 1u << 0, true);
    run_to(w.now + 1.0);
    CHECK(w.f.qok_mask == (63u & ~(1u << 4 | 1u << 0)));
    CHECK(fabs(w.f.leg[4].q_ref * (180.0 / M_PI) - (LANDING[4] + 8.0)) < 0.01 && fabs(w.f.leg[0].q_ref * (180.0 / M_PI) - (LANDING[0] - 3.0)) < 0.01);
    restart(0);
    restart(4);
    mute(1u << 4 | 1u << 0, false);
    release_twice();
    reboot(0);
    reboot(4);
    CHECK(w.f.qok_mask == 63 && fabs(q_deg(4) - (LANDING[4] + 8.0)) < 0.01 && fabs(q_deg(0) - (LANDING[0] - 3.0)) < 0.01);
}

/* a q_ref below the window (sign -1 leg 1 at -30 deg: the window [-22.5, 0) reads -7.5) */
static void a_reference_below_the_window(void) {
    double at[FW_N];
    memcpy(at, LANDING, sizeof at);
    at[1] = -30.0;
    const float ref[FW_N] = {0, (float)(-29.0 * M_PI / 180.0), 0, 0, 0, 0};
    boot(at, 1u << 1, ref);
    CHECK(w.f.state == FW_OFF && w.f.qok_mask == 63 && fabs(q_deg(1) + 30.0) < 0.01 && w.f.picked[1] == -2);
    CHECK(strstr(w.log, "T 1 -2 -1\n") != NULL && strstr(w.f.fault, "by continuity") == NULL);
}

/* leg 3 (sign -1) silent at 1.4 deg, then found `frac` of a turn away: within a quarter turn the nearest whole turn; past it no angle, the
 * reboot refused until a CONFIG gives it a q_ref; that one replaces its own */
static void the_quarter_turn_band(double frac) {
    boot(LANDING, 0, NULL);
    place(3, 1.4);
    run_to(w.now + 0.3);
    mute(1u << 3, true);
    run_to(w.now + 1.0);
    double now_deg = 1.4 + frac * TURN; /* where the crank went while silent */
    place(3, now_deg);
    restart(3);
    mute(1u << 3, false);
    release_twice();
    int n0 = w.n;
    reboot(3);
    if (fabs(frac) <= 0.24) {
        CHECK((w.f.qok_mask >> 3 & 1) && fabs(q_deg(3) - now_deg) < 0.01);
        return;
    }
    int zeros = 0;
    for (int k = n0; k < w.n; k++) zeros += w.fr[k].id == 4 && w.fr[k].d[0] == 0x92;
    CHECK(!(w.f.qok_mask >> 3 & 1) && zeros == 0 && w.f.state == FW_FAULT && strstr(w.f.fault, "leg 3 ambiguous") != NULL);
    CHECK(w.f.leg[3].amb && isfinite(w.f.leg[3].q_ref));
    CHECK(strstr(w.f.fault, "(over 25% of a turn): no crank angle, CONFIG its q_ref, reboot it") != NULL); /* #469: the reason's tail is not cut */
    CHECK(!fw_power(&w.f, w.now, FW_POWER_ENABLE));
    release_twice();
    reboot(3);
    CHECK(!(w.f.qok_mask >> 3 & 1)); /* refused again: its own reference has not changed */
    release_twice();
    const float seen[FW_N] = {0, 0, 0, (float)(now_deg * M_PI / 180.0), 0, 0}; /* the host's (vision) */
    CHECK(fw_config_ref(&w.f, w.now, ADDR, SIGN, TURNS, CURRENT, 1u << 3, seen) && !w.f.leg[3].amb);
    reboot(3);
    CHECK((w.f.qok_mask >> 3 & 1) && fabs(q_deg(3) - now_deg) < 0.01);
}

/* #513: the HEALTH tail names every leg refused as ambiguous (leg.amb, leg.amb_tenths: the text's Δ, in tenths), not only the fault text, which holds
 * 192 bytes and cannot hold three such messages (about 117 bytes each): the host names the legs from the tail. Three refusals at once, with the
 * offsets they were refused at (a reference 0.40, -0.36 and 0.32 of a turn away from the residue: Δ -9.0, +8.1, -7.2 deg). */
static void three_ambiguous_legs_are_all_named_by_the_field_though_the_text_cannot_hold_them(void) {
    boot(LANDING, 0, NULL);
    const double turn = 2.0 * M_PI / 16.0; /* ratio 16: a crank turn is 22.5 deg */
    static const int LEGS[3] = {1, 3, 4};
    static const double FRAC[3] = {0.40, -0.36, 0.32};
    static const int16_t TENTHS[3] = {-90, 81, -72};
    for (int k = 0; k < 3; k++) {
        int i = LEGS[k];
        w.f.leg[i].q_ref = FRAC[k] * turn; /* the residue is 0 (the reference is what it is measured from) */
        double q = 0.0;
        CHECK(!fw_turn_pick(&w.f, i, 0.0, &q));
        CHECK(w.f.leg[i].amb && w.f.leg[i].amb_tenths == TENTHS[k]);
    }
    CHECK(w.f.state == FW_FAULT);
    /* the text cannot name all three: its 192 bytes hold one or two of the messages, not three (what the host had before the tail) */
    CHECK(!(strstr(w.f.fault, "leg 1 ambiguous") && strstr(w.f.fault, "leg 3 ambiguous") && strstr(w.f.fault, "leg 4 ambiguous")));
}

/* #524: a CONFIG while OFF, every leg with its angle, that moves nothing a drive depends on (its address and sign) keeps each angle whatever
 * whole turn the windows name: a current change re-boots every drive (its settings are written again) but the origin is the angle it has. The
 * probe's windows are two turns off each leg's own (TURNS + 2). */
static const int16_t PLUS2[FW_N] = {2, 1, 1, 1, 2, 1};

static void a_config_while_off_keeps_every_angle_it_does_not_rewire(void) {
    boot(LANDING, 0, NULL);
    CHECK(w.f.state == FW_OFF && w.f.qok_mask == 63);
    const uint16_t cur[FW_N] = {1000, 1000, 1500, 1000, 1000, 1000}; /* only leg 2's working current changes */
    CHECK(fw_config_ref(&w.f, w.now, ADDR, SIGN, PLUS2, cur, 0, NULL));
    run_to(w.now + 1.0);
    CHECK(w.f.state == FW_OFF && w.f.qok_mask == 63);
    for (int i = 0; i < FW_N; i++) CHECK(fabs(q_deg(i) - LANDING[i]) < 0.01); /* not +45 deg: the window is not the origin of a leg that has its angle */
    CHECK(w.f.current_ma[2] == 1500 && w.f.picked[0] == 0); /* the new current is the drive's; the whole turn picked is the one it has */
}

/* #524: a drive that moves to another leg (its address and sign go with it) keeps its angle with it: the rewiring is a boot of that drive, its
 * origin the angle it had, and the leg it is now takes it */
static void a_drive_moved_to_another_leg_keeps_its_angle(void) {
    boot(LANDING, 0, NULL);
    const uint8_t addr[FW_N] = {1, 3, 2, 4, 5, 6};
    const int8_t sign[FW_N] = {1, 1, -1, -1, 1, -1}; /* addresses 2 and 3 swap legs, each with its sign */
    const int order[FW_N] = {0, 2, 1, 3, 4, 5};      /* leg i is now the drive that was leg order[i] */
    CHECK(fw_config_ref(&w.f, w.now, addr, sign, PLUS2, CURRENT, 0, NULL));
    run_to(w.now + 1.0);
    CHECK(w.f.state == FW_OFF && w.f.qok_mask == 63);
    for (int i = 0; i < FW_N; i++) CHECK(fabs(q_deg(i) - LANDING[order[i]]) < 0.01);
}

/* #517: a cold boot takes each leg's whole turn from the reference the host sends (its home, or its last pose), not from the calibration's window
 * alone. A window made at another pose is a whole turn off at home, and the window's edge can be next to home. Each boot is checked with the
 * reference and then with the window alone (the reference is what makes the difference). */
static void a_cold_boot_at_home_takes_the_home_turn_from_its_reference(void) {
    const double home[FW_N] = {-2.0, 0.5, -3.0, 4.0, -1.0, 2.0};
    int16_t win[FW_N];
    float ref[FW_N];
    for (int i = 0; i < FW_N; i++) {
        win[i] = (int16_t)(floor(home[i] / TURN) + 1); /* the window one turn above home's own */
        ref[i] = (float)(home[i] * M_PI / 180.0);
    }
    boot_win(win, home, 0x3Fu, ref);
    CHECK(w.f.state == FW_OFF && w.f.qok_mask == FW_ALL_LEGS);
    for (int i = 0; i < FW_N; i++) CHECK(fabs(q_deg(i) - home[i]) < 0.01); /* the home turn */
    boot_win(win, home, 0, NULL);
    for (int i = 0; i < FW_N; i++) CHECK(fabs(q_deg(i) - home[i] - TURN) < 0.01); /* the window alone: a whole turn off */
}

static void a_cold_boot_near_the_window_edge_takes_its_reference(void) {
    const double home[FW_N] = {22.4, 22.4, 22.4, 22.4, 22.4, 22.4}; /* 0.1 deg below the window [1, 2) turns, which starts at 22.5 deg */
    const int16_t win[FW_N] = {1, 1, 1, 1, 1, 1};
    float ref[FW_N];
    for (int i = 0; i < FW_N; i++) ref[i] = (float)(home[i] * M_PI / 180.0);
    boot_win(win, home, 0x3Fu, ref);
    CHECK(w.f.state == FW_OFF && w.f.qok_mask == FW_ALL_LEGS);
    for (int i = 0; i < FW_N; i++) CHECK(fabs(q_deg(i) - 22.4) < 0.01);
    boot_win(win, home, 0, NULL);
    for (int i = 0; i < FW_N; i++) CHECK(fabs(q_deg(i) - 44.9) < 0.01); /* the window's turn: 22.5 deg up */
}

static void a_reset_takes_the_turn_of_the_last_pose(void) {
    const double at[FW_N] = {-5.0, 3.0, 7.0, -12.0, 14.0, -20.0};
    int16_t win[FW_N];
    float last[FW_N];
    for (int i = 0; i < FW_N; i++) {
        win[i] = (int16_t)(floor(at[i] / TURN) + 1);
        last[i] = (float)((at[i] + 0.5) * M_PI / 180.0); /* the keeper's last pose: a little before the reset */
    }
    boot_win(win, at, 0x3Fu, last);
    CHECK(w.f.state == FW_OFF && w.f.qok_mask == FW_ALL_LEGS);
    for (int i = 0; i < FW_N; i++) CHECK(fabs(q_deg(i) - at[i]) < 0.01);
}

static void a_re_zero_off_home_boots_at_home_with_the_home_reference(void) {
    const double off[FW_N] = {30.0, 30.0, 30.0, 30.0, 30.0, 30.0}; /* the pose the re-zero was made at */
    const double home[FW_N] = {-2.0, 0.5, -3.0, 4.0, -1.0, 2.0};
    int16_t win[FW_N];
    float ref[FW_N];
    for (int i = 0; i < FW_N; i++) {
        win[i] = (int16_t)floor(off[i] / TURN); /* rezero.plan: turns = floor(frame / TURN) */
        ref[i] = (float)(home[i] * M_PI / 180.0);
    }
    boot_win(win, home, 0x3Fu, ref);
    CHECK(w.f.state == FW_OFF && w.f.qok_mask == FW_ALL_LEGS);
    for (int i = 0; i < FW_N; i++) CHECK(fabs(q_deg(i) - home[i]) < 0.01);
    boot_win(win, home, 0, NULL);
    for (int i = 0; i < FW_N; i++) CHECK(fabs(q_deg(i) - (home[i] + (1 - floor(home[i] / TURN)) * TURN)) < 0.01); /* the window's turn at home */
}

void ut_turnpick(void) {
    three_ambiguous_legs_are_all_named_by_the_field_though_the_text_cannot_hold_them();
    a_cold_boot_at_home_takes_the_home_turn_from_its_reference();
    a_cold_boot_near_the_window_edge_takes_its_reference();
    a_reset_takes_the_turn_of_the_last_pose();
    a_re_zero_off_home_boots_at_home_with_the_home_reference();
    a_config_while_off_keeps_every_angle_it_does_not_rewire();
    a_drive_moved_to_another_leg_keeps_its_angle();
    only_the_silent_legs_lose_their_angle_and_the_reboot_keeps_the_turn();
    a_short_blip_that_restarts_the_drive_loses_the_angle_and_keeps_the_pre_blip_reference();
    a_jump_past_the_ceiling_is_a_restart_and_one_within_it_is_motion();
    the_restart_bounds_are_exact();
    a_leg_well_again_lets_its_kept_angle_go();
    a_leg_missing_when_another_faults_loses_its_angle_too();
    two_no_reply_faults_in_a_row();
    a_reference_below_the_window();
    static const double FRACS[] = {0.0, 0.2, -0.2, 0.24, -0.24, 0.26, -0.26, 0.3, -0.3, 0.49, -0.49, 0.51, -0.51};
    for (size_t k = 0; k < sizeof FRACS / sizeof FRACS[0]; k++) the_quarter_turn_band(FRACS[k]);
}
