/* #341, a drive silently stops following F5: the follow fault holds the other legs at once, but the faulting leg keeps its command until the diagnosis reads
 * (0x39 first, then 0x35, 0x32, 0x3E, 0x34, 0x90) are in or FW_DIAG_CAP has passed, so the 0x39 position error shows the lag the drive had (a hold F5 at its read position
 * first made it ~0 by construction). The scripted drive 2 stays where it reads whatever it is told (frozen), and answers the reads with the values set below. */
#include <stdlib.h>
#include <string.h>

#include "ut.h"
#include "ut_drive.h"

#define LEG 2
#define PERR (-5120) /* counts: -5120 / 51200 of a motor turn = -2.25 crank deg at the ratio 16 */

static uw w;
static ubus b;

static void stream(double q, double seconds, int *k) { /* the host's TARGETs every 1.25 ms, tags increasing */
    double end = w.now + seconds, qq[FW_N];
    for (int i = 0; i < FW_N; i++) qq[i] = q;
    while (w.now < end) {
        fw_usb(&w.f, w.now, qq, 10.0 + (*k)++ * 1.25e-3, true);
        ud_run(&w, &b, w.now + 1.25e-3);
    }
}

static void sweep(double q0, double q1, double seconds, int *k) { /* a smooth half-cosine sweep q0 -> q1 on every leg, within FW_ACCEL_LIM; ends at the fault */
    double end = w.now + seconds, t0 = w.now, qq[FW_N];
    while (w.now < end && w.f.state == FW_ON) {
        double u = (w.now - t0) / seconds;
        double s = 0.5 * (1.0 - cos(M_PI * (u > 1.0 ? 1.0 : u)));
        for (int i = 0; i < FW_N; i++) qq[i] = q0 + (q1 - q0) * s;
        fw_usb(&w.f, w.now, qq, 10.0 + (*k)++ * 1.25e-3, true);
        ud_run(&w, &b, w.now + 1.25e-3);
    }
}

static int k_tag; /* the host's tag counter of the run in progress */

/* the machine on and streaming, the drives scripted as above and still */
static void start(void) {
    int *k = &k_tag;
    *k = 0;
    memset(&b, 0, sizeof b);
    for (int i = 0; i < FW_N; i++) b.d[i].pos = 12345 + 100 * i, b.d[i].frozen = true;
    b.d[LEG].perr = PERR;
    b.d[LEG].rpm = -7;
    b.d[LEG].io = 0x05;
    static const uint8_t home[6] = {0x00, 0x00, 0x0B, 0xB8, 0x01, 0x00};
    ud_store(&b.d[LEG], 0x90, -1, home, 6);
    uw_init_cfg(&w, true);
    uw_identity_cal(&w);
    b.done = 0;
    ud_run(&w, &b, 0.6);
    CHECK(w.f.state == FW_OFF && fw_power(&w.f, w.now, FW_POWER_ENABLE));
    ud_run(&w, &b, w.now + 0.08);
    CHECK(w.f.state == FW_ON);
    stream(0.0, 0.05, k);
}

/* leg 2's drive hung: returns at its follow fault. `deaf`: the codes (0x00 reads: the code read) that drive does not answer from then on. */
static double hang(const uint8_t *deaf, int ndeaf) {
    int *k = &k_tag;
    start();
    for (int i = 0; i < FW_N; i++) b.d[i].frozen = false;
    sweep(0.0, 0.3, 1.0, k);
    CHECK(w.f.state == FW_ON);
    b.d[LEG].frozen = true;
    sweep(0.3, 0.6, 1.0, k);
    CHECK(w.f.state == FW_FAULT && strstr(w.f.fault, "leg 2: drive does not follow F5") != NULL);
    for (int i = 0; i < ndeaf; i++) b.d[LEG].deaf[deaf[i]] = true; /* (not before: the boot reads 0x35 too) */
    return w.f.leg[LEG].hold_by - FW_DIAG_CAP; /* the fault's own time */
}

static int first_at(double t) {
    int k = 0;
    while (k < w.n && w.t[k] < t - 1e-9) k++;
    return k;
}

static int find_frame(int from, int leg, int code, int sub) { /* the first frame to `leg` with first byte `code` (and second `sub`, if >= 0) at or after index `from`; -1 none */
    for (int k = from; k < w.n; k++)
        if (w.fr[k].id == leg + 1 && w.fr[k].d[0] == code && (sub < 0 || w.fr[k].d[1] == sub)) return k;
    return -1;
}

