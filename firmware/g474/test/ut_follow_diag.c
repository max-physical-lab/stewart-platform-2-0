/* #341, a drive silently stops following F5: the follow fault holds the other legs at once, but the faulting leg keeps its command until the diagnosis reads
 * (0x39 first, then 0x35, 0x32, 0x3E, 0x34, 0x90) are in or FW_DIAG_CAP has passed, so the 0x39 position error shows the lag the drive had (a hold F5 at its read position
 * first made it ~0 by construction). The scripted drive 2 stays where it reads whatever it is told (frozen), and answers the reads with the values set below.
 * The way out is an Enable that re-enables that leg alone (F3 0, F3 1, 0x92, F5 here) while the others hold; any other fault is resumed as before. */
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
    uw_init(&w);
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
    snprintf(want, sizeof want, "command %.2f deg, read %.2f", w.f.dg.cmd, w.f.dg.read);
    CHECK(strstr(e, want) != NULL && fabs(w.f.dg.cmd - w.f.dg.read) > 1.0); /* the command as it stood, not the read it was held at */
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
    uw_init(&w);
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

/* the follow fault's leg is quiet (diagnosis over, the others holding) and at rest: what an Enable needs */
static double follow_fault_at_rest(void) {
    double tf = hang(NULL, 0);
    ud_run(&w, &b, tf + 0.3);
    CHECK(w.f.state == FW_FAULT && !w.f.leg[LEG].hold_wait && w.f.follow_mask == 1u << LEG);
    return tf;
}

/* Enable out of a follow fault: F3 0, F3 1, 0x92 and the F5 that holds, in that order, to the faulting leg only; every other leg is sent no F3 and no 0x92 and its F5
 * heartbeat never stops; then on, with the leg zeroed where it stands */
static void enable_out_of_a_follow_fault_re_enables_only_that_leg(void) {
    follow_fault_at_rest();
    int n0 = w.n;
    int64_t epoch[FW_N];
    for (int i = 0; i < FW_N; i++) epoch[i] = w.f.leg[i].epoch;
    CHECK(fw_power(&w.f, w.now, FW_POWER_ENABLE) && w.f.state == FW_ENABLING);
    double t0 = w.now;
    ud_run(&w, &b, t0 + 0.02);
    CHECK(w.f.state == FW_ENABLING && !b.d[LEG].enabled && w.f.leg[LEG].drive == DV_OFF); /* its torque is off, the others' on */
    for (int i = 0; i < FW_N; i++)
        if (i != LEG) CHECK(b.d[i].enabled && w.f.leg[i].drive == DV_ON);
    int n1 = w.n;
    while (w.f.state != FW_ON && w.now < t0 + 0.4) ud_run(&w, &b, w.now + 1e-3);
    CHECK(w.f.state == FW_ON && w.f.leg[LEG].epoch == epoch[LEG] + 1 && w.f.leg[LEG].target == 0.0); /* zeroed once, held at its zero */
    ud_run(&w, &b, t0 + 0.4);
    CHECK(w.f.state == FW_ON && !w.f.has_fault && w.f.follow_mask == 0 && b.d[LEG].enabled && w.f.leg[LEG].drive == DV_ON);
    int off = find_frame(n0, LEG, 0xF3, 0), on = find_frame(n0, LEG, 0xF3, 1), zero = find_frame(n0, LEG, 0x92, -1);
    int hold = zero >= 0 ? find_f5(zero, LEG, 0) : -1; /* the F5 after the zero is at its zero */
    CHECK(off >= 0 && on > off && zero > on && hold > zero);
    CHECK(find_f5(n0, LEG, 0) == hold); /* and no F5 of its own at 0 before it */
    for (int k = off; k < hold; k++) CHECK(!(w.fr[k].id == LEG + 1 && w.fr[k].d[0] == 0xF5)); /* none at all from its F3 0 to its zero: its coordinates shift with the F3 1 */
    for (int i = 0; i < FW_N; i++) {
        if (i == LEG) continue;
        CHECK(find_frame(n0, i, 0xF3, -1) < 0 && find_frame(n0, i, 0x92, -1) < 0 && w.f.leg[i].epoch == epoch[i]);
        CHECK(find_frame(n1, i, 0xF5, -1) >= 0 && w.f.leg[i].target == fw_motor(&w.f, i, w.f.leg[i].q)); /* held, throughout */
        /* no gap of its F5s while the leg cycled */
        double last = w.t[n1];
        for (int k = n1; k < w.n; k++)
            if (w.fr[k].id == i + 1 && w.fr[k].d[0] == 0xF5) {
                CHECK(w.t[k] - last < 0.05);
                last = w.t[k];
            }
    }
}

