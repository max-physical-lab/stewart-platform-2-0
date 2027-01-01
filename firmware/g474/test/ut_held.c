/* A drive the core holds (ON, STOPPED, FAULT, CLEARING, BOOTING, ENABLING) whose supply was cut restarts: it reads 0x3A = 0 and its 0x31 begins at 0 (R38). The core
 * forgets that leg's angle and faults, in every held state (fw_reads.c disabled). A stall trip also reads 0x3A = 0 (0x3E tells them apart):
 * that one is a trip, not a restart, and keeps the angle. An enable not yet seen (ENABLING) is no lost enable. */
#include "fw_cfg.h"
#include "ut.h"
#if FW_N == 6
#include <limits.h>
#include <math.h>
#include <string.h>

#include "ut.h"
#include "ut_drive.h"

static uw w;
static ubus b;

/* the drives run to `until`, the host alive meanwhile (a live core faults on a silent host: fw_run.c, 250 ms) */
static void run_for(double secs) { /* each 0.1 s the held drives' 0x3A is asked (fw_expect: the enable path's check; the cosim's gap flags ask it too) */
    for (double end = w.now + secs; w.now < end;) {
        w.f.usb_t = w.now;
        fw_expect(&w.f, 0x3F);
        ud_run(&w, &b, w.now + 0.1 < end ? w.now + 0.1 : end);
    }
}

static void booted_and_enabled(void) { /* the boot against drives that are off, then Enable: ON */
    memset(&b, 0, sizeof b);
    uw_init(&w);
    uw_identity_cal(&w);
    b.done = 0;
    ud_run(&w, &b, 1.0);
    CHECK(fw_power(&w.f, w.now, FW_POWER_ENABLE));
    run_for(0.5);
    CHECK(w.f.state == FW_ON && w.f.qok_mask == 63);
}

/* leg 3 is sent to 0.15 rad of crank, a smooth half-cosine inside FW_SLEW and FW_ACCEL_LIM (peak ~1,885 deg/s^2), so the held leg stands off 0 */
static void stand_off_zero(void) {
    double q[FW_N] = {0};
    for (int k = 0; k < 200; k++) {
        q[3] = k < 120 ? 0.075 * (1.0 - cos(M_PI * k / 120.0)) : 0.15;
        w.f.usb_t = w.now;
        fw_usb(&w.f, w.now, q, 10.0 + k * 1.25e-3, true);
        ud_run(&w, &b, w.now + 1.25e-3);
    }
    run_for(0.3);
}

static void power_cut(int leg) { /* the blip with a restart: its 0x31 at 0 (where the shaft stands), its enable gone; no reply meanwhile */
    b.d[leg].mute = true;
    run_for(0.2);
    b.d[leg].pos = 0;
    b.d[leg].tgt = 0;
    b.d[leg].enabled = false;
    b.d[leg].mute = false;
    run_for(0.4);
}

static void held_in_stopped_a_power_cut_forgets_the_angle_and_faults(void) {
    booted_and_enabled();
    stand_off_zero();
    CHECK(w.f.state == FW_ON && fabs(w.f.leg[3].q) > 0.05);
    CHECK(fw_power(&w.f, w.now, FW_POWER_STOP));
    run_for(0.2);
    CHECK(w.f.state == FW_STOPPED && w.f.qok_mask == 63);
    double before = w.f.leg[3].q; /* the angle the leg held when it went quiet */
    power_cut(3);
    CHECK(w.f.state == FW_FAULT && !(w.f.qok_mask >> 3 & 1) && strstr(w.f.fault, "leg 3: disabled (0x3A = 0) while held (stopped)") != NULL);
    CHECK(fabs(w.f.leg[3].q_ref - before) < 0.01); /* (kept: the reference of its reboot is the angle before the cut, not 0 and not the read after it) */
}

static void held_in_fault_a_power_cut_forgets_the_angle(void) {
    booted_and_enabled();
    fw_fail(&w.f, "test: a fault with the drives held", false);
    run_for(0.2);
    CHECK(w.f.state == FW_FAULT && w.f.qok_mask == 63);
    power_cut(1);
    CHECK(w.f.state == FW_FAULT && !(w.f.qok_mask >> 1 & 1) && strstr(w.f.fault, "leg 1: disabled (0x3A = 0) while held (fault)") != NULL);
}

