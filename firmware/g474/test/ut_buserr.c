/* Bus-off and a stuck TX frame (core/fw_buserr.c): the Python model's buses never fail, so this is C-only. */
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

void ut_buserr(void) {
    one_bus_off_quiets_the_bus_only();
    three_in_ten_seconds_fault_the_machine_slower_ones_do_not();
    a_cancelled_frame_frees_the_wire();
}