/* the leg's F3 0 is not taken (it is running still): no F3 1, a fault that names the leg and why, the others held */
static void a_leg_that_refuses_f3_0_faults_by_name(void) {
    follow_fault_at_rest();
    b.d[LEG].stuck_on = true;
    int n0 = w.n;
    CHECK(fw_power(&w.f, w.now, FW_POWER_ENABLE));
    ud_run(&w, &b, w.now + 0.4);
    CHECK(w.f.state == FW_FAULT && strstr(w.f.fault, "enable: legs [2] refused F3 0 (still running), not re-enabled") != NULL);
    CHECK(find_frame(n0, LEG, 0xF3, 1) < 0 && find_frame(n0, LEG, 0x92, -1) < 0 && b.d[LEG].enabled && w.f.leg[LEG].drive == DV_ON);
    CHECK(find_frame(n0, 0, 0xF3, -1) < 0 && find_f5(n0, 0, hold_counts(0)) >= 0);
    CHECK(w.f.follow_mask == 1u << LEG); /* still its follow fault: the next Enable does not resume over the stuck lag */
    b.d[LEG].stuck_on = false;
    int n1 = w.n;
    CHECK(fw_power(&w.f, w.now, FW_POWER_ENABLE) && w.f.state == FW_ENABLING);
    ud_run(&w, &b, w.now + 0.4);
    int off = find_frame(n1, LEG, 0xF3, 0), on = find_frame(n1, LEG, 0xF3, 1), zero = find_frame(n1, LEG, 0x92, -1);
    CHECK(w.f.state == FW_ON && off >= 0 && on > off && zero > on && w.f.follow_mask == 0 && w.f.unzeroed == 0);
}

/* the leg's F3 1 is not taken: asked again as in an Enable from off, then a fault that names the leg */
static void a_leg_that_does_not_take_f3_1_faults_by_name(void) {
    follow_fault_at_rest();
    b.d[LEG].skip_f3_on = 100;
    int n0 = w.n;
    CHECK(fw_power(&w.f, w.now, FW_POWER_ENABLE));
    ud_run(&w, &b, w.now + 0.6);
    CHECK(w.f.state == FW_FAULT && strstr(w.f.fault, "enable: legs [2] did not take F3 1") != NULL);
    CHECK(find_frame(n0, LEG, 0x92, -1) < 0 && !b.d[LEG].enabled);
    for (int i = 0; i < FW_N; i++)
        if (i != LEG) CHECK(find_frame(n0, i, 0xF3, -1) < 0 && b.d[i].enabled);
}

/* a fault of any other kind, or a follow fault that another fault joined, is resumed as before: no F3 on the wire, on at once */
static void enable_out_of_any_other_fault_resumes_as_before(int joined) {
    if (joined) {
        follow_fault_at_rest();
        fw_fail(&w.f, "some other fault", false);
        CHECK(w.f.follow_mask == 0);
    } else {
        start();
        stream(0.0, 0.3, &k_tag);
        fw_fail(&w.f, "a fault of another kind", false);
        ud_run(&w, &b, w.now + 0.3);
        CHECK(w.f.follow_mask == 0);
    }
    ud_run(&w, &b, w.now + 0.3);
    int n0 = w.n;
    CHECK(fw_power(&w.f, w.now, FW_POWER_ENABLE) && w.f.state == FW_ON);
    ud_run(&w, &b, w.now + 0.2);
    for (int i = 0; i < FW_N; i++) CHECK(find_frame(n0, i, 0xF3, -1) < 0 && find_frame(n0, i, 0x92, -1) < 0);
}