static void on_a_power_cut_is_the_spec_words_and_forgets_the_angle(void) {
    booted_and_enabled();
    power_cut(4);
    CHECK(w.f.state == FW_FAULT && !(w.f.qok_mask >> 4 & 1) && strstr(w.f.fault, "leg 4: disabled (0x3A = 0) while on") != NULL);
}

static void a_stall_trip_shows_0x3a_0_and_is_a_trip_not_a_restart(void) {
    booted_and_enabled();
    b.d[2].tripped = true;
    b.d[2].enabled = false;
    run_for(0.4);
    CHECK(w.f.state == FW_FAULT && (w.f.qok_mask >> 2 & 1) && strstr(w.f.fault, "stall trip") != NULL);
}

static void an_enable_not_yet_seen_is_no_lost_enable(void) {
    memset(&b, 0, sizeof b);
    uw_init(&w);
    uw_identity_cal(&w);
    b.done = 0;
    ud_run(&w, &b, 1.0);
    b.d[0].skip_f3_on = 1000; /* the F3 1 does not take: its 0x3A stays 0 while ENABLING */
    CHECK(fw_power(&w.f, w.now, FW_POWER_ENABLE));
    run_for(0.05);
    fw_fail(&w.f, "test: a fault during the enable", false);
    run_for(0.2);
    CHECK(w.f.state == FW_FAULT && w.f.qok_mask == 63 && strstr(w.f.fault, "disabled (0x3A = 0)") == NULL);
}

/* #953 (user 2026-12-14: a problem that would fail the machine keeps it powered until it is fixed): every way into FAULT through the one owner (fw_fail) leaves every
 * drive enabled, with its F5 target at the pose it was measured in (not at the last command), and sends no F3 0 and no F7 by itself. kind: 0 the owner called
 * directly, 1 a non-finite TARGET, 2 a TARGET out of the envelope, 3 POWER inject (at rest). */
static void a_fault_keeps_every_drive_enabled_at_the_measured_pose(int kind) {
    booted_and_enabled();
    double q[FW_N] = {0};
    for (int k = 0; k < 40; k++) { /* leg 3 is commanded away: the command runs ahead of the measured pose */
        q[3] = 0.4;
        w.f.usb_t = w.now;
        fw_usb(&w.f, w.now, q, 10.0 + k * 1.25e-3, true);
        ud_run(&w, &b, w.now + 1.25e-3);
    }
    if (kind == 3) run_for(1.0); /* (inject is taken at rest: the plate comes to where the command is) */
    int at = w.n;
    if (kind == 0) {
        fw_fail(&w.f, "test: any fault", false);
    } else if (kind == 3) {
        CHECK(fw_power(&w.f, w.now, FW_POWER_INJECT));
        CHECK(strstr(w.f.fault, "injected") != NULL);
    } else {
        q[3] = kind == 1 ? NAN : 100.0;
        fw_usb(&w.f, w.now, q, 11.0, true);
    }
    run_for(0.5);
    CHECK(w.f.state == FW_FAULT);
    for (int i = 0; i < FW_N; i++) {
        CHECK(b.d[i].enabled); /* still enabled */
        CHECK(w.f.leg[i].target == fw_motor(&w.f, i, w.f.leg[i].q)); /* held where it is measured */
        for (int j = at; j < w.n; j++) CHECK(!(w.fr[j].id == i + 1 && (w.fr[j].d[0] == 0xF3 || w.fr[j].d[0] == 0xF7))); /* no F3 (release) and no F7 */
    }
    /* and the way on from the fault is an Enable that resumes where the plate stands: the drives never released, no F3 of either kind on the wire */
    CHECK(fw_power(&w.f, w.now, FW_POWER_ENABLE));
    CHECK(w.f.state == FW_ON && !w.f.has_fault);
    run_for(0.3);
    CHECK(w.f.state == FW_ON && !w.f.has_fault);
    for (int i = 0; i < FW_N; i++) {
        CHECK(b.d[i].enabled);
        for (int j = at; j < w.n; j++) CHECK(!(w.fr[j].id == i + 1 && (w.fr[j].d[0] == 0xF3 || w.fr[j].d[0] == 0xF7)));
    }
}

