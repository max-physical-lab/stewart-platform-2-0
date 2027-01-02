/* The record of a follow fault's diagnosis (#1866; fw_core.h fw_diagrec, filled by fw_follow_diag.c): what each register read, when it was asked and answered, how it
 * ended and what became of the leg; then fw_app.c's sending of it (FDIAG). When the reads go out and what the hold does is ut_follow_diag.c's. */
#include "fw_cfg.h"
#include "ut.h"
#if FW_N == 6
#include <math.h>
#include <string.h>

#include "ut.h"
#include "ut_app_fix.h"
#include "ut_drive.h"

#define LEG 2

static uw w;
static ubus b;

static const uint8_t CODES[DG_END - 1] = {0x39, 0x35, 0x32, 0x3E, 0x34, 0x90};

/* on, the drives still while the command moved 0.05 rad: leg LEG's follow fault now, its drive silent to the codes `deaf` from here on. Returns the fault's time. */
static double fault(const uint8_t *deaf, int ndeaf) {
    static const uint8_t home[6] = {0x00, 0x00, 0x0B, 0xB8, 0x01, 0x00};
    memset(&b, 0, sizeof b);
    for (int i = 0; i < FW_N; i++) b.d[i].frozen = true; /* (at 0: a 0x92 does not move the scripted drive's count) */
    b.d[LEG].perr = -5120;
    b.d[LEG].rpm = -7;
    b.d[LEG].io = 0x05;
    ud_store(&b.d[LEG], 0x90, -1, home, 6);
    uw_init(&w);
    uw_identity_cal(&w);
    ud_run(&w, &b, 0.6);
    CHECK(fw_power(&w.f, w.now, FW_POWER_ENABLE));
    ud_run(&w, &b, w.now + 0.08);
    double t0 = w.now, qq[FW_N];
    for (int k = 0; k <= 160; k++) {
        for (int i = 0; i < FW_N; i++) qq[i] = 0.025 * (1.0 - cos(M_PI * k / 160.0));
        fw_usb(&w.f, w.now, qq, 10.0 + k * 1.25e-3, true);
        ud_run(&w, &b, t0 + (k + 1) * 1.25e-3);
    }
    CHECK(w.f.state == FW_ON && w.f.dg.end == DE_NONE && w.f.dg.n == 0); /* nothing to tell before the first fault */
    for (int i = 0; i < ndeaf; i++) b.d[LEG].deaf[deaf[i]] = true;
    b.d[LEG].abs = 0x1234; /* (from here on: the boot took its origin at 0) */
    w.f.now = w.now;
    fw_fail_defer(&w.f, "leg 2: a test cause", LEG);
    return w.now;
}

static bool answered(const fw_dread *x) { return !isnan(x->answered); }

static void every_register_is_kept_with_its_bytes_and_its_times(void) {
    static const uint8_t BYTES[DG_END - 1][6] = {{0xFF, 0xFF, 0xEC, 0x00}, {0, 0, 0, 0, 0x12, 0x34}, {0xFF, 0xF9}, {0x00}, {0x05}, {0x00, 0x00, 0x0B, 0xB8, 0x01, 0x00}};
    static const uint8_t LEN[DG_END - 1] = {4, 6, 2, 1, 1, 6};
    double tf = fault(NULL, 0);
    const fw_diagrec *d = &w.f.dg;
    CHECK(d->n == 1 && d->leg == LEG && d->t == tf && d->end == DE_NONE && isnan(d->done)); /* under way */
    ud_run(&w, &b, tf + FW_DIAG_CAP + 0.01);
    CHECK(d->end == DE_COMPLETE && d->hold == DH_HELD && d->done > tf && d->done < tf + FW_DIAG_CAP);
    double last = tf;
    for (int k = 0; k < DG_END - 1; k++) {
        const fw_dread *x = &d->rd[k];
        CHECK(x->code == CODES[k] && x->n == LEN[k] && memcmp(x->data, BYTES[k], LEN[k]) == 0);
        CHECK(x->asked >= last && x->answered >= x->asked && x->answered <= d->done); /* one after another */
        last = x->answered;
    }
    CHECK(fabs(d->cmd - 0.05 * 180.0 / M_PI) < 0.01 && fabs(d->read) < 0.01); /* the command as it stood, and where the drive read: the hold moved the first onto the second */
    double turn = 360.0 / w.f.cfg.ratio[0];
    CHECK(d->origin >= 0.0 && d->origin < turn && fabs(d->origin - (double)0x1234 / FW_ABS_AXIS * turn) < 1e-6); /* 0x35 as a crank angle, in the turn the leg reads in */
}

