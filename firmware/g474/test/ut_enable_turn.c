/* Enable with a leg's whole turn one too high (k = +1: its crank angle reads 22.5 deg above the true one, the turn label #1567 asks about).
 * Answer the firmware gives, from fw_power.c / fw_steps.c / fw_admit.c:
 *   (a) Enable HOLDS: enabled_step zeroes each drive where its encoder reads (c = q, target 0) and sends F5 0, so every drive is held
 *       at its own position; the wrong label does not move anything and raises no fault.
 *   (b) no fault at Enable: qok is 1 for every leg (the label is not a qok 0), at_rest reads the speed, and nothing checks the angle's value.
 *   (c) a TARGET of the true pose (the host saying "stay") is a MOVE: target = ratio (q - c) = one whole motor turn (2 pi), and the slew
 *       limiter walks cmd from the wrong crank angle to the true one (the board never sees the turn: a single-turn encoder).
 * The control case with the right labels holds and the same TARGET is no move. */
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
static double shaft[FW_N], zero92[FW_N]; /* motor counts: where each shaft is; where its 0x31 counts from */
static int32_t f5[FW_N]; /* the first F5 each drive was sent after the boot, in counts */
static int f5n[FW_N]; /* F5 frames seen per drive since the boot: a hold that sent none is not a hold */

static const uint8_t ADDR[] = {1, 2, 3, 4, 5, 6};
static const int8_t SIGN[] = {1, -1, 1, -1, 1, -1};
static const int16_t TRUE_TURNS[] = {0, -1, -1, -1, 0, -1};     /* the window that matches LANDING (the bench's calibration) */
static const int16_t LEG3_OFF[] = {0, -1, -1, 0, 0, -1};        /* leg 3's window one whole turn high: its q reads LANDING[3] + 22.5 deg */
static const uint16_t CURRENT[] = {1000, 1000, 1000, 1000, 1000, 1000};
#define TURN 22.5                                               /* deg: one crank turn (360 / ratio 16) */
#define CPD (16.0 * 16384.0 / 360.0)                            /* motor counts per crank degree */

static void place(int i, double q_deg) { shaft[i] = SIGN[i] * q_deg * CPD; }
static double q_deg(int i) { return w.f.leg[i].q * (180.0 / M_PI); }

static void sync(int i) {
    int64_t s = (int64_t)llround(shaft[i]);
    b.d[i].abs = ((s % 16384) + 16384) % 16384;
    b.d[i].pos = (int64_t)llround(shaft[i] - zero92[i]);
    b.d[i].frozen = true; /* the shaft stays where it is: an F5 does not move it here, the target is what the core sends */
}

static void run_to(double until) {
    for (; w.now < until; w.now += 1e-4) {
        fw_run(&w.f, w.now);
        while (b.done < w.n) {
            const fw_frame *fr = &w.fr[b.done++];
            int i = fr->id - 1;
            if (i < 0 || i >= FW_N) continue;
            if (fr->d[0] == 0x92 && !b.d[i].mute) zero92[i] = shaft[i];
            if (fr->d[0] == 0xF5 && f5n[i]++ == 0) f5[i] = (int32_t)(((uint32_t)fr->d[4] << 16 | (uint32_t)fr->d[5] << 8 | fr->d[6]) << 8) >> 8; /* the FIRST F5 since the boot: the Enable's hold, before any stream */
            sync(i);
            ud_serve(&w, &b, fr);
        }
    }
}

/* a G474 that just reset with the drives powered at the true poses; `win` sets each leg's whole turn (CONFIG) */
static void boot(const int16_t *win) {
    memset(&b, 0, sizeof b);
    memset(f5, 0, sizeof f5);
    memset(f5n, 0, sizeof f5n);
    for (int i = 0; i < FW_N; i++) {
        place(i, LANDING[i]);
        zero92[i] = shaft[i];
    }
    uw_init(&w);
    CHECK(fw_config_ref(&w.f, 0.0, ADDR, SIGN, win, CURRENT, 0, NULL));
    run_to(1.0);
    CHECK(w.f.state == FW_OFF && w.f.qok_mask == FW_ALL_LEGS);
}

