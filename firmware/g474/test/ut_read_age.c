/* The scheduling contract of the position reads: while the machine is ON, no drive's position is older than FW_READ_MAX plus a slot's slack,
 * whatever the port does to its requests. The case that broke it (bench 2026-11-26, legs 2 and 5 stalled 70-240 ms, ~6 a 100 s): a drive not
 * locked reads on the timer's slot, every `every` ticks, always at the same phase of the F5 pattern, and that phase is where the port's TX
 * FIFO is full: refused each time, the next try a whole `every` later, refused again. The test refuses the port at exactly that phase. */
#include "fw_cfg.h"
#include "ut.h"
#if FW_N == 6
#include "ut.h"
#include "ut_drive.h"

static uw w;
static ubus b;

static void on_refused_at_the_slot_of_leg(int leg, double seconds, double *worst_age) {
    memset(&b, 0, sizeof b);
    for (int i = 0; i < FW_N; i++) b.d[i].pos = 12345 + 100 * i, b.d[i].frozen = true;
    uw_init(&w);
    uw_identity_cal(&w);
    ud_run(&w, &b, 0.6);
    CHECK(fw_power(&w.f, w.now, FW_POWER_ENABLE));
    ud_run(&w, &b, w.now + 0.08);
    CHECK(w.f.state == FW_ON);
    double warm = w.now + 0.3, end = w.now + seconds, qq[FW_N], tag = 10.0;
    for (int i = 0; i < FW_N; i++) qq[i] = 0.0;
    double next = w.now;
    *worst_age = 0.0;
    while (w.now < end) {
        if (w.now >= next) {
            fw_usb(&w.f, w.now, qq, tag, true);
            tag += 1.25e-3;
            next += 1.25e-3;
        }
        w.refuse = w.f.tim_k % w.f.every == w.f.slot0[leg]; /* the FIFO is full on this timer tick, as it was at that phase on the bench */
        ud_run(&w, &b, w.now + 1e-4);
        CHECK(w.f.state == FW_ON); /* (the whole run is judged: a fault midway would end the starvation the age is looked for in) */
        for (int i = 0; i < FW_N; i++) {
            double age = w.now - w.f.leg[i].t_read;
            if (w.now > warm && age > *worst_age) *worst_age = age; /* (in any state: a leg that faults at warm+0.1 s must not hide the starvation after it) */
        }
    }
}

static void a_slot_that_always_finds_the_fifo_full_does_not_starve_a_read(void) {
    for (int leg = 0; leg < FW_N; leg++) {
        double worst;
        on_refused_at_the_slot_of_leg(leg, 1.5, &worst);
        if (!(worst < FW_READ_MAX + 0.015)) fprintf(stderr, "leg %d worst age %.1f ms\n", leg, worst * 1e3);
        CHECK(worst < FW_READ_MAX + 0.015);
    }
}

/* the core run to `until`, serving the delayed leg's frames `delay` late (its replies then start that much later, and
 * fw_reply_tick takes the tick from a reply's start: its fit, hence its slot grid, shifts by the delay) */
static bool delayed_served[UW_MAX];

static void run_delayed(uw *w2, ubus *b2, double until, int delayed, double delay) {
    for (; w2->now < until; w2->now += 1e-4) {
        fw_run(&w2->f, w2->now);
        for (int k = b2->done; k < w2->n; k++) {
            if (delayed_served[k]) continue;
            if ((int)w2->fr[k].id - 1 == delayed && delay > 0 && w2->now < w2->t[k] + delay) continue;
            delayed_served[k] = true;
            ud_serve(w2, b2, &w2->fr[k]);
        }
        while (b2->done < w2->n && delayed_served[b2->done]) b2->done++;
    }
}

static void on_with_delayed_leg(int delayed, double delay) {
    memset(&b, 0, sizeof b);
    memset(delayed_served, 0, sizeof delayed_served);
    for (int i = 0; i < FW_N; i++) b.d[i].pos = 12345 + 100 * i, b.d[i].frozen = true;
    uw_init(&w);
    uw_identity_cal(&w);
    run_delayed(&w, &b, 0.6, delayed, delay);
    CHECK(fw_power(&w.f, w.now, FW_POWER_ENABLE));
    run_delayed(&w, &b, w.now + 0.08, delayed, delay);
    CHECK(w.f.state == FW_ON);
}

/* #1984: one leg muted while ON: its position read is overdue for FW_NO_REPLY at a time, so its slot asks again at every gap and is
 * refused (one is out). The healthy legs of its bus must still be read on their beat: read_at is written only for a request that went
 * out, so the silent leg never looks like it is reading. Swept over every silent leg and its slot-grid phase against its bus-mates':
 * on the bench each drive's tick is its own clock, so the relative phase drifts through every offset, and partner_read staggers a
 * read only when a refused stamp sits within FW_STAGGER_BEAT of its gap -- a phase the fit phases of undelayed scripted drives never
 * reach (their grids sit a tick apart, outside the stagger). Delaying the silent leg's replies shifts its grid through the offsets.
 * The bound is FW_READ_MAX itself (the contract in fw_cfg.h): a sound read is at most a beat (1/read_hz) and a slipped gap behind,
 * far inside it, as the sweep's worst shows. */
