/* Clear (fw_power.c power_clear, fw_steps.c cleared): one table over the legs' states before the command.
 * Each row: the tripped legs and the fault's kind before, the answer Clear gives (and its refusal words),
 * what goes on the wire to each leg in order (0x3D only to the tripped ones, nothing to a clearing leg inside
 * its quiet time, then 0x92+F5 for a resync to stopped or F3 0 for a return to off), and after: the STATUS
 * state, each leg's drive on it, clearable and the fault text. The scripted drives answer what is asked;
 * a leg that re-enables after its 0x3D is flipped enabled at FW_REENABLE, as a real drive's 1.28-1.38 s does. */
#include "fw_cfg.h"
#include "ut.h"
#if FW_N == 6
#include <math.h>
#include <string.h>

#include "ut.h"
#include "ut_drive.h"

static uw w;
static ubus b;

static void run_for(double secs) { /* the host alive meanwhile, as ut_held.c */
    for (double end = w.now + secs; w.now < end;) {
        w.f.usb_t = w.now;
        ud_run(&w, &b, w.now + 0.005 < end ? w.now + 0.005 : end);
    }
}

static void on_machine(void) {
    memset(&b, 0, sizeof b);
    uw_init(&w);
    uw_identity_cal(&w);
    b.done = 0;
    ud_run(&w, &b, 1.0);
    CHECK(w.f.state == FW_OFF && fw_power(&w.f, w.now, FW_POWER_ENABLE));
    run_for(0.5);
    CHECK(w.f.state == FW_ON && w.f.qok_mask == FW_ALL_LEGS);
}

static int frames(int from, int leg, int code, int sub) {
    int n = 0;
    for (int k = from; k < w.n; k++)
        if (w.fr[k].id == leg + 1 && w.fr[k].d[0] == code && (sub < 0 || w.fr[k].d[1] == sub)) n++;
    return n;
}

static int first_frame(int from, int leg) { /* index of the first frame to `leg` since `from`, -1 none */
    for (int k = from; k < w.n; k++)
        if (w.fr[k].id == leg + 1) return k;
    return -1;
}

static void trip_on(int leg) { /* the drive stalls: tripped, enable gone; the core faults within the read rotation */
    b.d[leg].tripped = true;
    b.d[leg].enabled = false;
    for (double end = w.now + 1.0; w.now < end && w.f.state == FW_ON;) run_for(0.01);
    CHECK(w.f.state == FW_FAULT && strstr(w.f.fault, "stall trip") != NULL);
}

static void reenabled(int leg) { /* the 0x3D took: the drive is enabled again, untripped */
    b.d[leg].tripped = false;
    b.d[leg].enabled = true;
}

static fw_status_t status(void) {
    fw_status_t s;
    fw_status(&w.f, w.now, &s);
    return s;
}

enum { R_NONE, R_REENABLE, R_NEVER, R_MUTE, R_NOPOS, R_SECOND_TRIP };
enum { F_TRIP, F_SECOND, F_NONE, F_OFF_CLEAN };

typedef struct {
    const char *name;
    int leg;          /* the tripped leg the Clear is about */
    int off_leg;      /* another leg already off before (drives_running: clear_to off), -1 none */
    int from;         /* F_TRIP: a stall-trip fault; F_SECOND: that plus a second, non-trip fault; F_NONE: off, no fault */
    int script;       /* what the tripped leg does after its 0x3D */
    int second_leg;   /* R_SECOND_TRIP: the leg that trips mid-clear (the relapse) */
    bool answer;      /* Clear's answer */
    const char *err;  /* in the refusal, NULL: no check */
    int end_state;    /* STATUS state after */
    int end_drive;    /* STATUS drive of `leg` after */
    bool clearable;   /* STATUS clearable after */
    const char *fault; /* in the fault text after, NULL: no check */
    int wire92;       /* 0x92 frames to `leg` since the Clear */
    int wire_f3off;   /* F3 0 frames to `leg` since the Clear */
    int wire_f3on;    /* F3 1 frames to `leg` since the Clear */
} row_t;

/* run the row's script from the Clear to past its judgement (FW_CLEAR_WAIT, plus FW_CHECK_FOR when a leg
 * never answers fresh: 2.6 s is past both, and past the F3 0 check of a clear to off) */