static void enable_out_of_a_fault_of_another_kind_resumes_as_before(void) { enable_out_of_any_other_fault_resumes_as_before(0); }
static void enable_out_of_a_follow_fault_that_another_fault_joined_resumes_as_before(void) { enable_out_of_any_other_fault_resumes_as_before(1); }

static int f5_after(int from, int leg) { /* the first F5 to `leg` at or after index `from`; -1 none */
    for (int k = from; k < w.n; k++)
        if (w.fr[k].id == leg + 1 && w.fr[k].d[0] == 0xF5) return k;
    return -1;
}

static int count_frames(int from, int leg, int code, int sub) {
    int n = 0;
    for (int k = from; k < w.n; k++)
        if (w.fr[k].id == leg + 1 && w.fr[k].d[0] == code && (sub < 0 || w.fr[k].d[1] == sub)) n++;
    return n;
}

static int run_to_frame(int from, int leg, int code, int sub) { /* runs until that frame is on the wire (at most 0.5 s) */
    double lim = w.now + 0.5;
    while (find_frame(from, leg, code, sub) < 0 && w.now < lim) ud_run(&w, &b, w.now + 1e-4);
    return find_frame(from, leg, code, sub);
}

/* Release, then Enable from off: every leg zeroed, and on */
static void release_then_enable_recovers(void) {
    unsigned unzeroed = w.f.unzeroed;
    CHECK(fw_power(&w.f, w.now, FW_POWER_RELEASE));
    ud_run(&w, &b, w.now + 0.3);
    CHECK(w.f.state == FW_OFF && w.f.unzeroed == unzeroed); /* an F3 0 does not rebase a leg: only the zero does */
    int n0 = w.n;
    CHECK(fw_power(&w.f, w.now, FW_POWER_ENABLE));
    ud_run(&w, &b, w.now + 0.4);
    CHECK(w.f.state == FW_ON && w.f.unzeroed == 0 && w.f.en_mask == FW_ALL_LEGS);
    for (int i = 0; i < FW_N; i++) CHECK(find_frame(n0, i, 0x92, -1) >= 0 && find_frame(n0, i, 0xF3, 1) >= 0 && b.d[i].enabled);
}

/* a second fault (`stop` 0) or a Stop (1) between the leg's F3 0 and its F3 1 (`stage` 0), or between its F3 1 and its zero (1) (#2034): the pair is finished
 * anyway - the leg ends enabled and zeroed, no F5 reaches it before its zero (in stopped none at all: the F7 stands; in fault, at its zero's counts), the
 * others hold, and the next Enable takes the way out instead of refusing the leg */
