/* A drive answers a request 0.15-2.2 ms later (servo42d-model §1) and its reply carries the request's CAN ID: a frame of ours
 * to it that reaches the wire in the same bit time as the reply is not arbitrated but a bit error, both retried in step, the
 * reply lost (bench 2026-11-25: ~1.6 ms of error frames, reads silent 150-230 ms, an F3 0 not taken, then a fault).
 * So the hardened core sends nothing to a drive while its reply may still be on its way (fw_reply_hazard): F5s and control
 * frames wait in the control queue, a Stop does not. The unhardened core is the Python model's, which has no such wait. */
#include <stdio.h>
#include <string.h>

#include "fw_canbits.h"
#include "ut.h"
#include "ut_drive.h"

static uw w;

static void start(bool hardened, int leg, double asked_ago) {
    uw_init_cfg(&w, hardened);
    uw_identity_cal(&w);
    w.now = 1.0;
    w.f.now = w.now;
    w.f.leg[leg].drive = DV_ON;
    w.f.leg[leg].target = 0.0;
    w.f.leg[leg].asked = isnan(asked_ago) ? NAN : w.now - asked_ago;
}

static void an_f5_waits_for_the_reply_then_goes(void) {
    start(true, 2, 0.8e-3); /* the bench's case: an F5 0.8 ms behind its read */
    fw_stream(&w.f, 2, w.now);
    CHECK(w.n == 0 && w.f.nctl == 1 && w.f.f5_deferred == 1);
    fw_ctl_flush(&w.f);
    CHECK(w.n == 0 && w.f.nctl == 1); /* (the reply is still due) */
    w.f.leg[2].asked = NAN; /* it came */
    fw_ctl_flush(&w.f);
    CHECK(w.n == 1 && w.f.nctl == 0 && w.fr[0].id == 3 && w.fr[0].d[0] == 0xF5);
}

static void a_reply_that_never_comes_holds_it_back_no_longer_than_it_can_be_on_its_way(void) {
    start(true, 5, 0.1e-3);
    fw_stream(&w.f, 5, w.now);
    CHECK(w.n == 0 && w.f.nctl == 1);
    w.now += FW_REPLY_PENDING;
    w.f.now = w.now;
    fw_ctl_flush(&w.f);
    CHECK(w.n == 1 && w.f.nctl == 0 && w.fr[0].id == 6);
}

static void other_drives_and_idle_drives_are_not_held(void) {
    start(true, 2, 0.8e-3);
    w.f.leg[4].drive = DV_ON;
    w.f.leg[4].target = 0.0;
    fw_stream(&w.f, 4, w.now); /* another drive: another ID */
    CHECK(w.n == 1 && w.f.nctl == 0);
    start(true, 2, NAN); /* no request out */
    fw_stream(&w.f, 2, w.now);
    CHECK(w.n == 1 && w.f.nctl == 0);
    start(true, 2, FW_REPLY_PENDING * 1.01); /* past the latest it can be on its way */
    fw_stream(&w.f, 2, w.now);
    CHECK(w.n == 1 && w.f.nctl == 0);
}

static void a_state_changes_f5_waits_too_in_order_with_the_control_frames(void) {
    start(true, 1, 0.3e-3);
    fw_f5_all(&w.f); /* Release: the F5 where each stands, then F3 0 */
    CHECK(fw_ctl_leg_waiting(&w.f, 1) && w.f.nctl == 1);
    fw_send_ctl(&w.f, 1, 0xF3, false);
    CHECK(w.f.nctl == 2); /* behind it: order is kept */
    w.f.leg[1].asked = NAN;
    fw_ctl_flush(&w.f);
    CHECK(w.f.nctl == 0 && w.fr[w.n - 2].d[0] == 0xF5 && w.fr[w.n - 1].d[0] == 0xF3 && w.fr[w.n - 1].id == 2);
}

/* the port re-arms its timer for fw_next_wake after every event: a wake at or before `now` is a timer interrupt again at once, and a core
 * that keeps one back-to-back starves the main loop (the watchdog, 2026-11-25: the 0x92 of an Enable holds every F5 for 40 ms, they wait
 * in the control queue, and the wake the queue gave was always already due). After a run it must lie ahead of it */
