/* FDCAN bus-off and stuck-TX supervision (controller-g474 §4; lessons A2 L2, A3). Not in the Python model
 * (the simulated buses never fail, balance/can.py), so these are unit-tested in C only
 * (test/ut_buserr.c) and are a bench item (docs/hardware/controller-g474.md §8).
 * The port restarts a bus that went bus-off (M_CAN does not come back by itself: clear CCCR.INIT, wait
 * 129 x 11 recessive bits) and tells the core; the core keeps the bus silent a moment after, counts the
 * bus-offs, and faults the whole machine at BUS_OFF_MAX within BUS_OFF_WINDOW. */
#include <stdio.h>

#include "fw_core.h"

#define BUS_OFF_QUIET 0.050  /* s the bus stays silent after a recovery (lesson A2: the first version lacked it) */
#define BUS_OFF_RECOVER 0.003 /* s: 129 x 11 bits at 500 kbit/s is 2.8 ms */
#define BUS_OFF_MAX 3
#define BUS_OFF_WINDOW 10.0

void fw_bus_off(fw_t *f, double now, int bus) {
    fw_bus *b = &f->bus[bus];
    f->now = now;
    f->bus_fault_n++;
    b->quiet_until = now + BUS_OFF_RECOVER + BUS_OFF_QUIET;
    b->txq = 0; /* whatever was queued is gone with the controller's reset */
    b->free = b->quiet_until;
    for (int k = 0; k < BUS_OFF_MAX - 1; k++) b->bus_offs[k] = b->bus_offs[k + 1];
    b->bus_offs[BUS_OFF_MAX - 1] = (uint32_t)(now * 1e3);
    int recent = 0;
    for (int k = 0; k < BUS_OFF_MAX; k++)
        if (b->bus_offs[k] && now * 1e3 - b->bus_offs[k] <= BUS_OFF_WINDOW * 1e3) recent++;
    if (recent >= BUS_OFF_MAX) {
        char m[96];
        snprintf(m, sizeof m, "bus %d: bus-off %d\xc3\x97 in %.0f s (a 42D that went bus-off needs a power cycle)", bus + 1,
                 BUS_OFF_MAX, BUS_OFF_WINDOW);
        fw_fail(f, m, false, false);
    }
}

/* a frame stuck in the TX FIFO for 20 ms was cancelled (TXBCR): it is not coming */
void fw_tx_cancelled(fw_t *f, double now, int bus) {
    fw_bus *b = &f->bus[bus];
    f->now = now;
    if (b->txq > 0) b->txq--;
    if (b->txq == 0 && b->free > now) b->free = now;
}