static int find_f5(int from, int leg, int32_t counts) {
    for (int k = from; k < w.n; k++)
        if (w.fr[k].id == leg + 1 && w.fr[k].d[0] == 0xF5 &&
            (int32_t)(((uint32_t)w.fr[k].d[4] << 16 | (uint32_t)w.fr[k].d[5] << 8 | w.fr[k].d[6]) << 8) >> 8 == counts)
            return k;
    return -1;
}

static int32_t hold_counts(int leg) { return (int32_t)can42d_quant(fw_motor(&w.f, leg, w.f.leg[leg].q)); }

/* the others are held at once where they read; the faulting leg is not, and still sends its command, until its diagnosis is in; then it is held where it reads,
 * and the 0x39 request (the first of the six) is on the wire before that hold F5 */
static void the_faulting_leg_is_held_after_its_diagnosis_the_others_at_once(void) {
    double tf = hang(NULL, 0);
    int at = first_at(tf);
    double target0 = w.f.leg[LEG].target;
    int32_t cmd = (int32_t)can42d_quant(target0), hold = hold_counts(LEG);
    CHECK(w.f.leg[LEG].hold_wait && w.f.leg[LEG].diag == DG_ERR);
    CHECK(abs(cmd - hold) > 1000); /* the test means something: the command is far from where the drive reads */
    ud_run(&w, &b, w.now + 0.003);
    for (int i = 0; i < FW_N; i++) {
        if (i == LEG) continue;
        int h = find_f5(at, i, hold_counts(i));
        CHECK(!w.f.leg[i].hold_wait && w.f.leg[i].target == fw_motor(&w.f, i, w.f.leg[i].q) && h >= 0 && w.t[h] - tf < 0.003); /* held where it reads, within the fault's own ms */
    }
    CHECK(find_f5(at, LEG, hold) < 0 && find_f5(at, LEG, cmd) >= 0 && w.f.leg[LEG].target == target0 && w.f.leg[LEG].hold_wait); /* still its command */
    while (w.f.leg[LEG].hold_wait && w.now < tf + 0.2) ud_run(&w, &b, w.now + 1e-3);
    double held = w.now - tf;
    CHECK(!w.f.leg[LEG].hold_wait && held < FW_DIAG_CAP && w.f.leg[LEG].diag == 0);
    int req[6] = {find_frame(at, LEG, 0x39, -1), find_frame(at, LEG, 0x35, -1), find_frame(at, LEG, 0x32, -1), find_frame(at, LEG, 0x3E, -1),
                  find_frame(at, LEG, 0x34, -1), find_frame(at, LEG, 0x00, 0x90)};
    int h = find_f5(at, LEG, hold);
    for (int k = 0; k < 6; k++) CHECK(req[k] >= 0 && (k == 0 || req[k] > req[k - 1]) && req[k] < h); /* the reads in order, all before the hold F5 */
    CHECK(h >= 0 && w.f.leg[LEG].target == fw_motor(&w.f, LEG, w.f.leg[LEG].q));
    char want[64];
    CHECK(strstr(w.f.fault, "leg 2: drive does not follow F5") != NULL && strstr(w.f.fault, "leg 2: held after") != NULL && strlen(w.f.fault) < FW_FAULT_LEN); /* the cause stays: the line got what room was left */
    snprintf(want, sizeof want, "0x39 error %.2f deg", (double)PERR / 51200.0 * 360.0 / w.f.cfg.ratio);
    CHECK(strstr(w.f.fault, want) != NULL); /* the key datum is the first thing after the hold */
    const char *e = strstr(w.log, "E leg 2: held after"); /* the console has the whole line */
    CHECK(e != NULL && strstr(e, want) != NULL && strstr(e, "0x32 -7 rpm") != NULL && strstr(e, "0x3E 0,") != NULL && strstr(e, "0x34 0x05 IN_1+OUT_1") != NULL);
    CHECK(strstr(e, "0x90 00 00 0B B8 01 00") != NULL && strstr(e, "no answer") == NULL && strstr(e, "(cap)") == NULL && strstr(e, "0x35 crank") != NULL);
    snprintf(want, sizeof want, "command %.2f deg, read %.2f", w.f.leg[LEG].dg_cmd, w.f.leg[LEG].dg_read);
    CHECK(strstr(e, want) != NULL && fabs(w.f.leg[LEG].dg_cmd - w.f.leg[LEG].dg_read) > 1.0); /* the command as it stood, not the read it was held at */
}