static void after_a_run_the_next_wake_lies_ahead(void) {
    static ubus b;
    memset(&b, 0, sizeof b);
    uw_init_cfg(&w, true);
    uw_identity_cal(&w);
    ud_run(&w, &b, 0.6);
    CHECK(w.f.state == FW_OFF && fw_power(&w.f, w.now, FW_POWER_ENABLE));
    int on_events = 0;
    double on_at = NAN;
    for (int guard = 0; guard < 200000 && (isnan(on_at) || w.now < on_at + 0.06); guard++) { /* event-driven as the port is: the timer is armed for the next wake, an event costs the CPU 20 us */
        double nw = fw_next_wake(&w.f);
        if (nw > w.now) w.now = nw;
        fw_run(&w.f, w.now);
        while (b.done < w.n) ud_serve(&w, &b, &w.fr[b.done++]);
        w.now += 20e-6;
        if (w.f.state == FW_ON && isnan(on_at)) on_at = w.now;
        if (!isnan(on_at)) on_events++;
    }
    CHECK(w.f.state == FW_ON);
    CHECK(on_events < (FW_FLAG_EVERY ? 450 : 200)); /* 60 ms of 800 Hz timer + slots is ~100; with the reads on a beat the drives lock within it and each slot of the six is an event (6 x 60) */
}

/* a Release: F3 0 to all legs; leg 0 has a request out so its F3 0 waits, and leg 2's waits behind it (per-bus order). A read of leg 2 asked
 * in that time would be answered from before its F3 0, and the release check would call it "still running" (bench 2026-11-25, fz15 cycle 20) */
static void a_read_is_not_asked_of_a_drive_whose_control_frame_still_waits(void) {
    start(true, 0, 0.3e-3);
    for (int i = 0; i < FW_N; i++) w.f.leg[i].drive = DV_ON;
    for (int i = 0; i < FW_N; i++) fw_send_ctl(&w.f, i, 0xF3, false);
    CHECK(fw_ctl_leg_waiting(&w.f, 0) && fw_ctl_leg_waiting(&w.f, 2) && !fw_ctl_leg_waiting(&w.f, 3));
    int n = w.n;
    CHECK(!fw_request(&w.f, 2, RQ_EN) && w.n == n); /* leg 2 itself has no request out: only its queued F3 0 holds the read back */
    w.f.leg[0].asked = NAN;
    fw_ctl_flush(&w.f);
    CHECK(!fw_ctl_leg_waiting(&w.f, 2)); /* its F3 0 went, in order */
    CHECK(!fw_request(&w.f, 2, RQ_EN)); /* and its reply is due: no read yet (fw_reply_hazard) */
    w.now += FW_REPLY_PENDING * 1.01;
    w.f.now = w.now;
    CHECK(fw_request(&w.f, 2, RQ_EN)); /* after that */
}

/* 0x92 is answered after the drive's flash write: 13.8-33.7 ms (26 bench measurements); a frame of ours in that bit time is a collision too */
static void a_zero_commands_late_reply_is_waited_for_by_its_drives_f5_and_reads(void) {
    start(true, 2, NAN);
    fw_send_ctl(&w.f, 2, 0x92, false);
    CHECK(w.n == 1 && w.fr[0].d[0] == 0x92);
    fw_stream(&w.f, 2, w.now);
    CHECK(w.n == 1 && w.f.nctl == 1); /* the F5 after it waits */
    CHECK(!fw_request(&w.f, 2, RQ_POS) && w.n == 1); /* and no read is asked */
    w.now += 30e-3;
    w.f.now = w.now;
    fw_ctl_flush(&w.f);
    CHECK(w.n == 1 && w.f.nctl == 1); /* (30 ms on, no reply yet: 40 ms is the longest) */
    uint8_t p[2] = {0x92, 1};
    fw_frame r;
    can42d_make(&r, 3, p, 2);
    fw_can_rx(&w.f, w.now, 2, r.d, r.dlc, w.now);
    fw_ctl_flush(&w.f);
    CHECK(w.n == 2 && w.f.nctl == 0 && w.fr[1].d[0] == 0xF5);
    CHECK(fw_request(&w.f, 2, RQ_POS) && w.n == 3);
    start(true, 4, NAN);
    fw_send_ctl(&w.f, 4, 0x92, false);
    w.now += FW_ZERO_REPLY * 1.01; /* it never comes */
    w.f.now = w.now;
    CHECK(fw_request(&w.f, 4, RQ_POS));
}