static void run_clear(const row_t *r, double t0) {
    if (r->script == R_MUTE) { run_for(0.05); b.d[r->leg].mute = true; }
    if (r->script == R_NOPOS) { run_for(0.05); reenabled(r->leg); b.d[r->leg].hold31 = true; }
    if (r->script == R_SECOND_TRIP) { /* the second trip lands inside the clear's wait, and is read there */
        run_for(0.3);
        char s[20];
        snprintf(s, sizeof s, "leg %d: stall trip", r->second_leg);
        if (r->from == F_NONE) { /* in off its 0x3E is not asked: the trip lands as the read would say it */
            b.d[r->second_leg].tripped = true;
            b.d[r->second_leg].enabled = false;
            w.f.leg[r->second_leg].drive = DV_TRIPPED;
            fw_fail(&w.f, "leg 1: stall trip (0x9D)", true);
        } else {
            b.d[r->second_leg].tripped = true;
            b.d[r->second_leg].enabled = false;
            for (double end = t0 + 1.2; w.now < end && strstr(w.f.fault, s) == NULL;) run_for(0.01);
        }
        CHECK(strstr(w.f.fault, s) != NULL);
    }
    if (r->script == R_REENABLE || r->script == R_SECOND_TRIP) {
        run_for(t0 + FW_REENABLE - w.now);
        reenabled(r->leg);
    }
    while (w.now < t0 + 2.6) run_for(0.01);
    if (r->script == R_MUTE) b.d[r->leg].mute = false;
    if (r->script == R_NOPOS) b.d[r->leg].hold31 = false;
}

static void one_row(const row_t *r) {
    on_machine();
    if (r->off_leg >= 0) { /* already off before the fault: its drive disabled, the read and the core say so */
        b.d[r->off_leg].enabled = false;
        w.f.leg[r->off_leg].enabled = false;
        w.f.leg[r->off_leg].drive = DV_OFF;
    }
    if (r->from == F_OFF_CLEAN) {
        CHECK(fw_power(&w.f, w.now, FW_POWER_RELEASE));
        run_for(0.4);
        CHECK(w.f.state == FW_OFF);
    } else if (r->from == F_NONE) {
        CHECK(fw_power(&w.f, w.now, FW_POWER_RELEASE));
        run_for(0.4);
        CHECK(w.f.state == FW_OFF);
        b.d[r->leg].tripped = true;
        b.d[r->leg].enabled = false;
        w.f.leg[r->leg].drive = DV_TRIPPED; /* the before-state: tripped in off, shown on STATUS, no fault */
        CHECK(status().drive[r->leg] == DV_TRIPPED && w.f.state == FW_OFF);
    } else {
        trip_on(r->leg);
        if (r->from == F_SECOND) fw_fail(&w.f, "a second fault, not a trip", false);
    }
    int at = w.n;
    double t0 = w.now;
    bool ans = fw_power(&w.f, w.now, FW_POWER_CLEAR);
    if (ans != r->answer) printf("row %s: clear answer %d, want %d (err: %s)\n", r->name, ans, r->answer, w.f.err);
    CHECK(ans == r->answer);
    if (r->err) CHECK(strstr(w.f.err, r->err) != NULL);
    if (!r->answer) { /* a refusal sends nothing, changes nothing */
        CHECK(frames(at, r->leg, 0x3D, -1) == 0 && w.f.state == r->end_state);
        return;
    }
    CHECK(w.f.state == FW_CLEARING);
    run_clear(r, t0);
    int first = first_frame(at, r->leg); /* the 0x3D is the first frame to the tripped leg, and the only one inside its quiet time */
    CHECK(first >= at && w.fr[first].d[0] == 0x3D);
    for (int i = 0; i < FW_N; i++)
        if (i != r->leg) CHECK(frames(at, i, 0x3D, -1) == 0);
    for (int k = first + 1; first >= at && k < w.n; k++)
        if (w.fr[k].id == r->leg + 1 && w.t[k] < t0 + FW_CLEAR_QUIET) { CHECK(false); break; }
    fw_status_t s = status();
    if (s.state != r->end_state || s.drive[r->leg] != r->end_drive) printf("row %s: state %d drive %d, want %d/%d (fault: %s)\n", r->name, s.state, s.drive[r->leg], r->end_state, r->end_drive, s.fault);
    CHECK(s.state == r->end_state && s.drive[r->leg] == r->end_drive);
    CHECK(s.clearable == r->clearable);
    CHECK(!s.has_fault == (r->end_state != FW_FAULT));
    if (r->fault) CHECK(strstr(s.fault, r->fault) != NULL);
    CHECK(frames(at, r->leg, 0x92, -1) == r->wire92);
    CHECK(frames(at, r->leg, 0xF3, 0) == r->wire_f3off);
    CHECK(frames(at, r->leg, 0xF3, 1) == r->wire_f3on);
    if (r->wire92) { /* in order: 0x3D, then the resync's 0x92, then the F5 that holds at the zero */
        int z = -1;
        for (int k = at; k < w.n; k++)
            if (w.fr[k].id == r->leg + 1 && w.fr[k].d[0] == 0x92) { z = k; break; }
        CHECK(z > first);
        int held = 0;
        for (int k = z + 1; k < w.n; k++)
            if (w.fr[k].id == r->leg + 1 && w.fr[k].d[0] == 0xF5) held++;
        CHECK(held > 0);
    }
}

