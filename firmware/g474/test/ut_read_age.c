/* The scheduling contract of the position reads: while the machine is ON, no drive's position is older than FW_READ_MAX plus a slot's slack,
 * whatever the port does to its requests. The case that broke it (bench 2026-11-26, legs 2 and 5 stalled 70-240 ms, ~6 a 100 s): a drive not
 * locked reads on the timer's slot, every `every` ticks, always at the same phase of the F5 pattern, and that phase is where the port's TX
 * FIFO is full: refused each time, the next try a whole `every` later, refused again. The test refuses the port at exactly that phase. */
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

/* #1984: one leg muted while ON: its position read is overdue for FW_NO_REPLY at a time, so its slot asks again at every gap and is
 * refused (one is out). The healthy legs of its bus must still be read on their beat: read_at is written only for a request that went
 * out, so the silent leg never looks like it is reading. Swept over every silent leg and the tick phases (mute starts 0.5 ms apart). */
static void a_silent_leg_does_not_starve_its_bus(void) {
    for (int silent = 0; silent < FW_N; silent++) {
        for (int phase = 0; phase < 12; phase++) {
            memset(&b, 0, sizeof b);
            for (int i = 0; i < FW_N; i++) b.d[i].pos = 12345 + 100 * i, b.d[i].frozen = true;
            uw_init(&w);
            uw_identity_cal(&w);
            ud_run(&w, &b, 0.6);
            CHECK(fw_power(&w.f, w.now, FW_POWER_ENABLE));
            ud_run(&w, &b, w.now + 0.08);
            CHECK(w.f.state == FW_ON);
            double qq[FW_N] = {0}, tag = 10.0, next = w.now, worst = 0.0;
            double m0 = w.now + 0.25 + phase * 0.5e-3, m1 = m0 + 0.3, end = m1 + 0.05;
            while (w.now < end) {
                if (w.now >= next) {
                    fw_usb(&w.f, w.now, qq, tag, true);
                    tag += 1.25e-3;
                    next += 1.25e-3;
                }
                b.d[silent].mute = w.now >= m0 && w.now < m1;
                ud_run(&w, &b, w.now + 1e-4);
                CHECK(w.f.state == FW_ON); /* (300 ms: the silent leg faults at the third give-up, ~450 ms out) */
                if (w.now >= m0 && w.now < m1)
                    for (int i = 0; i < FW_N; i++) {
                        double age;
                        if (i == silent || w.f.bus_of[i] != w.f.bus_of[silent]) continue;
                        age = w.now - w.f.leg[i].t_read;
                        if (age > worst) worst = age;
                    }
            }
            if (!(worst < FW_READ_MAX + 0.005)) fprintf(stderr, "silent leg %d phase %d: worst bus-mate read age %.1f ms\n", silent, phase, worst * 1e3);
            CHECK(worst < FW_READ_MAX + 0.005);
        }
    }
}

void ut_read_age(void) {
    a_slot_that_always_finds_the_fifo_full_does_not_starve_a_read();
    a_silent_leg_does_not_starve_its_bus();
}