static void a_stop_does_not_wait(void) {
    start(true, 3, 0.3e-3);
    fw_send_ctl(&w.f, 3, 0xF7, false);
    CHECK(w.n == 1 && w.f.nctl == 0 && w.fr[0].d[0] == 0xF7);
}

static void the_unhardened_core_is_the_pythons_it_does_not_wait(void) {
    start(false, 2, 0.3e-3);
    fw_stream(&w.f, 2, w.now);
    CHECK(w.n == 1 && w.f.nctl == 0 && w.f.f5_deferred == 0);
}

/* a frame's wire time is its exact stuffed length (fw_can_bits), ours and the drives' alike: a flat 10 % is off by up to ~20 us
 * with the payload, the tick lock's whole tolerance (the delivery sweep, 2026-12-02: drives locked 72-85 % of the time, ripple 3x) */
static void a_reply_is_timed_by_its_exact_bits_and_one_behind_our_frame_is_seen_to_have_waited(void) {
    start(false, 0, NAN);
    fw_bus *b = &w.f.bus[fw_bus_of(&w.f, 0)];
    fw_frame f5 = {.id = 1, .dlc = 8}; /* zeros: a stuff bit every fifth, 128 bits against the flat 122.1 */
    double end = w.f.now + (double)fw_can_bits(1, 8, f5.d) / FW_CAN_RATE; /* where it left the wire */
    CHECK(fw_tx(&w.f, 0, &f5) && b->free == end);
    uint8_t p[7] = {0x31, 0, 0, 0, 0, 0x12, 0x34};
    fw_frame r;
    can42d_make(&r, 1, p, 7);
    double rb = (double)fw_can_bits(1, r.dlc, r.d) / FW_CAN_RATE;
    uint32_t v0 = w.f.leg[0].tick.v; /* (a sample changes it; a waited reply only confirms a lock, and there is none) */
    fw_can_rx(&w.f, w.now, 0, r.d, r.dlc, end + rb); /* it began where ours ended: it waited, its tick not a sample */
    CHECK(w.f.leg[0].tick.v == v0);
    double t1 = end + 1e-3;
    fw_can_rx(&w.f, w.now, 0, r.d, r.dlc, t1 + rb); /* on an idle wire: a sample, its first bit where it began */
    int last = (b->span_h + b->span_len - 1) % FW_WIRES;
    CHECK(w.f.leg[0].tick.v == v0 + 1 && fabs(b->span_s[last] - t1) < 1e-12);
}

/* the port reports our frame done 3 us after the predicted end (the SOF lags the core's prediction on the board): the span takes the
 * reported end, so a reply that began at that end waited for our frame and is not a sample */
static void a_frame_reported_late_is_where_a_reply_that_waited_for_it_begins(void) {
    start(false, 0, NAN);
    fw_bus *b = &w.f.bus[fw_bus_of(&w.f, 0)];
    fw_frame f5 = {.id = 1, .dlc = 8};
    double end = w.f.now + (double)fw_can_bits(1, 8, f5.d) / FW_CAN_RATE;
    CHECK(fw_tx(&w.f, 0, &f5) && b->free == end);
    double real = end + 3e-6;
    fw_tx_done(&w.f, fw_bus_of(&w.f, 0), real);
    int last = (b->span_h + b->span_len - 1) % FW_WIRES;
    CHECK(fabs(b->span_e[last] - real) < 1e-12 && fabs(b->span_s[last] - (real - (end - w.f.now))) < 1e-12);
    uint8_t p[7] = {0x31, 0, 0, 0, 0, 0x12, 0x34};
    fw_frame r;
    can42d_make(&r, 1, p, 7);
    double rb = (double)fw_can_bits(1, r.dlc, r.d) / FW_CAN_RATE;
    uint32_t v0 = w.f.leg[0].tick.v;
    fw_can_rx(&w.f, w.now, 0, r.d, r.dlc, real + rb); /* its first bit where ours really ended: it waited */
    CHECK(w.f.leg[0].tick.v == v0);
}

/* a drive's reply that began one tick (100 ns) behind our frame's end waited for it too: the board's clock steps by whole ticks, and the
 * port's end and the reply's first bit need not agree to the nanosecond (a waited reply is not a sample: a sample would be off by the wait) */