static void every_fault_keeps_the_drives_enabled_at_the_measured_pose(void) {
    for (int kind = 0; kind < 4; kind++) a_fault_keeps_every_drive_enabled_at_the_measured_pose(kind);
}

/* inject is a rehearsal, never a cause of harm: from on only, at rest only, refused with its reason (and nothing sent) otherwise */
static void inject_is_taken_from_on_at_rest_only(void) {
    memset(&b, 0, sizeof b);
    uw_init(&w);
    uw_identity_cal(&w);
    b.done = 0;
    ud_run(&w, &b, 1.0);
    CHECK(w.f.state == FW_OFF && !fw_power(&w.f, w.now, FW_POWER_INJECT) && strstr(w.f.err, "inject: not while off") != NULL);
    CHECK(fw_power(&w.f, w.now, FW_POWER_ENABLE));
    run_for(0.5);
    CHECK(w.f.state == FW_ON);
    double q[FW_N] = {0}, step = 0.25 * FW_SLEW(3) * 1.25e-3;
    for (int k = 0; k < 200; k++) { /* a leg sent away on a ramp: it is moving */
        q[3] = k * step;
        w.f.usb_t = w.now;
        fw_usb(&w.f, w.now, q, 10.0 + k * 1.25e-3, true);
        ud_run(&w, &b, w.now + 1.25e-3);
    }
    int at = w.n;
    CHECK(!fw_power(&w.f, w.now, FW_POWER_INJECT) && strstr(w.f.err, "inject: the platform is moving") != NULL);
    CHECK(w.f.state == FW_ON && w.n == at); /* nothing happened, nothing was sent */
    run_for(1.0);
    CHECK(fw_power(&w.f, w.now, FW_POWER_INJECT) && w.f.state == FW_FAULT);
    CHECK(!fw_power(&w.f, w.now, FW_POWER_INJECT) && strstr(w.f.err, "inject: not while fault") != NULL); /* (a fault is not injected twice) */
}

/* production scheduling while STOPPED: no fw_expect forcing 0x3A (run_for does): the timer reads alone must
 * carry the flags. A held drive that loses enable but still answers is a fault within the read schedule's
 * bound: per leg a timer read every 1/read_hz (10 ms at the default 100 Hz over the 1/800 s tick), the flags
 * one in six reads, so the enable is asked within 60 ms, the trip check one read after it: 0.15 s asserted. */
static void stopped_held_losing_enable_is_detected_by_the_timer_reads_alone(void) {
    booted_and_enabled();
    CHECK(fw_power(&w.f, w.now, FW_POWER_STOP));
    for (double end = w.now + 0.3, step = w.now + 0.01; w.now < end; step += 0.01) { /* held still, host alive, no check forcing */
        w.f.usb_t = w.now;
        ud_run(&w, &b, step < end ? step : end);
    }
    CHECK(w.f.state == FW_STOPPED && w.f.qok_mask == 63);
    int asked_before = b.d[2].sent[0x3A];
    double lost_at = w.now;
    b.d[2].enabled = false; /* the drive restarted: still answering, enable gone */
    while (w.f.state == FW_STOPPED && w.now - lost_at < 1.0) {
        w.f.usb_t = w.now;
        ud_run(&w, &b, w.now + 0.005);
    }
    CHECK(b.d[2].sent[0x3A] > asked_before); /* 0x3A was asked after the stop, by the reads alone */
    CHECK(w.f.state == FW_FAULT && !(w.f.qok_mask >> 2 & 1) && strstr(w.f.fault, "leg 2: disabled (0x3A = 0) while held (stopped)") != NULL);
    CHECK(w.now - lost_at <= 0.15);
}