static const row_t ROWS[] = {
    /* the stall-trip fault, cleared to stopped: resynced (0x92, then F5 at the zero), proven later */
    {"trip cleared to stopped", 4, -1, F_TRIP, R_REENABLE, -1, true, NULL, FW_STOPPED, DV_ON, false, NULL, 1, 0, 0},
    /* a fault that is not only stall trips: Clear refused by name, nothing sent */
    {"non-trip fault refused", 4, -1, F_SECOND, R_NONE, -1, false, "not only stall trips", FW_FAULT, DV_TRIPPED, false, NULL, 0, 0, 0},
    /* from off: the leg re-enabled by the 0x3D is disabled again (F3 0), the machine off */
    {"off cleared to off", 4, -1, F_NONE, R_REENABLE, -1, true, NULL, FW_OFF, DV_OFF, false, NULL, 0, 1, 0},
    /* a leg already off: the clear ends off, though the others run (drives_running) */
    {"a leg off ends off", 4, 2, F_TRIP, R_REENABLE, -1, true, NULL, FW_OFF, DV_OFF, false, NULL, 0, 1, 0},
    /* the leg never re-enables: fault again, still tripped, not clearable a second time */
    {"never re-enabled", 4, -1, F_TRIP, R_NEVER, -1, true, NULL, FW_FAULT, DV_TRIPPED, false, "did not re-enable after 0x3D", 0, 0, 0},
    /* silent since the 0x3D: not judged on the old read, left off, no zero on it */
    {"silent since 0x3D", 4, -1, F_TRIP, R_MUTE, -1, true, NULL, FW_FAULT, DV_OFF, false, "no 0x3A after 0x3D", 0, 0, 0},
    /* re-enabled but its position never comes fresh: not zeroed on the old read */
    {"no fresh position", 4, -1, F_TRIP, R_NOPOS, -1, true, NULL, FW_FAULT, DV_OFF, false, "no fresh position after 0x3D", 0, 0, 0},
    /* a second trip inside the clear (the relapse): the clear ends in fault though its leg resynced */
    {"second trip in the clear", 4, -1, F_TRIP, R_SECOND_TRIP, 1, true, NULL, FW_FAULT, DV_ON, true, "leg 1: stall trip", 1, 0, 0},
    /* from off, a second trip inside the clear: still only trips, so Clear is offered again */
    {"off, second trip in clear", 4, -1, F_NONE, R_SECOND_TRIP, 1, true, NULL, FW_FAULT, DV_OFF, true, "leg 1: stall trip", 0, 1, 0},
    /* nothing tripped: Clear refused, the fault stands */
    {"nothing tripped, off", 4, -1, F_OFF_CLEAN, R_NONE, -1, false, "no drive is tripped", FW_OFF, DV_OFF, false, NULL, 0, 0, 0},
};

static void the_clear_table(void) {
    for (unsigned i = 0; i < sizeof ROWS / sizeof ROWS[0]; i++) one_row(&ROWS[i]);
}

/* a second Clear while clearing is refused (no state takes it), and the first still ends stopped */
static void a_clear_while_clearing_is_refused(void) {
    on_machine();
    trip_on(4);
    CHECK(fw_power(&w.f, w.now, FW_POWER_CLEAR));
    CHECK(!fw_power(&w.f, w.now, FW_POWER_CLEAR) && strstr(w.f.err, "not while clearing") != NULL);
    run_for(FW_REENABLE - 0.2);
    reenabled(4);
    run_for(1.2);
    CHECK(status().state == FW_STOPPED && status().drive[4] == DV_ON);
}

#define RUN(f) do { f(); CHECK(w.n < UW_MAX); } while (0)

void ut_clear(void) {
    RUN(the_clear_table);
    RUN(a_clear_while_clearing_is_refused);
}
#else
UT_NOT_RUN(ut_clear, "six legs (the Stewart's numbers)")
#endif