static void a_fault_or_stop_in_the_re_enable_finishes_the_pair(int stage, int stop) {
    follow_fault_at_rest();
    int n0 = w.n;
    CHECK(fw_power(&w.f, w.now, FW_POWER_ENABLE));
    int off = run_to_frame(n0, LEG, 0xF3, 0), at = off;
    CHECK(off >= 0);
    if (stage) {
        at = run_to_frame(n0, LEG, 0xF3, 1);
        CHECK(at > off && w.f.unzeroed == 1u << LEG && w.f.state == FW_ENABLING);
    }
    if (stop) CHECK(fw_power(&w.f, w.now, FW_POWER_STOP));
    else fw_fail(&w.f, "some other fault", false);
    ud_run(&w, &b, w.now + 0.4);
    CHECK(w.f.state == (stop ? FW_STOPPED : FW_FAULT));
    CHECK(w.f.unzeroed == 0 && b.d[LEG].enabled && w.f.leg[LEG].drive == DV_ON); /* the pair was finished: torque and a zero */
    CHECK(find_frame(off, LEG, 0xF3, 1) >= 0 && find_frame(at, LEG, 0x92, -1) >= 0);
    if (stop) CHECK(f5_after(at, LEG) < 0); /* braked: no F5 to the leg after its F3 0, the F7 stands */
    else {
        int zero = find_frame(at, LEG, 0x92, -1);
        CHECK(find_f5(at, LEG, 0) > zero); /* in fault its first F5 is at its zero, after the 0x92: nothing moved it */
        for (int k = at; k < w.n; k++)
            if (w.fr[k].id == LEG + 1 && w.fr[k].d[0] == 0xF5) CHECK(find_f5(k, LEG, 0) == k); /* and every later one there */
    }
    for (int i = 0; i < FW_N; i++)
        if (i != LEG && !stop) CHECK(find_f5(at, i, hold_counts(i)) >= 0); /* the others held */
    CHECK(fw_power(&w.f, w.now, FW_POWER_ENABLE)); /* not refused disabled or unzeroed: the way out is finished below */
    ud_run(&w, &b, w.now + 0.4);
    CHECK(w.f.state == FW_ON && b.d[LEG].enabled && w.f.unzeroed == 0);
    release_then_enable_recovers();
}

static void a_second_fault_between_f3_0_and_f3_1_finishes_the_pair(void) { a_fault_or_stop_in_the_re_enable_finishes_the_pair(0, 0); }
static void a_second_fault_between_f3_1_and_the_zero_finishes_the_pair(void) { a_fault_or_stop_in_the_re_enable_finishes_the_pair(1, 0); }
static void a_stop_between_f3_0_and_f3_1_finishes_the_pair(void) { a_fault_or_stop_in_the_re_enable_finishes_the_pair(0, 1); }
static void a_stop_between_f3_1_and_the_zero_finishes_the_pair(void) { a_fault_or_stop_in_the_re_enable_finishes_the_pair(1, 1); }

/* the sequence that must never end in a bare resume: a leg that runs away after its F3 1 is not zeroed (the whole Enable from off), a Release is refused by it (its F3 0 is
 * not taken, the others' are), and nothing after that resumes over the leg's shifted coordinates (the runaway leg is lost to the restart check: its way back is a reboot) */
static void a_refused_release_leaves_the_unzeroed_leg_unzeroed(void) {
    follow_fault_at_rest();
    CHECK(fw_power(&w.f, w.now, FW_POWER_RELEASE));
    ud_run(&w, &b, w.now + 0.3);
    CHECK(w.f.state == FW_OFF);
    int n0 = w.n;
    CHECK(fw_power(&w.f, w.now, FW_POWER_ENABLE));
    int on = run_to_frame(n0, LEG, 0xF3, 1);
    CHECK(on >= 0);
    b.d[LEG].frozen = false;
    b.d[LEG].tgt = b.d[LEG].pos + 1000000000LL;
    ud_run(&w, &b, w.now + 0.8);
    CHECK(w.f.state == FW_FAULT && w.f.unzeroed == FW_ALL_LEGS && find_frame(on, LEG, 0x92, -1) < 0);
    b.d[LEG].stuck_on = true;
    CHECK(fw_power(&w.f, w.now, FW_POWER_RELEASE));
    ud_run(&w, &b, w.now + 0.3);
    CHECK(w.f.state == FW_FAULT && strstr(w.f.fault, "release: legs [2] refused F3 0") != NULL);
    CHECK(w.f.unzeroed == FW_ALL_LEGS); /* the Release's F3 0s did not rebase anyone */
    CHECK(!fw_power(&w.f, w.now, FW_POWER_ENABLE)); /* never a bare resume: some leg is disabled or not zeroed */
}