/* production scheduling in a braked fault, the same bound as the STOPPED test above (a timer read a leg every
 * 10 ms, the flags one in six reads: the enable is asked within 60 ms, the trip check one read after it).
 * The fault is reached as production reaches it: a Stop leaves f->braked standing (fw_power.c), and the next
 * fault out of STOPPED keeps it (fw_fault.c fail) with every slot parked (fw_sends), so no locked gap carries
 * a flag here either. No fw_expect forcing 0x3A (run_for does): the timer reads alone must carry it. */
static void braked_fault_held_losing_enable_is_detected_by_the_timer_reads_alone(void) {
    booted_and_enabled();
    CHECK(fw_power(&w.f, w.now, FW_POWER_STOP));
    for (double end = w.now + 0.3, step = w.now + 0.01; w.now < end; step += 0.01) { /* held still, host alive, no check forcing */
        w.f.usb_t = w.now;
        ud_run(&w, &b, step < end ? step : end);
    }
    CHECK(w.f.state == FW_STOPPED && w.f.braked && w.f.qok_mask == 63);
    fw_fail(&w.f, "test: a fault while stopped-held", false); /* STOPPED && braked: the fault is braked, defer 0, no hold F5 */
    for (double end = w.now + 0.3, step = w.now + 0.01; w.now < end; step += 0.01) { /* held in the fault, host alive, no check forcing */
        w.f.usb_t = w.now;
        ud_run(&w, &b, step < end ? step : end);
    }
    CHECK(w.f.state == FW_FAULT && w.f.braked && w.f.qok_mask == 63);
    CHECK(!isfinite(w.f.leg[2].slot_t)); /* no slot sending: the timer reads alone carry the flags */
    int asked_before = b.d[2].sent[0x3A];
    double lost_at = w.now;
    b.d[2].enabled = false; /* the drive restarted: still answering, enable gone */
    while ((w.f.qok_mask >> 2 & 1) && w.now - lost_at < 1.0) {
        w.f.usb_t = w.now;
        ud_run(&w, &b, w.now + 0.005);
    }
    CHECK(b.d[2].sent[0x3A] > asked_before); /* 0x3A was asked in the braked fault, by the reads alone */
    CHECK(!(w.f.qok_mask >> 2 & 1) && strstr(w.f.fault, "leg 2: disabled (0x3A = 0) while held (fault)") != NULL);
    CHECK(w.now - lost_at <= 0.15);
}

/* production scheduling alone (no fw_expect): the timer reads, the host alive meanwhile */
static void timer_run(double secs) {
    for (double end = w.now + secs; w.now < end;) {
        w.f.usb_t = w.now;
        ud_run(&w, &b, w.now + 0.005 < end ? w.now + 0.005 : end);
    }
}

/* CLEARING (#1774): the tripped leg waits its 0x3D re-enable (FW_CLEAR_WAIT ≈ 1.40 s, slots parked);
 * a held DV_ON leg that loses its enable mid-clear is found by the timer reads within the same bound
 * as STOPPED (0x3A one read in six, the trip check one read after it: 0.15 s), not at the clear's end. */
static void clearing_held_losing_enable_is_detected_by_the_timer_reads_alone(void) {
    booted_and_enabled();
    b.d[0].tripped = true;
    b.d[0].enabled = false;
    run_for(0.4);
    CHECK(w.f.state == FW_FAULT && w.f.qok_mask == 63 && strstr(w.f.fault, "stall trip") != NULL);
    CHECK(fw_power(&w.f, w.now, FW_POWER_CLEAR));
    double clear_at = w.now;
    CHECK(w.f.state == FW_CLEARING && w.f.leg[0].drive == DV_CLEARING && w.f.leg[2].drive == DV_ON);
    timer_run(0.2);
    CHECK(w.f.state == FW_CLEARING && w.f.qok_mask == 63);
    int asked_before = b.d[2].sent[0x3A];
    double lost_at = w.now;
    b.d[2].enabled = false; /* the drive restarted: still answering, enable gone */
    while ((w.f.qok_mask >> 2 & 1) && w.now - lost_at < 1.0) {
        w.f.usb_t = w.now;
        ud_run(&w, &b, w.now + 0.005);
    }
    CHECK(b.d[2].sent[0x3A] > asked_before); /* 0x3A was asked in CLEARING, by the reads alone */
    CHECK(!(w.f.qok_mask >> 2 & 1) && w.f.leg[2].drive == DV_OFF && strstr(w.f.fault, "leg 2: disabled (0x3A = 0) while held (clearing)") != NULL);
    CHECK(w.now - lost_at <= 0.15);
    timer_run(clear_at + FW_CLEAR_WAIT + 0.3 - w.now); /* the relapse ends the clear in a fault, the tripped leg unresolved */
    CHECK(w.f.state == FW_FAULT && w.f.relapse && w.f.leg[2].drive == DV_OFF && w.f.leg[0].drive == DV_TRIPPED);
}