/* the first register that is not answered uses up what is left of the cap: it was asked, the ones after it never went out */
static void an_unanswered_register_is_told_from_one_that_was_never_sent(void) {
    static const uint8_t deaf[] = {0x34};
    double tf = fault(deaf, 1);
    const fw_diagrec *d = &w.f.dg;
    ud_run(&w, &b, tf + FW_DIAG_CAP + 0.01);
    CHECK(d->end == DE_CAP && d->hold == DH_HELD && d->done >= tf + FW_DIAG_CAP - 1e-4);
    for (int k = 0; k < DG_IO - 1; k++) CHECK(answered(&d->rd[k]));
    const fw_dread *io = &d->rd[DG_IO - 1], *home = &d->rd[DG_HOME - 1];
    CHECK(!answered(io) && io->asked >= d->rd[DG_STAT - 1].answered && io->asked < d->done && io->n == 0);
    CHECK(!answered(home) && isnan(home->asked) && home->code == 0x90 && b.d[LEG].sent[0x34] == 1);
}

/* the three things that end a diagnosis before its time, with its first register still out */
static void what_cut_it_short_and_what_became_of_the_leg(void) {
    static const uint8_t deaf[] = {0x39};
    const fw_diagrec *d = &w.f.dg;
    for (int how = DE_SECOND_FAULT; how <= DE_SUPPLY_OFF; how++) {
        double tf = fault(deaf, 1);
        ud_run(&w, &b, tf + 0.02);
        CHECK(d->end == DE_NONE);
        if (how == DE_SECOND_FAULT) fw_fail(&w.f, "some other fault", false);
        else if (how == DE_POWER_COMMAND) CHECK(fw_power(&w.f, w.now, FW_POWER_STOP));
        else fw_supply(&w.f, w.now, false);
        CHECK(d->end == how && fabs(d->done - w.now) < 2e-4 && d->hold == (how == DE_SUPPLY_OFF ? DH_NOT_HELD : DH_HELD)); /* (no drive to hold once the supply is off) */
        CHECK(!isnan(d->rd[0].asked) && !answered(&d->rd[0]) && isnan(d->rd[1].asked) && isnan(d->origin));
        CHECK(w.f.leg[LEG].diag == 0 && !w.f.leg[LEG].hold_wait);
        fw_diagrec was = *d;
        ud_run(&w, &b, w.now + 0.2);
        CHECK(memcmp(&was, d, sizeof was) == 0); /* closed: nothing that comes later changes it */
    }
}

static void a_leg_whose_read_was_old_at_the_fault_is_said_to_keep_its_command(void) {
    fault(NULL, 0);
    const fw_diagrec *d = &w.f.dg;
    ud_run(&w, &b, w.now + FW_DIAG_CAP + 0.01);
    CHECK(d->n == 1 && d->hold == DH_HELD);
    w.f.state = FW_ON; /* the next fault, on the same boot */
    w.f.leg[LEG].t_read = w.now - 0.5;
    b.d[LEG].deaf[0x39] = true;
    fw_fail_defer(&w.f, "leg 2: a test cause", LEG);
    CHECK(d->n == 2 && d->end == DE_NONE && !answered(&d->rd[0]) && d->rd[0].n == 0 && isnan(d->origin)); /* a new record: nothing of the last one is left in it */
    ud_run(&w, &b, w.now + FW_DIAG_CAP + 0.01);
    CHECK(d->end == DE_CAP && d->hold == DH_READ_TOO_OLD);
}

/* a position read still out at the fault is not the diagnosis' first register: nothing was asked, whatever is out when the cap comes */
static void a_position_read_still_out_at_the_fault_is_not_a_register_asked(void) {
    fault(NULL, 0);
    const fw_diagrec *d = &w.f.dg;
    const fw_leg *l = &w.f.leg[LEG];
    ud_run(&w, &b, w.now + FW_DIAG_CAP + 0.01);
    b.d[LEG].hold31 = true;
    w.f.state = FW_ON; /* the next fault, on the same boot */
    for (int k = 0; k < 60 && (isnan(l->asked) || l->req_kind != RQ_POS); k++) ud_run(&w, &b, w.now + 1e-3);
    CHECK(!isnan(l->asked) && l->req_kind == RQ_POS);
    fw_fail_defer(&w.f, "leg 2: a test cause", LEG);
    ud_run(&w, &b, w.now + FW_DIAG_CAP + 0.01);
    CHECK(d->n == 2 && d->end == DE_CAP);
    for (int k = 0; k < DG_END - 1; k++) CHECK(isnan(d->rd[k].asked) && !answered(&d->rd[k]));
}