/* the first F3 1 is lost: asked again as in an Enable from off, the leg then zeroed once and held at its zero, no F5 before */
static void an_f3_1_asked_again_that_then_takes_zeroes_the_leg_once(void) {
    follow_fault_at_rest();
    b.d[LEG].skip_f3_on = 1;
    int n0 = w.n;
    int64_t epoch = w.f.leg[LEG].epoch;
    CHECK(fw_power(&w.f, w.now, FW_POWER_ENABLE));
    ud_run(&w, &b, w.now + 0.6);
    CHECK(w.f.state == FW_ON && count_frames(n0, LEG, 0xF3, 1) == 2 && count_frames(n0, LEG, 0x92, -1) == 1 && w.f.leg[LEG].epoch == epoch + 1 && w.f.unzeroed == 0);
    int off = find_frame(n0, LEG, 0xF3, 0), zero = find_frame(n0, LEG, 0x92, -1);
    CHECK(f5_after(off, LEG) > zero);
}

/* the leg is still moving when its F3 1 is checked (it was without torque and the plate sags): the zero is not taken from that read; asked again until FW_CHECK_FOR, then a
 * fault that names the leg, the leg unzeroed and sent no F5 */
static void a_leg_that_is_still_moving_is_not_zeroed(void) {
    follow_fault_at_rest();
    int n0 = w.n;
    CHECK(fw_power(&w.f, w.now, FW_POWER_ENABLE));
    int on = run_to_frame(n0, LEG, 0xF3, 1);
    CHECK(on >= 0);
    b.d[LEG].frozen = false;
    b.d[LEG].tgt = b.d[LEG].pos + 1000000000LL; /* it runs away at the ceiling */
    ud_run(&w, &b, w.now + 0.3);
    CHECK(w.f.state == FW_ENABLING && find_frame(on, LEG, 0x92, -1) < 0);
    ud_run(&w, &b, w.now + 0.5);
    CHECK(w.f.state == FW_FAULT && strstr(w.f.fault, "enable: legs [2] not read at rest after F3 1, not zeroed") != NULL);
    CHECK(find_frame(on, LEG, 0x92, -1) < 0 && f5_after(on, LEG) < 0 && w.f.unzeroed == 1u << LEG);
}

/* a partial Enable stopped between F3 0 and its check, released, and Enabled from off again at once: the old Enable's timed steps find another Enable in charge of the
 * legs and leave it alone (they would fault it as having an F3 0 refused) */
static void a_stopped_partial_enable_leaves_the_next_enable_alone(void) {
    follow_fault_at_rest();
    int n0 = w.n;
    CHECK(fw_power(&w.f, w.now, FW_POWER_ENABLE));
    CHECK(run_to_frame(n0, LEG, 0xF3, 0) >= 0);
    ud_run(&w, &b, w.now + 0.01);
    CHECK(fw_power(&w.f, w.now, FW_POWER_STOP) && w.f.state == FW_STOPPED);
    CHECK(fw_power(&w.f, w.now, FW_POWER_RELEASE) && w.f.state == FW_OFF);
    ud_run(&w, &b, w.now + 0.002);
    int n1 = w.n;
    CHECK(fw_power(&w.f, w.now, FW_POWER_ENABLE) && w.f.state == FW_ENABLING && w.f.en_mask == FW_ALL_LEGS);
    ud_run(&w, &b, w.now + 0.5);
    CHECK(w.f.state == FW_ON && w.f.en_mask == FW_ALL_LEGS && w.f.unzeroed == 0 && strstr(w.f.fault, "refused F3 0") == NULL);
    for (int i = 0; i < FW_N; i++) CHECK(find_frame(n1, i, 0x92, -1) >= 0);
}

/* a Stop after the follow fault (settled to stopped, or its brake still standing) does not end it: the Enable out of it re-enables the leg too, the others held */
static void enable_after_a_stop_or_under_a_brake_re_enables_the_leg(int brake) {
    follow_fault_at_rest();
    if (brake) {
        w.f.braked = true;
    } else {
        CHECK(fw_power(&w.f, w.now, FW_POWER_STOP));
        ud_run(&w, &b, w.now + 0.2);
        CHECK(w.f.state == FW_STOPPED && w.f.follow_mask == 1u << LEG);
    }
    int n0 = w.n;
    CHECK(fw_power(&w.f, w.now, FW_POWER_ENABLE) && w.f.state == FW_ENABLING && !w.f.braked);
    ud_run(&w, &b, w.now + 0.4);
    CHECK(w.f.state == FW_ON);
    int off = find_frame(n0, LEG, 0xF3, 0), on = find_frame(n0, LEG, 0xF3, 1), zero = find_frame(n0, LEG, 0x92, -1);
    CHECK(off >= 0 && on > off && zero > on);
    for (int i = 0; i < FW_N; i++)
        if (i != LEG) CHECK(find_frame(n0, i, 0xF3, -1) < 0 && find_frame(n0, i, 0x92, -1) < 0);
}