static void a_reply_one_tick_behind_our_frame_end_waited_for_it(void) {
    start(false, 0, NAN);
    fw_bus *b = &w.f.bus[fw_bus_of(&w.f, 0)];
    fw_frame f5 = {.id = 1, .dlc = 8};
    double end = w.f.now + (double)fw_can_bits(1, 8, f5.d) / FW_CAN_RATE;
    CHECK(fw_tx(&w.f, 0, &f5) && b->free == end);
    uint8_t p[7] = {0x31, 0, 0, 0, 0, 0x12, 0x34};
    fw_frame r;
    can42d_make(&r, 1, p, 7);
    double rb = (double)fw_can_bits(1, r.dlc, r.d) / FW_CAN_RATE;
    uint32_t v0 = w.f.leg[0].tick.v;
    fw_can_rx(&w.f, w.now, 0, r.d, r.dlc, end + 1e-7 + rb); /* its first bit one tick after ours ended */
    CHECK(w.f.leg[0].tick.v == v0);
}

/* the port's TX-complete report of our frame keeps a busy mark that is later than the frame's end (a drive's reply the port was told of
 * already): the wire is busy until the later of the two, never the earlier */
static void a_busy_mark_later_than_our_frame_end_survives_its_tx_done(void) {
    start(false, 0, NAN);
    fw_bus *b = &w.f.bus[fw_bus_of(&w.f, 0)];
    fw_frame f5 = {.id = 1, .dlc = 8};
    double end = w.f.now + (double)fw_can_bits(1, 8, f5.d) / FW_CAN_RATE;
    CHECK(fw_tx(&w.f, 0, &f5) && b->free == end);
    double later = end + 1e-3;
    fw_bus_busy(&w.f, fw_bus_of(&w.f, 0), later);
    fw_tx_done(&w.f, fw_bus_of(&w.f, 0), end);
    CHECK(b->free == later);
}

/* a frame the port refuses (FIFO full, or the bus recovering from bus-off) is not on the wire: it books neither the wire's
 * busy time nor a span */
static void a_refused_frame_books_nothing(void) {
    start(false, 0, NAN);
    fw_bus *b = &w.f.bus[fw_bus_of(&w.f, 0)];
    fw_frame f5 = {.id = 1, .dlc = 8};
    CHECK(fw_tx(&w.f, 0, &f5));
    double free0 = b->free;
    int len0 = b->span_len, txq0 = b->txq;
    int64_t n0 = b->span_n;
    double s0[FW_WIRES], e0[FW_WIRES];
    memcpy(s0, b->span_s, sizeof s0);
    memcpy(e0, b->span_e, sizeof e0);
    w.refuse = true;
    CHECK(!fw_tx(&w.f, 0, &f5) && w.f.tx_refused == 1);
    w.refuse = false;
    CHECK(b->free == free0 && b->span_len == len0 && b->span_n == n0 && b->txq == txq0);
    CHECK(memcmp(s0, b->span_s, sizeof s0) == 0 && memcmp(e0, b->span_e, sizeof e0) == 0);
    fw_bus_off(&w.f, w.now, fw_bus_of(&w.f, 0)); /* the bus recovers: silent until quiet_until */
    free0 = b->free;
    len0 = b->span_len;
    n0 = b->span_n;
    CHECK(!fw_tx(&w.f, 0, &f5) && b->free == free0 && b->span_len == len0 && b->span_n == n0);
}

/* three frames queued: the port reports them done oldest first, and each report is its own frame's end; a cancelled frame (the
 * oldest, stuck) takes no report and the next report is the next frame's */