/* no answer to any read: the hold goes out when the cap is reached (not before, not much later), and the line says every read was missing */
static void a_drive_that_answers_nothing_is_held_at_the_cap(void) {
    static const uint8_t deaf[] = {0x39, 0x35, 0x32, 0x3E, 0x34, 0x90};
    double tf = hang(deaf, sizeof deaf);
    int at = first_at(tf);
    int32_t hold = hold_counts(LEG);
    ud_run(&w, &b, tf + FW_DIAG_CAP - 0.002);
    CHECK(w.f.leg[LEG].hold_wait && find_f5(at, LEG, hold) < 0);
    ud_run(&w, &b, tf + FW_DIAG_CAP + 0.01);
    int h = find_f5(at, LEG, hold);
    CHECK(!w.f.leg[LEG].hold_wait && h >= 0 && w.t[h] - tf >= FW_DIAG_CAP - 1e-4 && w.t[h] - tf < FW_DIAG_CAP + 0.005);
    CHECK(strstr(w.log, "no answer: 0x39 0x35 0x32 0x3E 0x34 0x90") != NULL && strstr(w.log, "(cap)") != NULL && w.f.leg[LEG].diag == 0);
    CHECK(strstr(w.f.fault, "leg 2: drive does not follow F5") != NULL && strstr(w.f.fault, "leg 2: held after") != NULL);
    CHECK(w.f.state == FW_FAULT && w.f.leg[LEG].drive == DV_ON);
}

/* only the last reads missing: what came is in the line, and the missing ones are named */
static void the_line_names_the_reads_that_did_not_come(void) {
    static const uint8_t deaf[] = {0x34, 0x90};
    double tf = hang(deaf, sizeof deaf);
    ud_run(&w, &b, tf + FW_DIAG_CAP + 0.01);
    CHECK(!w.f.leg[LEG].hold_wait);
    char want[64];
    snprintf(want, sizeof want, "0x39 error %.2f deg", (double)PERR / 51200.0 * 360.0 / w.f.cfg.ratio);
    CHECK(strstr(w.log, want) != NULL && strstr(w.log, "0x3E 0") != NULL && strstr(w.log, "no answer: 0x34 0x90") != NULL && strstr(w.log, "(cap)") != NULL);
}

/* a second fault while the hold waits: the leg is held at once, and its diagnosis ends there (no read after the hold is the drive's state under the old command) */
static void a_second_fault_holds_the_waiting_leg_at_once(void) {
    static const uint8_t deaf[] = {0x39, 0x35, 0x32, 0x3E, 0x34, 0x90};
    double tf = hang(deaf, sizeof deaf);
    int at = first_at(tf);
    int32_t hold = hold_counts(LEG);
    ud_run(&w, &b, tf + 0.02);
    CHECK(w.f.leg[LEG].hold_wait && find_f5(at, LEG, hold) < 0);
    int n0 = w.n;
    fw_fail(&w.f, "some other fault", false);
    CHECK(!w.f.leg[LEG].hold_wait && w.f.leg[LEG].diag == 0 && w.f.leg[LEG].target == fw_motor(&w.f, LEG, w.f.leg[LEG].q));
    ud_run(&w, &b, w.now + 0.003);
    CHECK(find_f5(n0, LEG, hold) >= 0);
    CHECK(strstr(w.log, "(second fault)") != NULL && strstr(w.f.fault, "some other fault") != NULL && strstr(w.f.fault, "does not follow") != NULL);
    int n1 = w.n;
    ud_run(&w, &b, w.now + 0.2);
    CHECK(find_frame(n1, LEG, 0x39, -1) < 0 && find_frame(n1, LEG, 0x00, 0x90) < 0); /* the diagnosis asks nothing more */
}

/* a Stop while the hold waits: the F5 of the hold goes before the F7, none after it; the leg is braked like the others */
static void a_stop_while_the_hold_waits_brakes_and_sends_no_f5_after_the_f7(void) {
    static const uint8_t deaf[] = {0x39, 0x35, 0x32, 0x3E, 0x34, 0x90};
    double tf = hang(deaf, sizeof deaf);
    ud_run(&w, &b, tf + 0.02);
    CHECK(w.f.leg[LEG].hold_wait);
    int n0 = w.n;
    CHECK(fw_power(&w.f, w.now, FW_POWER_STOP));
    ud_run(&w, &b, w.now + 0.1);
    int f7 = find_frame(n0, LEG, 0xF7, -1);
    CHECK(f7 >= 0 && find_frame(f7, LEG, 0xF5, -1) < 0 && !w.f.leg[LEG].hold_wait && w.f.braked);
    CHECK(strstr(w.log, "(power command)") != NULL);
    for (int i = 0; i < FW_N; i++) CHECK(find_frame(n0, i, 0xF7, -1) >= 0 && find_frame(find_frame(n0, i, 0xF7, -1), i, 0xF5, -1) < 0);
}