/* the host's TARGET at the true poses, streamed for 3 s at 100 Hz (untagged: no playout clock to fake) */
static void enable_wait(void) { /* until ON (the host must stream as soon as it is: a silence holds) */
    for (int k = 0; k < 300 && w.f.state != FW_ON; k++) run_to(w.now + 0.01);
    run_to(w.now + 0.15); /* the F5 that holds the drives follows the 0x92s on the bus (ctl queue); under FW_USB_QUIET (0.25 s) */
}

static void stay_at_the_true_pose(void) {
    double qt[FW_N];
    for (int i = 0; i < FW_N; i++) qt[i] = LANDING[i] * (M_PI / 180.0);
    for (int k = 0; k < 300 && w.f.state == FW_ON; k++) {
        CHECK(fw_usb(&w.f, w.now, qt, 0.0, false));
        run_to(w.now + 0.01);
    }
}

/* (a)(b): Enable with the wrong label holds every drive where it reads (F5 0, target 0) and raises no fault */
static void enable_holds_with_a_one_turn_relabel(void) {
    boot(LEG3_OFF);
    CHECK(fabs(q_deg(3) - LANDING[3] - TURN) < 0.01); /* the relabel: leg 3's crank angle is one turn off the true one */
    CHECK(fw_power(&w.f, w.now, FW_POWER_ENABLE));
    enable_wait();
    CHECK(w.f.state == FW_ON);
    for (int i = 0; i < FW_N; i++) {
        CHECK(f5n[i] > 0 && f5[i] == 0); /* (a) F5 0: held where the encoder reads, not one turn away */
        CHECK(fabs(w.f.leg[i].target) < 1e-9);
    }
    CHECK(fabs(q_deg(3) - LANDING[3] - TURN) < 0.01); /* the label is still the wrong one: Enable does not correct it */
}

/* (c): the same Enable, then the host says "stay": the board commands leg 3 one whole motor turn (2 pi, 22.5 deg of crank). The frozen test drive does not
 * follow it, so the firmware faults on the follow check (not a silent walk); a real drive would carry the move out. */
static void a_stay_target_after_a_relabel_is_a_full_turn_move(void) {
    boot(LEG3_OFF);
    CHECK(fw_power(&w.f, w.now, FW_POWER_ENABLE));
    enable_wait();
    CHECK(w.f.state == FW_ON);
    stay_at_the_true_pose();
    CHECK(w.f.state == FW_FAULT && strstr(w.f.fault, "drive does not follow F5") != NULL);
    CHECK(fabs(w.f.leg[3].cmd - (LANDING[3] + TURN) * (M_PI / 180.0)) > 1e-3); /* the slew walk had begun from the relabelled angle */
}

/* control: the right labels hold on Enable and the same stay target commands nothing */
static void a_stay_target_with_the_right_labels_is_no_move(void) {
    boot(TRUE_TURNS);
    CHECK(fw_power(&w.f, w.now, FW_POWER_ENABLE));
    enable_wait();
    CHECK(w.f.state == FW_ON);
    for (int i = 0; i < FW_N; i++) CHECK(f5n[i] > 0 && f5[i] == 0);
    stay_at_the_true_pose();
    CHECK(w.f.state == FW_ON);
    for (int i = 0; i < FW_N; i++) CHECK(fabs(w.f.leg[i].target) < 2e-3); /* motor rad: a few counts of the shaft quantisation (1 count = 3.8e-4 rad) */
}

void ut_enable_turn(void) {
    enable_holds_with_a_one_turn_relabel();
    a_stay_target_after_a_relabel_is_a_full_turn_move();
    a_stay_target_with_the_right_labels_is_no_move();
}
#else
UT_NOT_RUN(ut_enable_turn, "six legs (the Stewart's numbers)")
#endif