static void a_silent_leg_does_not_starve_its_bus(void) {
    for (int silent = 0; silent < FW_N; silent++) {
        for (int step = 0; step < 7; step++) {
            double delay = step * 0.15e-3;
            on_with_delayed_leg(silent, delay);
            double qq[FW_N] = {0}, tag = 10.0, next = w.now, worst = 0.0;
            double m0 = w.now + 0.25, m1 = m0 + 0.3, end = m1 + 0.05;
            while (w.now < end) {
                if (w.now >= next) {
                    fw_usb(&w.f, w.now, qq, tag, true);
                    tag += 1.25e-3;
                    next += 1.25e-3;
                }
                b.d[silent].mute = w.now >= m0 && w.now < m1;
                run_delayed(&w, &b, w.now + 1e-4, silent, w.now < m0 ? delay : 0.0);
                CHECK(w.f.state == FW_ON); /* (300 ms: the silent leg faults at the third give-up, ~450 ms out) */
                if (w.now >= m0 && w.now < m1)
                    for (int i = 0; i < FW_N; i++) {
                        double age;
                        if (i == silent || w.f.bus_of[i] != w.f.bus_of[silent]) continue;
                        age = w.now - w.f.leg[i].t_read;
                        if (age > worst) worst = age;
                    }
            }
            if (!(worst < FW_READ_MAX)) fprintf(stderr, "silent leg %d delay %.2f ms: worst bus-mate read age %.1f ms\n", silent, delay * 1e3, worst * 1e3);
            CHECK(worst < FW_READ_MAX);
        }
    }
}

/* #1984, the acquire writer: a leg not locked yet is read in its locked bus-mates' gaps (acquire in fw_slots.c). Muted while
 * still acquiring, its acquire reads find the port's FIFO full (refused here while its acquire is due) -- read_at must not move,
 * or its bus-mates look staggered by a read that never went out. The stamp itself is asserted (unchanged from before the mute):
 * with a leg acquiring, this harness's instant replies put its bus-mates on timer reads, so their ages measure the harness's
 * reply timing, not the stagger. The acquiring leg is kept unlocked by a stale tick held each step: mute alone faults it
 * (~450 ms) before its fit goes stale. */
static void a_muted_acquiring_leg_does_not_stagger_its_bus(void) {
    for (int bus = 0; bus < FW_NB; bus++) {
        int acq = bus * FW_PER_BUS;
        on_with_delayed_leg(acq, 0.0);
        CHECK(isfinite(w.f.leg[acq].slot_t));
        for (int i = 0; i < FW_N; i++)
            if (i != acq && w.f.bus_of[i] == bus) CHECK(isfinite(w.f.leg[i].slot_t)); /* locked carriers: their gaps carry the acquire reads */
        b.d[acq].mute = true;
        fw_leg *la = &w.f.leg[acq];
        double qq[FW_N] = {0}, tag = 10.0, next = w.now;
        double end = w.now + 0.3, read_at0 = la->read_at;
        int refused = 0;
        while (w.now < end) {
            if (w.now >= next) {
                fw_usb(&w.f, w.now, qq, tag, true);
                tag += 1.25e-3;
                next += 1.25e-3;
            }
            la->slot_t = la->send_at = INFINITY;
            la->tick.last = -INFINITY;
            bool due = la->acq_hold && isnan(la->asked) && w.now - la->acq_t >= w.f.acq_gap && w.now >= la->quiet;
            w.refuse = due; /* the FIFO is full while the acquiring leg's read is due in a partner's gap */
            double acq_t = la->acq_t;
            ud_run(&w, &b, w.now + 1e-4);
            if (due && la->acq_t != acq_t) refused++; /* acquire tried (acq_t set) and the request was refused */
            CHECK(w.f.state == FW_ON);
            CHECK(la->read_at == read_at0); /* no read of this leg went out in its gaps: nothing may stamp it now */
        }
        if (!(refused > 0)) fprintf(stderr, "bus %d: no refused acquire read (the case never fired)\n", bus);
        CHECK(refused > 0);
    }
}

void ut_read_age(void) {
    a_slot_that_always_finds_the_fifo_full_does_not_starve_a_read();
    a_silent_leg_does_not_starve_its_bus();
    a_muted_acquiring_leg_does_not_stagger_its_bus();
}
#else
UT_NOT_RUN(ut_read_age, "six legs (the Stewart's numbers)")
#endif
