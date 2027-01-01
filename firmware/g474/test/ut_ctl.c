/* Issue #259: the control queue under a long host silence. The link lost, the emulator stopped, the hub's reconnects each write a
 * Stop; the Stops reach the core in FAULT (where a Stop does not leave the state) while its TX FIFO is full. Each one queued six
 * F7s (one per drive), the third filled the 16-frame queue, and "internal: the control-frame queue is full" latched a fault that
 * no Clear could undo. Now one F7 waits per drive, a full queue sheds F5 heartbeats before anything else, and a Stop is never
 * refused for room. */
#include "fw_cfg.h"
#include "ut.h"
#if FW_N == 6
#include <string.h>

#include "ut.h"
#include "ut_drive.h"

static uw w;
static ubus b;

static void on(void) {
    memset(&b, 0, sizeof b);
    for (int i = 0; i < FW_N; i++) b.d[i].pos = 12345 + 100 * i;
    uw_init(&w);
    uw_identity_cal(&w);
    b.done = 0;
    ud_run(&w, &b, 0.6);
    CHECK(fw_power(&w.f, w.now, FW_POWER_ENABLE));
    ud_run(&w, &b, w.now + 0.12);
    CHECK(w.f.state == FW_ON);
}

static int sent(int leg, int code, int from) { /* frames to leg's drive with this first byte since index `from` */
    int n = 0;
    for (int k = from; k < w.n; k++)
        if (w.fr[k].id == leg + 1 && w.fr[k].d[0] == code) n++;
    return n;
}

static bool queue_full_fault(void) { return strstr(w.f.fault, "control-frame queue is full") != NULL; }

static void frame(fw_frame *fr, int leg, uint8_t code) {
    memset(fr, 0, sizeof *fr);
    fr->id = (uint32_t)leg + 1;
    fr->dlc = 8;
    fr->d[0] = code;
}

static void a_stop_repeated_in_fault_with_a_busy_port_waits_once_per_drive(void) {
    on();
    int at = w.n;
    fw_fail(&w.f, "a fault that holds the drives", false); /* (the host's silence made this one until #945: it holds, then releases) */
    ud_run(&w, &b, w.now + 0.01);
    CHECK(w.f.state == FW_FAULT);
    w.refuse = true; /* the TX FIFO is full */
    for (int s = 0; s < 5; s++) { /* the Stops a stopped link's backlog delivers together */
        CHECK(fw_power(&w.f, w.now, FW_POWER_STOP));
        ud_run(&w, &b, w.now + 0.01);
    }
    CHECK(w.f.nctl == FW_N && fw_ctl_pending(&w.f, 0xF7) == FW_ALL_LEGS && !queue_full_fault());
    w.refuse = false;
    ud_run(&w, &b, w.now + 0.05);
    CHECK(w.f.nctl == 0 && !queue_full_fault());
    for (int i = 0; i < FW_N; i++) CHECK(sent(i, 0xF7, at) == 1); /* each drive: one Stop on the wire, not five */
}

static void a_full_queue_sheds_heartbeats_and_takes_the_stop(void) {
    on();
    w.refuse = true;
    fw_frame hb, stop;
    frame(&hb, 0, 0xF5);
    frame(&stop, 3, 0xF7);
    while (w.f.nctl < FW_CTL_MAX) fw_ctl_push(&w.f, 0, &hb); /* bus 0's queue to the limit, heartbeats only */
    CHECK(w.f.nctl == FW_CTL_MAX);
    uint32_t shed = w.f.f5_dropped;
    fw_ctl_push(&w.f, 0, &hb); /* the next heartbeat is shed: its successor goes next tick */
    CHECK(w.f.nctl == FW_CTL_MAX && w.f.f5_dropped == shed + 1 && w.f.state == FW_ON && !queue_full_fault());
    fw_ctl_push(&w.f, 3, &stop); /* a Stop for drive 4 on bus 1: a heartbeat gives way, the Stop is queued */
    CHECK(w.f.nctl == FW_CTL_MAX && fw_ctl_pending(&w.f, 0xF7) == 1u << 3 && w.f.f5_dropped == shed + 2 && !queue_full_fault());
}

static void a_queue_of_only_commands_is_the_last_resort_fault(void) { /* F3/0x92/0x3D, each issued once by the state machine */
    on();
    w.refuse = true;
    fw_frame zero;
    frame(&zero, 0, 0x92);
    for (int k = 0; k < 2 * FW_CTL_MAX && w.f.state == FW_ON; k++) fw_ctl_push(&w.f, 0, &zero); /* heartbeats give way first, then nothing does */
    CHECK(w.f.state == FW_FAULT && queue_full_fault() && w.f.nctl == FW_CTL_MAX);
}

void ut_ctl(void) {
    a_stop_repeated_in_fault_with_a_busy_port_waits_once_per_drive();
    a_full_queue_sheds_heartbeats_and_takes_the_stop();
    a_queue_of_only_commands_is_the_last_resort_fault();
}
#else
UT_NOT_RUN(ut_ctl, "six legs (the Stewart's numbers)")
#endif