/* BOOTING with an adopted drive and a Stop standing (#1774): slots parked (fw_sends), so the timer
 * reads alone must carry the flags for the adopted leg, within the same 0.15 s bound. Leg 5 stays
 * mute so the boot is still under way; its no-reply fault needs three 150 ms give-ups, after the bound. */
static void booting_braked_adopted_losing_enable_is_detected_by_the_timer_reads_alone(void) {
    memset(&b, 0, sizeof b);
    for (int i = 0; i < FW_N; i++) b.d[i].pos = b.d[i].tgt = 12345 + 100 * i; /* (an enabled drive holds its own reference) */
    b.d[2].enabled = true;
    b.d[5].mute = true;
    uw_init(&w);
    uw_identity_cal(&w);
    b.done = 0;
    ud_run(&w, &b, 0.3);
    CHECK(w.f.state == FW_BOOTING && w.f.adopted_mask == 4 && w.f.leg[2].drive == DV_ON);
    CHECK(fw_power(&w.f, w.now, FW_POWER_STOP));
    CHECK(w.f.state == FW_BOOTING && w.f.braked);
    timer_run(0.1);
    CHECK(w.f.state == FW_BOOTING && !isfinite(w.f.leg[2].slot_t)); /* no slot sending: the timer reads alone carry the flags */
    int asked_before = b.d[2].sent[0x3A];
    double lost_at = w.now;
    b.d[2].enabled = false; /* the drive restarted: still answering, enable gone */
    while (w.f.leg[2].drive == DV_ON && w.now - lost_at < 1.0) {
        w.f.usb_t = w.now;
        ud_run(&w, &b, w.now + 0.005);
    }
    CHECK(b.d[2].sent[0x3A] > asked_before); /* 0x3A was asked while booting-braked, by the reads alone */
    CHECK(w.f.state == FW_FAULT && w.f.leg[2].drive == DV_OFF && strstr(w.f.fault, "leg 2: disabled (0x3A = 0) while held (booting)") != NULL);
    CHECK(w.now - lost_at <= 0.15);
}

/* BOOTING unbraked with an adopted drive (#1774 follow-up): the boot is still open (leg 5 mute), the
 * adopted leg is DV_ON on its slots, so its locked gaps carry the flags while it holds. Its enable cut
 * right after adoption (once its slot locks) is a lost enable within the 0.15 s bound, not only once
 * leg 5's no-reply fault ends the boot. Production scheduling alone (no fw_expect). */
static void booting_unbraked_adopted_losing_enable_is_detected_by_the_gap_flags(void) {
    memset(&b, 0, sizeof b);
    for (int i = 0; i < FW_N; i++) b.d[i].pos = b.d[i].tgt = 12345 + 100 * i; /* (an enabled drive holds its own reference) */
    b.d[2].enabled = true;
    b.d[5].mute = true;
    uw_init(&w);
    uw_identity_cal(&w);
    b.done = 0;
    while (w.now < 0.5 && !(w.f.leg[2].drive == DV_ON && isfinite(w.f.leg[2].slot_t))) ud_run(&w, &b, w.now + 0.001);
    CHECK(w.f.state == FW_BOOTING && !w.f.braked && w.f.adopted_mask == 4 && w.f.leg[2].drive == DV_ON); /* the boot is open: leg 5 has not answered */
    double lost_at = w.now;
    b.d[2].enabled = false; /* the drive restarted: still answering, enable gone */
    while (w.f.leg[2].drive == DV_ON && w.now - lost_at < 1.0) {
        w.f.usb_t = w.now;
        ud_run(&w, &b, w.now + 0.001);
    }
    CHECK(w.f.state == FW_FAULT && w.f.leg[2].drive == DV_OFF && strstr(w.f.fault, "leg 2: disabled (0x3A = 0) while held (booting)") != NULL);
    CHECK(w.now - lost_at <= 0.15);
}