/* the diagnosis ends in the middle of its 0x35 (`how`: the cap, a second fault, a power command) and the drive answers after: that answer is not the boot's origin
 * (no 0x92 to the held drive, no angle taken, nothing zeroed) */
static void a_late_0x35_answer_is_not_a_boot_origin(int how) {
    static const uint8_t deaf[] = {0x35};
    double tf = hang(deaf, sizeof deaf);
    fw_leg *l = &w.f.leg[LEG];
    while (!(l->diag == DG_ORIGIN && !isnan(l->asked)) && w.now < tf + 0.05) ud_run(&w, &b, w.now + 1e-4);
    CHECK(l->diag == DG_ORIGIN && l->req_kind == RQ_DORIGIN);
    if (how == 0) {
        while (l->hold_wait && w.now < tf + 0.2) ud_run(&w, &b, w.now + 1e-3);
    } else if (how == 1) {
        fw_fail(&w.f, "some other fault", false);
    } else {
        CHECK(fw_power(&w.f, w.now, FW_POWER_STOP));
    }
    CHECK(!l->hold_wait && l->diag == 0 && !isnan(l->asked)); /* over, with its request still out */
    int n0 = w.n;
    unsigned qok = w.f.qok_mask, booted = w.f.booted_mask;
    double c = l->c, q = l->q;
    int64_t epoch = l->epoch;
    const uint8_t p[7] = {0x35, 0, 0, 0, 0, 0x12, 0x34};
    ud_reply(&w, LEG, p, 7);
    ud_run(&w, &b, w.now + 0.05);
    CHECK(find_frame(n0, LEG, 0x92, -1) < 0 && w.f.qok_mask == qok && w.f.booted_mask == booted && l->c == c && l->epoch == epoch && l->q == q);
}

static void a_late_0x35_answer_after_the_cap_is_not_a_boot_origin(void) { a_late_0x35_answer_is_not_a_boot_origin(0); }
static void a_late_0x35_answer_after_a_second_fault_is_not_a_boot_origin(void) { a_late_0x35_answer_is_not_a_boot_origin(1); }
static void a_late_0x35_answer_after_a_power_command_is_not_a_boot_origin(void) { a_late_0x35_answer_is_not_a_boot_origin(2); }

/* the hold is where the stored read stood at the fault, whatever the read's age is by the time the diagnosis ends (its own reads displaced the position reads) */
static void the_hold_pose_is_fixed_at_the_fault(void) {
    static const uint8_t deaf[] = {0x39, 0x35, 0x32, 0x3E, 0x34, 0x90};
    double tf = hang(deaf, sizeof deaf);
    int at = first_at(tf);
    int32_t hold = hold_counts(LEG);
    CHECK(!w.f.leg[LEG].hold_stale);
    ud_run(&w, &b, tf + 0.05);
    w.f.leg[LEG].t_read = w.now - 0.5; /* its read is old now, as a longer wait would have made it */
    ud_run(&w, &b, tf + FW_DIAG_CAP + 0.01);
    CHECK(!w.f.leg[LEG].hold_wait && find_f5(at, LEG, hold) >= 0 && w.f.leg[LEG].target == w.f.leg[LEG].hold_to);
    CHECK(strstr(w.log, "E leg 2: held after") != NULL);
}

/* a stored read that was already old at the fault is no pose: the leg keeps its command, as any stale leg does, and the line says so */
static void a_read_that_was_old_at_the_fault_keeps_the_command_and_the_line_says_so(void) {
    start();
    for (int i = 0; i < FW_N; i++) b.d[i].frozen = false;
    sweep(0.0, 0.2, 0.2, &k_tag); /* the command ends far from where the drives read, and the follow window has not run out */
    CHECK(w.f.state == FW_ON);
    double target0 = w.f.leg[LEG].target;
    int at = w.n;
    w.f.leg[LEG].t_read = w.now - 0.5;
    fw_fail_defer(&w.f, "leg 2: a test cause", LEG);
    CHECK(w.f.leg[LEG].hold_wait && w.f.leg[LEG].hold_stale && w.f.leg[LEG].hold_to == target0);
    double t0 = w.now;
    while (w.f.leg[LEG].hold_wait && w.now < t0 + 0.2) ud_run(&w, &b, w.now + 1e-3);
    CHECK(w.f.leg[LEG].target == target0 && find_f5(at, LEG, (int32_t)can42d_quant(target0)) >= 0);
    CHECK(strstr(w.log, "E leg 2: read older than 100 ms at the fault, keeps its command") != NULL && strstr(w.f.fault, "leg 2: a test cause") != NULL);
}