/* the command is a crank angle: the same one for a drive that turns the other way (its F5 target is of the other sign) */
static void the_command_is_a_crank_angle_whichever_way_the_drive_turns(void) {
    fault(NULL, 0);
    double was = w.f.dg.cmd;
    w.f.cfg.sign[LEG] = -w.f.cfg.sign[LEG];
    w.f.leg[LEG].target = -w.f.leg[LEG].target;
    fw_diag_open(&w.f, LEG);
    CHECK(was > 1.0 && fabs(w.f.dg.cmd - was) < 1e-9);
}

/* what the scripted drive cannot show (it answers in the instant it is asked, and stands at 0): a reply keeps its own two times, the read angle is in degrees, and
 * 0x35's angle is in the whole turn the leg is in, not in the nearest one */
static void a_reply_keeps_its_two_times_and_the_turn_the_leg_is_in(void) {
    fault(NULL, 0);
    const fw_diagrec *d = &w.f.dg;
    fw_leg *l = &w.f.leg[LEG];
    double turn = 360.0 / w.f.cfg.ratio[0], at = 1.8 * turn; /* past the half of its turn */
    l->q = at * (M_PI / 180.0);
    fw_diag_open(&w.f, LEG);
    CHECK(fabs(d->read - at) < 1e-9);
    fw_reply err = {.code = 0x39, .dlc = 6, .crc_ok = true}, abs = {.code = 0x35, .dlc = 8, .crc_ok = true, .val = llround(0.8 * FW_ABS_AXIS)};
    l->ask_t = w.now + 0.001;
    fw_boot_done(&w.f, LEG, RQ_ERR, &err, w.now + 0.002);
    fw_boot_done(&w.f, LEG, RQ_DORIGIN, &abs, w.now + 0.003);
    CHECK(d->rd[0].asked == w.now + 0.001 && d->rd[0].answered == w.now + 0.002);
    CHECK(fabs(d->origin - at) < 0.01);
}

/* ---- the sending ---- */
static int fdiags(void) { /* the FDIAG frames written since the last call, each one checked against the record */
    uint8_t want[FW_WIRE_OUT];
    size_t n = fw_wire_fdiag(want, &r.a.core.dg);
    int k = 0;
    for (int i = 0; i < r.nout && i < OUT_MAX; i++) {
        uint8_t body[FW_WIRE_OUT];
        size_t len;
        if (!ua_up(i, body, &len) || body[0] != WT_FDIAG) continue;
        CHECK(r.out[i].n == n && memcmp(r.out[i].b, want, n) == 0 && !r.out[i].droppable);
        k++;
    }
    r.nout = 0;
    return k;
}

static int healths(int n) { /* that many HEALTH ticks: the FDIAGs they sent */
    int k = 0;
    for (; n > 0; n--) {
        for (int i = 0; i < FW_HEALTH_TICKS; i++) fw_app_report(&r.a);
        k += fdiags();
    }
    return k;
}

static void record(uint16_t n, uint8_t end) {
    fw_diagrec *d = &r.a.core.dg;
    memset(d, 0, sizeof *d);
    d->n = n;
    d->leg = LEG;
    d->end = end;
    for (int k = 0; k < DG_END - 1; k++) d->rd[k].code = CODES[k];
}

static void the_app_sends_a_diagnosis_when_it_is_over_and_the_port_takes_it(void) {
    ua_start(FW_RESET_POWER, false);
    CHECK(healths(2) == 0); /* none since boot */
    r.a.core.state = FW_FAULT;
    record(1, DE_NONE);
    CHECK(healths(2) == 0); /* under way */
    r.a.core.dg.end = DE_COMPLETE;
    r.accept = false; /* no host: the port refuses */
    for (int i = 0; i < 2 * FW_HEALTH_TICKS; i++) fw_app_report(&r.a);
    r.nout = 0;
    r.accept = true;
    CHECK(healths(1) == 1);
}