/* The adopt window: B_ENQ read 0x3A = 1, so adopt() marks the enable seen before the leg turns DV_ON.
 * Cutting the enable in that window (before any post-adoption 0x3A read could mark it) is still a lost
 * enable, found by the braked timer rotation within 0.15 s. Deleting the mark in adopt() leaves
 * en_seen false forever here: every read after the cut says 0, so the loss is never judged. */
static void booting_braked_adopted_losing_enable_at_adoption_is_detected(void) {
    memset(&b, 0, sizeof b);
    for (int i = 0; i < FW_N; i++) b.d[i].pos = b.d[i].tgt = 12345 + 100 * i; /* (an enabled drive holds its own reference) */
    b.d[2].enabled = true;
    b.d[5].mute = true;
    uw_init(&w);
    uw_identity_cal(&w);
    b.done = 0;
    int asked_at_adopt = -1;
    while (w.now < 0.5 && asked_at_adopt < 0) {
        ud_run(&w, &b, w.now + 0.001);
        if (w.f.adopted_mask >> 2 & 1) asked_at_adopt = b.d[2].sent[0x3A];
    }
    CHECK(asked_at_adopt >= 0 && w.f.state == FW_BOOTING);
    CHECK(fw_power(&w.f, w.now, FW_POWER_STOP) && w.f.braked);
    while (w.now < 0.5 && w.f.leg[2].drive != DV_ON) ud_run(&w, &b, w.now + 0.001);
    CHECK(w.f.leg[2].drive == DV_ON && b.d[2].sent[0x3A] == asked_at_adopt); /* no post-adoption 0x3A yet: only adopt()'s mark can judge this loss */
    double lost_at = w.now;
    b.d[2].enabled = false; /* the drive restarted: still answering, enable gone */
    while (w.f.leg[2].drive == DV_ON && w.now - lost_at < 1.0) {
        w.f.usb_t = w.now;
        ud_run(&w, &b, w.now + 0.001);
    }
    CHECK(w.f.state == FW_FAULT && w.f.leg[2].drive == DV_OFF && strstr(w.f.fault, "leg 2: disabled (0x3A = 0) while held (booting)") != NULL);
    CHECK(w.now - lost_at <= 0.15);
}

/* ENABLING out of a follow fault re-enables only the faulting leg; the legs it does not touch go on
 * holding (fw_sends), enable seen long ago. One of those losing its enable mid-enable is a lost enable
 * within 0.15 s, not only once the machine is ON again. The faulting leg's first two F3 1 are lost
 * (skip_f3_on), stretching ENABLING by two FW_SETTLE retries so the bound is judged inside it. */
static void enabling_untouched_held_leg_losing_enable_is_detected(void) {
    booted_and_enabled();
    fw_fail_defer(&w.f, "test: a follow fault", 1);
    run_for(0.3); /* its diagnosis reads are in; every leg read fresh since */
    CHECK(w.f.state == FW_FAULT && w.f.follow_mask == 2 && !w.f.leg[1].hold_wait);
    for (double end = w.now + 3.0; !isfinite(w.f.leg[4].slot_t) && w.now < end; timer_run(0.05)) {
    } /* an unlocked leg gets position-only reads until it locks (as ON): wait for its slot, so its gaps carry the flags */
    CHECK(isfinite(w.f.leg[4].slot_t));
    b.d[1].skip_f3_on = 2;
    CHECK(fw_power(&w.f, w.now, FW_POWER_ENABLE) && w.f.state == FW_ENABLING && w.f.en_mask == 2);
    CHECK(w.f.leg[4].drive == DV_ON && w.f.leg[4].en_seen && isfinite(w.f.leg[4].slot_t)); /* held on its slot, untouched by this Enable */
    double enable_at = w.now;
    while (w.now - enable_at < 0.3 && !(w.f.leg[4].flag_pos >= FW_FLAG_EVERY && (w.f.leg[4].flag_alt & 1))) {
        w.f.usb_t = w.now;
        ud_run(&w, &b, w.now + 0.001);
    } /* cut it as its 0x3A flag comes due (odd flag_alt: the enable flag is next): the bound then judges the suspect/trip path, not the flag cadence ON already relies on */
    CHECK(w.f.state == FW_ENABLING && w.f.leg[4].flag_pos >= FW_FLAG_EVERY && (w.f.leg[4].flag_alt & 1));
    double lost_at = w.now;
    b.d[4].enabled = false; /* the drive restarted: still answering, enable gone */
    while (w.f.leg[4].drive == DV_ON && w.now - lost_at < 1.0) {
        w.f.usb_t = w.now;
        ud_run(&w, &b, w.now + 0.001);
    }
    CHECK(w.f.state == FW_FAULT && w.f.leg[4].drive == DV_OFF && strstr(w.f.fault, "leg 4: disabled (0x3A = 0) while held (enabling)") != NULL);
    CHECK(w.now - lost_at <= 0.15);
}