static void reports_come_back_to_their_frames_oldest_first(void) {
    start(false, 0, NAN);
    int bus = fw_bus_of(&w.f, 0);
    fw_bus *b = &w.f.bus[bus];
    fw_frame fr[3] = {{.id = 1, .dlc = 8}, {.id = 2, .dlc = 2, .d = {0x31}}, {.id = 3, .dlc = 8, .d = {0xF5, 0xFF, 0xFF}}};
    double dt[3];
    int64_t n0 = b->span_n;
    for (int k = 0; k < 3; k++) {
        dt[k] = (double)fw_can_bits(fr[k].id, fr[k].dlc, fr[k].d) / FW_CAN_RATE;
        CHECK(fw_tx(&w.f, 0, &fr[k]));
    }
    double end[3] = {w.now + 1e-3, w.now + 1.5e-3, w.now + 2.2e-3};
    for (int k = 0; k < 3; k++) fw_tx_done(&w.f, bus, end[k]);
    for (int k = 0; k < 3; k++) {
        int i = (b->span_h + (int)(n0 + k - (b->span_n - b->span_len))) % FW_WIRES;
        CHECK(fabs(b->span_e[i] - end[k]) < 1e-12 && fabs(b->span_s[i] - (end[k] - dt[k])) < 1e-12);
    }
    CHECK(b->txq == 0 && b->q_n == 0 && b->free == end[2]);
    n0 = b->span_n;
    for (int k = 0; k < 2; k++) CHECK(fw_tx(&w.f, 0, &fr[k]));
    fw_tx_cancelled(&w.f, w.now, bus); /* the first never went out */
    fw_tx_done(&w.f, bus, w.now + 4e-3);
    int i0 = (b->span_h + (int)(n0 - (b->span_n - b->span_len))) % FW_WIRES, i1 = (i0 + 1) % FW_WIRES;
    CHECK(fabs(b->span_e[i1] - (w.now + 4e-3)) < 1e-12 && fabs(b->span_e[i0] - (w.now + 4e-3)) > 1e-6);
}

/* more frames queued than the record holds (a port that does not report them): no report is taken for another frame's; the record
 * starts again once nothing is queued */
static void an_overflowed_record_corrects_nothing_until_the_queue_drains(void) {
    start(false, 0, NAN);
    int bus = fw_bus_of(&w.f, 0);
    fw_bus *b = &w.f.bus[bus];
    fw_frame f5 = {.id = 1, .dlc = 8};
    for (int k = 0; k < FW_TXQ_MAX + 2; k++) CHECK(fw_tx(&w.f, 0, &f5));
    CHECK(b->q_lost && b->txq == FW_TXQ_MAX + 2);
    double e[FW_WIRES];
    memcpy(e, b->span_e, sizeof e);
    fw_tx_done(&w.f, bus, w.now + 9e-3);
    CHECK(memcmp(e, b->span_e, sizeof e) == 0);
    for (int k = 1; k < FW_TXQ_MAX + 2; k++) fw_tx_done(&w.f, bus, w.now + 1e-2);
    CHECK(b->txq == 0 && !b->q_lost && b->q_n == 0);
    CHECK(fw_tx(&w.f, 0, &f5) && b->q_n == 1);
}

/* a read asked while its bus recovers from bus-off is not on the wire: it is not out, and no give-up follows */
static void a_read_refused_by_a_recovering_bus_is_not_out(void) {
    start(true, 0, NAN);
    fw_bus_off(&w.f, w.now, fw_bus_of(&w.f, 0));
    CHECK(!fw_request(&w.f, 0, RQ_POS) && isnan(w.f.leg[0].asked) && w.n == 0);
}

void ut_bus(void) {
    an_f5_waits_for_the_reply_then_goes();
    a_reply_that_never_comes_holds_it_back_no_longer_than_it_can_be_on_its_way();
    other_drives_and_idle_drives_are_not_held();
    a_state_changes_f5_waits_too_in_order_with_the_control_frames();
    after_a_run_the_next_wake_lies_ahead();
    a_read_is_not_asked_of_a_drive_whose_control_frame_still_waits();
    a_zero_commands_late_reply_is_waited_for_by_its_drives_f5_and_reads();
    a_stop_does_not_wait();
    the_unhardened_core_is_the_pythons_it_does_not_wait();
    a_reply_is_timed_by_its_exact_bits_and_one_behind_our_frame_is_seen_to_have_waited();
    a_frame_reported_late_is_where_a_reply_that_waited_for_it_begins();
    a_reply_one_tick_behind_our_frame_end_waited_for_it();
    a_busy_mark_later_than_our_frame_end_survives_its_tx_done();
    a_refused_frame_books_nothing();
    reports_come_back_to_their_frames_oldest_first();
    an_overflowed_record_corrects_nothing_until_the_queue_drains();
    a_read_refused_by_a_recovering_bus_is_not_out();
}
