/* FDCAN bus-off and stuck-TX supervision (controller-g474 §4). Not in the Python model
 * (the simulated buses never fail, hw/can.py), so these are unit-tested in C only
 * (firmware/g474/test/ut_buserr.c) and are a bench item (docs/hardware/controller-g474.md §8).
 * The port restarts a bus that went bus-off (M_CAN does not come back by itself: clear CCCR.INIT, wait
 * 129 x 11 recessive bits) and tells the core; the core keeps the bus silent a moment after, counts the
 * bus-offs, and faults the whole machine at BUS_OFF_MAX within BUS_OFF_WINDOW. */
#include <stdio.h>

#include "fw_core.h"

#define BUS_OFF_QUIET 0.050  /* s the bus stays silent after a recovery (the first version lacked it) */
#define BUS_OFF_RECOVER 0.003 /* s: 129 x 11 bits at 500 kbit/s is 2.8 ms */
#define BUS_OFF_MAX 3
#define BUS_OFF_WINDOW 10.0

void fw_bus_off(fw_t *f, double now, int bus) {
    fw_bus *b = &f->bus[bus];
    f->now = now;
    f->bus_fault_n++;
    b->quiet_until = now + BUS_OFF_RECOVER + BUS_OFF_QUIET;
    b->txq = 0; /* whatever was queued is gone with the controller's reset */
    fw_txq_clear(b);
    b->free = b->quiet_until;
    FW_PROBE_FREE(bus, 0x106);
#if !FW_SUPPLY_SWITCH
    if (now < f->up_at + FW_BOOT_UP_S) return; /* the adapter's transceiver may come up seconds after power: not a fault */
#endif
    for (int k = 0; k < BUS_OFF_MAX - 1; k++) b->bus_offs[k] = b->bus_offs[k + 1];
    b->bus_offs[BUS_OFF_MAX - 1] = (uint32_t)(now * 1e3);
    int recent = 0;
    for (int k = 0; k < BUS_OFF_MAX; k++)
        if (b->bus_offs[k] && now * 1e3 - b->bus_offs[k] <= BUS_OFF_WINDOW * 1e3) recent++;
    if (recent >= BUS_OFF_MAX) {
        char m[96];
        snprintf(m, sizeof m, "bus %d: bus-off %d\xc3\x97 in %.0f s (a 42D that went bus-off needs a power cycle)", bus + 1,
                 BUS_OFF_MAX, BUS_OFF_WINDOW);
        fw_fail(f, m, false);
    }
}

/* a frame that was in the bus' TX FIFO when the controller was reset (bus-off) or its stuck frames cancelled, the port tells one
 * by one (before fw_bus_off / fw_tx_cancelled): nothing repeats a control frame, so an F7 goes again; an F3 or 0x3D that did not
 * arrive is caught by the 0x3A checks that follow every one; a 0x92 that did not arrive is not (the drive's zero and the
 * core's origin would differ by the pose, a jump at the next F5): that is a fault */
void fw_tx_lost(fw_t *f, double now, int bus, const fw_frame *fr) {
    f->now = now;
    int leg = fw_leg_of(f, bus, fr->id);
    if (leg < 0) return;
    if (fr->d[0] == 0xF7) {
        fw_send_ctl(f, leg, 0xF7, false);
    } else if (fr->d[0] == 0x92) {
        char m[96];
        snprintf(m, sizeof m, "leg %d: 0x92 (zero) lost with bus %d: its origin is not the drive's", leg, bus + 1);
        fw_fail(f, m, false);
    }
}

/* a frame stuck in the TX FIFO for 20 ms was cancelled (TXBCR): it is not coming */
void fw_tx_cancelled(fw_t *f, double now, int bus) {
    fw_bus *b = &f->bus[bus];
    f->now = now;
    if (b->txq > 0) {
        int64_t seq;
        double dt;
        fw_txq_pop(b, &seq, &dt); /* the cancelled frame is the oldest queued: its span is not corrected (it never went out) */
        b->txq--;
    }
    if (b->txq == 0) {
        if (b->free > now) b->free = now;
        fw_txq_clear(b);
    }
}