/* flag_pos counts position reads since the last flag read (fw_slots.c); on timer reads while held
 * nothing resets it, so it saturates instead of overflowing (~248 days at 100 Hz, #1774) */
static void flag_pos_saturates_while_held(void) {
    booted_and_enabled();
    CHECK(fw_power(&w.f, w.now, FW_POWER_STOP));
    timer_run(0.2);
    w.f.leg[2].flag_pos = INT_MAX;
    timer_run(0.3);
    CHECK(w.f.leg[2].flag_pos == INT_MAX);
}

/* flag_alt picks the next flag (0x3E/0x3A in turn): only its parity is used, so it toggles instead of
 * counting up unboundedly (at INT_MAX the old increment was signed-overflow UB). From the old edge the
 * alternation continues (odd: the enable flag first) and the value stays a parity. */
static void flag_alt_at_int_max_toggles_without_overflowing(void) {
    booted_and_enabled();
    for (double end = w.now + 3.0; !isfinite(w.f.leg[2].slot_t) && w.now < end; timer_run(0.05)) {
    } /* (an unlocked leg's gaps carry no flags: wait for its slot) */
    CHECK(isfinite(w.f.leg[2].slot_t) && w.f.state == FW_ON);
    int en0 = b.d[2].sent[0x3A], trip0 = b.d[2].sent[0x3E];
    w.f.leg[2].flag_alt = INT_MAX;
    timer_run(0.4);
    CHECK(b.d[2].sent[0x3A] > en0 && b.d[2].sent[0x3E] > trip0); /* both flags asked, in turn */
    CHECK(w.f.leg[2].flag_alt == 0 || w.f.leg[2].flag_alt == 1);
    CHECK(w.f.state == FW_ON);
}

void ut_held(void) {
    enabling_untouched_held_leg_losing_enable_is_detected();
    booting_unbraked_adopted_losing_enable_is_detected_by_the_gap_flags();
    booting_braked_adopted_losing_enable_at_adoption_is_detected();
    clearing_held_losing_enable_is_detected_by_the_timer_reads_alone();
    booting_braked_adopted_losing_enable_is_detected_by_the_timer_reads_alone();
    flag_pos_saturates_while_held();
    flag_alt_at_int_max_toggles_without_overflowing();
    braked_fault_held_losing_enable_is_detected_by_the_timer_reads_alone();
    stopped_held_losing_enable_is_detected_by_the_timer_reads_alone();
    inject_is_taken_from_on_at_rest_only();
    every_fault_keeps_the_drives_enabled_at_the_measured_pose();
    held_in_stopped_a_power_cut_forgets_the_angle_and_faults();
    held_in_fault_a_power_cut_forgets_the_angle();
    on_a_power_cut_is_the_spec_words_and_forgets_the_angle();
    a_stall_trip_shows_0x3a_0_and_is_a_trip_not_a_restart();
    an_enable_not_yet_seen_is_no_lost_enable();
}
#else
UT_NOT_RUN(ut_held, "six legs (the Stewart's numbers)")
#endif
