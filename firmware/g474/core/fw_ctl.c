/* Control frames: F3 (enable / disable), F7 (stop), 0x92 (zero), 0x3D (clear). Unlike an F5 (sent again a tick later) or a
 * read (asked again after 150 ms), nothing repeats one of these, so a frame that the port cannot take now (its bus is in
 * bus-off recovery, its TX FIFO is full, its drive's reply may be on its way: fw_reply_hazard) waits here and goes as soon as it can, in order per bus, never dropped: a Stop
 * that vanished into the quiet of a bus-off would leave a drive running under a STATUS that says stopped. Until it is out
 * the STATUS text says so (fw_status). A fault drops the waiting F3 1s: nothing enables itself after a fault. */
#include <stdio.h>

#include "fw_core.h"

static bool waiting_on(const fw_t *f, int bus) {
    for (int k = 0; k < f->nctl; k++)
        if (fw_bus_of(f, f->ctl_leg[k]) == bus) return true;
    return false;
}

static void remove_at(fw_t *f, int k) {
    for (int j = k + 1; j < f->nctl; j++) {
        f->ctl[j - 1] = f->ctl[j];
        f->ctl_leg[j - 1] = f->ctl_leg[j];
    }
    f->nctl--;
}

void fw_send_ctl(fw_t *f, int i, int code, bool on) {
    fw_frame fr;
    if (code == 0xF3) can42d_f3(&fr, f->addr[i], on);
    else can42d_cmd(&fr, f->addr[i], (uint8_t)code);
    if (code == 0xF7) /* a Stop does not queue behind a hold F5 that waits for a reply, and none may follow it (the drives of a bus all stop) */
        for (int k = 0; k < f->nctl;) {
            if (fw_bus_of(f, f->ctl_leg[k]) == fw_bus_of(f, i) && f->ctl[k].d[0] == 0xF5) remove_at(f, k);
            else k++;
        }
    fw_ctl_push(f, i, &fr);
}

static int oldest_f5(const fw_t *f) {
    for (int k = 0; k < f->nctl; k++)
        if (f->ctl[k].d[0] == 0xF5) return k;
    return -1;
}

/* a frame that must get out (and in order): now if its bus can take it, else when it can. A Stop again while the F7 to that drive
 * still waits adds nothing (the same frame, once: a stopped link repeats Stop, and a Stop repeated in FAULT, where it does not
 * leave STOPPED, queued 6 F7s each time: 3 of them filled the queue, ut_ctl.c). A full queue sheds an F5 first,
 * the heartbeat the next tick sends again, so no frame that must go is lost to it and a Stop is always queued. Only a queue of
 * nothing but F3/0x92/0x3D (commands the state machine issues once each) is still a fault. */
void fw_ctl_push(fw_t *f, int i, const fw_frame *frp) {
    fw_frame fr = *frp;
    if (!waiting_on(f, fw_bus_of(f, i)) && (fr.d[0] == 0xF7 || !fw_reply_hazard(f, i)) && fw_tx(f, i, &fr)) return; /* (a Stop does not wait for a reply) */ /* (behind the frames already waiting on its bus, else order is lost) */
    if (fr.d[0] == 0xF7 && (fw_ctl_pending(f, 0xF7) >> i & 1)) return;
    if (f->nctl == FW_CTL_MAX) {
        if (fr.d[0] == 0xF5) { /* the heartbeat: its successor goes next tick */
            f->f5_dropped++;
            return;
        }
        int k = oldest_f5(f);
        if (k < 0) {
            f->reboot_mask = 0; /* (an internal error: nothing goes on by itself) */
            fw_fail(f, "internal: the control-frame queue is full", false);
            return;
        }
        remove_at(f, k);
        f->f5_dropped++;
    }
    f->ctl[f->nctl] = fr;
    f->ctl_leg[f->nctl++] = (uint8_t)i;
}

void fw_ctl_flush(fw_t *f) {
    unsigned blocked = 0; /* buses whose oldest frame did not go: the later ones of that bus wait behind it */
    for (int k = 0; k < f->nctl;) {
        int bus = fw_bus_of(f, f->ctl_leg[k]);
        if (!(blocked >> bus & 1) && (f->ctl[k].d[0] == 0xF7 || !fw_reply_hazard(f, f->ctl_leg[k])) && fw_tx(f, f->ctl_leg[k], &f->ctl[k])) {
            remove_at(f, k);
        } else {
            blocked |= 1u << bus;
            k++;
        }
    }
}

void fw_ctl_cancel_enables(fw_t *f) {
    for (int k = 0; k < f->nctl;) {
        if (f->ctl[k].d[0] == 0xF3 && f->ctl[k].d[1] == 1) remove_at(f, k);
        else k++;
    }
}

void fw_ctl_drop_f5(fw_t *f, int leg) {
    for (int k = 0; k < f->nctl;) {
        if (f->ctl_leg[k] == leg && f->ctl[k].d[0] == 0xF5) remove_at(f, k);
        else k++;
    }
}

bool fw_ctl_leg_waiting(const fw_t *f, int leg) {
    for (int k = 0; k < f->nctl; k++)
        if (f->ctl_leg[k] == leg) return true;
    return false;
}

unsigned fw_ctl_pending(const fw_t *f, int code) {
    unsigned m = 0;
    for (int k = 0; k < f->nctl; k++)
        if (f->ctl[k].d[0] == code) m |= 1u << f->ctl_leg[k];
    return m;
}
