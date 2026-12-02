/* Bus-off and a stuck TX frame (firmware/g474/core/fw_buserr.c): the Python model's buses never fail, so this is C-only. */
#include <string.h>

#include "ut.h"
#include "ut_world.h"

static uw w;

static void one_bus_off_quiets_the_bus_only(void) {
    uw_init(&w);
    fw_bus_off(&w.f, 1.0, 1);
    CHECK(w.f.bus[1].quiet_until > 1.05 && w.f.bus[1].quiet_until < 1.06); /* 3 ms recovery + 50 ms quiet */
    CHECK(w.f.bus[0].quiet_until <= 0.0 && w.f.state == FW_BOOTING && !w.f.has_fault);
    CHECK(w.f.bus[1].free == w.f.bus[1].quiet_until && w.f.bus[1].txq == 0);
}

static void three_in_ten_seconds_fault_the_machine_slower_ones_do_not(void) {
    uw_init(&w);
    fw_bus_off(&w.f, 1.0, 0);
    fw_bus_off(&w.f, 6.0, 0);
    fw_bus_off(&w.f, 12.0, 0); /* 1.0 is more than 10 s ago */
    CHECK(!w.f.has_fault);
    fw_bus_off(&w.f, 13.0, 0);
    CHECK(w.f.state == FW_FAULT && w.f.has_fault && strstr(w.f.fault, "bus 1: bus-off 3\xc3\x97 in 10 s") != NULL);
    uw_init(&w);
    fw_bus_off(&w.f, 1.0, 2);
    fw_bus_off(&w.f, 2.0, 1); /* other buses do not add up */
    fw_bus_off(&w.f, 3.0, 2);
    CHECK(!w.f.has_fault);
}

static void a_cancelled_frame_frees_the_wire(void) {
    uw_init(&w);
    w.f.bus[0].txq = 2;
    w.f.bus[0].free = 5.0;
    fw_tx_cancelled(&w.f, 1.0, 0);
    CHECK(w.f.bus[0].txq == 1 && w.f.bus[0].free == 5.0); /* one still queued: the wire is still its */
    fw_tx_cancelled(&w.f, 1.02, 0);
    CHECK(w.f.bus[0].txq == 0 && w.f.bus[0].free == 1.02);
    fw_tx_cancelled(&w.f, 1.04, 0);
    CHECK(w.f.bus[0].txq == 0); /* (nothing queued: stays zero) */
}

static void a_lost_stop_goes_again_a_lost_zero_is_a_fault_the_rest_is_checked_elsewhere(void) {
    fw_frame fr;
    uw_init(&w);
    uw_identity_cal(&w);
    w.f.state = FW_FAULT; /* (anything but booting: no boot frames in the way) */
    int n0 = w.n;
    can42d_cmd(&fr, 4, 0xF7); /* leg 3, bus 1 */
    fw_tx_lost(&w.f, 1.0, 1, &fr);
    CHECK(w.n == n0 + 1 && w.fr[n0].id == 4 && w.fr[n0].d[0] == 0xF7 && w.bus[n0] == 1 && !w.f.has_fault); /* sent again */
    can42d_f3(&fr, 4, true);
    fw_tx_lost(&w.f, 1.0, 1, &fr);
    CHECK(w.n == n0 + 1 && !w.f.has_fault); /* an F3 that did not arrive is the 0x3A check's to find */
    can42d_cmd(&fr, 4, 0x92);
    fw_tx_lost(&w.f, 1.0, 1, &fr);
    CHECK(w.f.has_fault && strstr(w.f.fault, "leg 3: 0x92 (zero) lost with bus 2") != NULL);
    can42d_cmd(&fr, 4, 0xF7);
    n0 = w.n;
    fw_tx_lost(&w.f, 1.0, 0, &fr); /* an address that is not on that bus: nothing to resend */
    CHECK(w.n == n0);
}

static void a_full_table_of_timed_steps_is_a_fault_not_a_step_forgotten(void) {
    uw_init(&w);
    w.f.state = FW_OFF;
    for (int i = 0; i < FW_DUE_MAX; i++) fw_at(&w.f, 1.0, TS_ENABLED, 0, NAN);
    CHECK(w.f.ndue == FW_DUE_MAX && !w.f.has_fault);
    fw_at(&w.f, 1.0, TS_ENABLED, 0, NAN);
    CHECK(w.f.state == FW_FAULT && strstr(w.f.fault, "the timed-step table is full") != NULL);
}

void ut_buserr(void) {
    a_lost_stop_goes_again_a_lost_zero_is_a_fault_the_rest_is_checked_elsewhere();
    a_full_table_of_timed_steps_is_a_fault_not_a_step_forgotten();
    one_bus_off_quiets_the_bus_only();
    three_in_ten_seconds_fault_the_machine_slower_ones_do_not();
    a_cancelled_frame_frees_the_wire();
}