/* the host's TARGETs are ignored in a fault: the waiting leg's command does not move */
static void a_target_during_the_wait_leaves_the_command_alone(void) {
    static const uint8_t deaf[] = {0x39, 0x35, 0x32, 0x3E, 0x34, 0x90};
    double tf = hang(deaf, sizeof deaf);
    ud_run(&w, &b, tf + 0.02);
    double target0 = w.f.leg[LEG].target, qq[FW_N];
    for (int i = 0; i < FW_N; i++) qq[i] = -0.2;
    fw_usb(&w.f, w.now, qq, 99.0, true);
    CHECK(w.f.leg[LEG].hold_wait && w.f.leg[LEG].target == target0);
}

/* Release and Enable hold the waiting leg first, before they do anything else (Enable may be refused: the hold is not undone) */
static void release_or_enable_holds_the_waiting_leg_first(int enable) {
    static const uint8_t deaf[] = {0x39, 0x35, 0x32, 0x3E, 0x34, 0x90};
    double tf = hang(deaf, sizeof deaf);
    int32_t hold = hold_counts(LEG);
    ud_run(&w, &b, tf + 0.02);
    CHECK(w.f.leg[LEG].hold_wait);
    int n0 = w.n;
    (void)fw_power(&w.f, w.now, enable ? FW_POWER_ENABLE : FW_POWER_RELEASE);
    CHECK(!w.f.leg[LEG].hold_wait && w.f.leg[LEG].diag == 0);
    ud_run(&w, &b, w.now + 0.2);
    int h = find_f5(n0, LEG, hold), f3 = find_frame(n0, LEG, 0xF3, -1);
    CHECK(h >= 0 && (f3 < 0 || h < f3));
    CHECK(strstr(w.log, "(power command)") != NULL);
}

static void release_holds_the_waiting_leg_first(void) { release_or_enable_holds_the_waiting_leg_first(0); }
static void enable_holds_the_waiting_leg_first(void) { release_or_enable_holds_the_waiting_leg_first(1); }

/* every other kind of fault holds every leg at once, as before */
static void any_other_fault_holds_every_leg_at_once(void) {
    int k = 0;
    memset(&b, 0, sizeof b);
    for (int i = 0; i < FW_N; i++) b.d[i].pos = 12345 + 100 * i, b.d[i].frozen = true;
    uw_init_cfg(&w, true);
    uw_identity_cal(&w);
    b.done = 0;
    ud_run(&w, &b, 0.6);
    CHECK(fw_power(&w.f, w.now, FW_POWER_ENABLE));
    ud_run(&w, &b, w.now + 0.08);
    stream(0.0, 0.3, &k); /* every leg has read since the zero */
    double tf = w.now;
    int at = first_at(tf);
    fw_fail(&w.f, "a fault of another kind", false);
    ud_run(&w, &b, w.now + 0.003);
    for (int i = 0; i < FW_N; i++) {
        CHECK(!w.f.leg[i].hold_wait && w.f.leg[i].diag == 0 && w.f.leg[i].target == fw_motor(&w.f, i, w.f.leg[i].q));
        int h = find_f5(at, i, hold_counts(i));
        CHECK(h >= 0 && w.t[h] - tf < 0.003);
    }
}

#define RUN(f) do { f(); CHECK(w.n < UW_MAX); } while (0)

void ut_follow_diag(void) {
    RUN(the_faulting_leg_is_held_after_its_diagnosis_the_others_at_once);
    RUN(a_drive_that_answers_nothing_is_held_at_the_cap);
    RUN(the_line_names_the_reads_that_did_not_come);
    RUN(a_second_fault_holds_the_waiting_leg_at_once);
    RUN(a_stop_while_the_hold_waits_brakes_and_sends_no_f5_after_the_f7);
    RUN(a_late_0x35_answer_after_the_cap_is_not_a_boot_origin);
    RUN(a_late_0x35_answer_after_a_second_fault_is_not_a_boot_origin);
    RUN(a_late_0x35_answer_after_a_power_command_is_not_a_boot_origin);
    RUN(the_hold_pose_is_fixed_at_the_fault);
    RUN(a_read_that_was_old_at_the_fault_keeps_the_command_and_the_line_says_so);
    RUN(a_target_during_the_wait_leaves_the_command_alone);
    RUN(release_holds_the_waiting_leg_first);
    RUN(enable_holds_the_waiting_leg_first);
    RUN(any_other_fault_holds_every_leg_at_once);
}