static void enable_after_a_stop_re_enables_the_leg(void) { enable_after_a_stop_or_under_a_brake_re_enables_the_leg(0); }
static void enable_under_a_brake_re_enables_the_leg(void) { enable_after_a_stop_or_under_a_brake_re_enables_the_leg(1); }

/* a drive that reads enabled but the core does not hold (not DV_ON) is no resume: refused by name, follow fault or not */
static void enable_refuses_a_leg_the_core_does_not_hold(void) {
    follow_fault_at_rest();
    w.f.leg[LEG].drive = DV_OFF;
    CHECK(!fw_power(&w.f, w.now, FW_POWER_ENABLE) && strstr(w.f.err, "enable: legs [2] are disabled: Release, then Enable") != NULL);
    CHECK(w.f.state == FW_FAULT);
}

/* a timed enable check of an Enable that was stopped and released (another legs' mask) is not another Enable's check: it does not zero the legs before their own F3 1 has had FW_SETTLE */
static void a_stale_enable_check_leaves_the_next_enable_alone(void) {
    follow_fault_at_rest();
    CHECK(fw_power(&w.f, w.now, FW_POWER_RELEASE));
    ud_run(&w, &b, w.now + 0.3);
    CHECK(w.f.state == FW_OFF);
    int n0 = w.n;
    CHECK(fw_power(&w.f, w.now, FW_POWER_ENABLE) && w.f.en_mask == FW_ALL_LEGS);
    double te = w.now;
    fw_at(&w.f, te + 0.02, TS_ENABLED, 1u << LEG, NAN);
    ud_run(&w, &b, te + 0.4);
    int zero = find_frame(n0, 0, 0x92, -1);
    for (int i = 1; i < FW_N; i++) {
        int z = find_frame(n0, i, 0x92, -1);
        if (z >= 0 && (zero < 0 || z < zero)) zero = z;
    }
    CHECK(w.f.state == FW_ON && zero >= 0 && w.t[zero] >= te + FW_SETTLE - 1e-3);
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
    RUN(enable_out_of_a_follow_fault_re_enables_only_that_leg);
    RUN(a_leg_that_refuses_f3_0_faults_by_name);
    RUN(a_leg_that_does_not_take_f3_1_faults_by_name);
    RUN(enable_out_of_a_fault_of_another_kind_resumes_as_before);
    RUN(enable_out_of_a_follow_fault_that_another_fault_joined_resumes_as_before);
    RUN(a_second_fault_between_f3_0_and_f3_1_finishes_the_pair);
    RUN(a_second_fault_between_f3_1_and_the_zero_finishes_the_pair);
    RUN(a_stop_between_f3_0_and_f3_1_finishes_the_pair);
    RUN(a_stop_between_f3_1_and_the_zero_finishes_the_pair);
    RUN(an_f3_1_asked_again_that_then_takes_zeroes_the_leg_once);
    RUN(a_leg_that_is_still_moving_is_not_zeroed);
    RUN(a_stopped_partial_enable_leaves_the_next_enable_alone);
    RUN(enable_after_a_stop_re_enables_the_leg);
    RUN(enable_under_a_brake_re_enables_the_leg);
    RUN(a_refused_release_leaves_the_unzeroed_leg_unzeroed);
    RUN(enable_refuses_a_leg_the_core_does_not_hold);
    RUN(a_stale_enable_check_leaves_the_next_enable_alone);
}
