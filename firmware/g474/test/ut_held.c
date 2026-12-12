/* A drive the core holds (ON, STOPPED, FAULT) whose supply was cut restarts: it reads 0x3A = 0 and its 0x31 begins at 0 (R38). The core
 * forgets that leg's angle and faults, in every held state (fw_reads.c disabled). A stall trip also reads 0x3A = 0 (0x3E tells them apart):
 * that one is a trip, not a restart, and keeps the angle. An enable not yet seen (ENABLING) is no lost enable. */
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
    uw_init_cfg(&w, true);
    uw_identity_cal(&w);
    b.done = 0;
    ud_run(&w, &b, 1.0);
    CHECK(fw_power(&w.f, w.now, FW_POWER_ENABLE));
    run_for(0.5);
    CHECK(w.f.state == FW_ON && w.f.qok_mask == 63);
}

/* leg 3 is sent to 0.15 rad of crank, a ramp inside the slew (the others stay at 0: fw_usb takes all six), so the held leg stands off 0 */
static void stand_off_zero(void) {
    double q[FW_N] = {0}, step = 0.25 * FW_SLEW * 1.25e-3;
    for (int k = 0; k < 400; k++) {
        q[3] = fmin(0.15, k * step);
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
    fw_fail(&w.f, "test: a fault with the drives held", false, true);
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
    uw_init_cfg(&w, true);
    uw_identity_cal(&w);
    b.done = 0;
    ud_run(&w, &b, 1.0);
    b.d[0].skip_f3_on = 1000; /* the F3 1 does not take: its 0x3A stays 0 while ENABLING */
    CHECK(fw_power(&w.f, w.now, FW_POWER_ENABLE));
    run_for(0.05);
    fw_fail(&w.f, "test: a fault during the enable", false, true);
    run_for(0.2);
    CHECK(w.f.state == FW_FAULT && w.f.qok_mask == 63 && strstr(w.f.fault, "disabled (0x3A = 0)") == NULL);
}

void ut_held(void) {
    held_in_stopped_a_power_cut_forgets_the_angle_and_faults();
    held_in_fault_a_power_cut_forgets_the_angle();
    on_a_power_cut_is_the_spec_words_and_forgets_the_angle();
    a_stall_trip_shows_0x3a_0_and_is_a_trip_not_a_restart();
    an_enable_not_yet_seen_is_no_lost_enable();
}