static void the_app_sends_it_again_once_a_second_while_the_fault_stands(void) {
    CHECK(fabs(FW_DIAG_AGAIN * FW_HEALTH_TICKS * FW_TICK - 1.0) < 1e-9); /* (the second itself: the counts below are in the constant's own units) */
    ua_start(FW_RESET_POWER, false);
    r.a.core.state = FW_FAULT;
    record(1, DE_CAP);
    CHECK(healths(1) == 1);
    CHECK(healths(FW_DIAG_AGAIN) == 1);
    r.a.core.state = FW_STOPPED; /* a Stop leaves the fault unexplained still */
    CHECK(healths(2 * FW_DIAG_AGAIN) == 2);
    r.a.core.state = FW_ENABLING;
    CHECK(healths(2 * FW_DIAG_AGAIN) == 0);
    r.a.core.state = FW_FAULT; /* another fault, with no diagnosis of its own: the old one is not its */
    CHECK(healths(2 * FW_DIAG_AGAIN) == 0);
    record(2, DE_COMPLETE);
    CHECK(healths(1) == 1);
}

static void a_diagnosis_whose_fault_was_left_before_it_went_up_goes_up_once(void) {
    ua_start(FW_RESET_POWER, false);
    r.a.core.state = FW_OFF;
    record(1, DE_POWER_COMMAND);
    CHECK(healths(1) == 1);
    CHECK(healths(2 * FW_DIAG_AGAIN) == 0);
}

/* ---- a CONFIG of another wiring (here another working current) starts the core over (fw_config.c) ---- */
static bool config(int ma) {
    static const uint8_t addr[FW_N] = {1, 2, 3, 4, 5, 6};
    static const int8_t sign[FW_N] = {1, 1, 1, 1, 1, 1};
    static const int16_t turns[FW_N];
    uint16_t current[FW_N];
    for (int i = 0; i < FW_N; i++) current[i] = (uint16_t)ma;
    return fw_config(&r.a.core, r.a.core.now, addr, sign, turns, current);
}

static void diagnosed(void) { /* a follow fault out of ON, its diagnosis over at once */
    fw_t *f = &r.a.core;
    f->state = FW_ON;
    fw_fail_defer(f, "leg 2: a test cause", LEG);
    fw_diag_end(f, LEG, DE_COMPLETE);
}

static void released(void) { /* off, and nothing left to carry out: a CONFIG is taken */
    fw_t *f = &r.a.core;
    f->state = FW_OFF;
    f->ndue = f->nctl = 0;
}

static void a_diagnosis_after_a_config_goes_up_like_any_other(void) {
    ua_start(FW_RESET_POWER, false);
    CHECK(config(1000));
    for (int k = 1; k <= 2; k++) {
        diagnosed();
        CHECK(r.a.core.dg.n == k); /* (counted since boot) */
        CHECK(healths(1) == 1);
        released();
        CHECK(healths(1) == 0);
        CHECK(config(1000 + k));
    }
}

static void a_diagnosis_still_to_go_up_outlives_a_config(void) {
    uint8_t was[FW_WIRE_OUT], is[FW_WIRE_OUT];
    ua_start(FW_RESET_POWER, false);
    CHECK(config(1000));
    diagnosed();
    size_t n = fw_wire_fdiag(was, &r.a.core.dg);
    released();
    CHECK(config(1001));
    CHECK(fw_wire_fdiag(is, &r.a.core.dg) == n && memcmp(was, is, n) == 0);
    CHECK(healths(1) == 1);
    CHECK(healths(2 * FW_DIAG_AGAIN) == 0);
}

void ut_diag_record(void) {
    every_register_is_kept_with_its_bytes_and_its_times();
    an_unanswered_register_is_told_from_one_that_was_never_sent();
    what_cut_it_short_and_what_became_of_the_leg();
    a_leg_whose_read_was_old_at_the_fault_is_said_to_keep_its_command();
    a_position_read_still_out_at_the_fault_is_not_a_register_asked();
    the_command_is_a_crank_angle_whichever_way_the_drive_turns();
    a_reply_keeps_its_two_times_and_the_turn_the_leg_is_in();
    the_app_sends_a_diagnosis_when_it_is_over_and_the_port_takes_it();
    the_app_sends_it_again_once_a_second_while_the_fault_stands();
    a_diagnosis_whose_fault_was_left_before_it_went_up_goes_up_once();
    a_diagnosis_after_a_config_goes_up_like_any_other();
    a_diagnosis_still_to_go_up_outlives_a_config();
}
#else
UT_NOT_RUN(ut_diag_record, "six legs (the Stewart's numbers)")
#endif
