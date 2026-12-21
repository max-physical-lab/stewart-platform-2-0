/* How the G474 delivers the host's crank angles as F5 frames, and the frames
 * it puts on a bus. */
#include <stdio.h>
#include <string.h>

#include "fw_canbits.h"
#include "fw_core.h"

int fw_bus_of(const fw_t *f, int leg) { return f->bus_of[leg]; }

double fw_motor(const fw_t *f, int i, double q) { return f->cfg.sign[i] * (f->cfg.ratio * (q - f->leg[i].c)); }
#define motor fw_motor

static void span(fw_bus *b, double a, double e) { /* the last WIRES frames' (start, end) */
    int h = b->span_h, m = b->span_len;
    if (m == FW_WIRES) {
        h = (h + 1) % FW_WIRES;
        m--;
        b->span_h = h;
    }
    b->span_s[(h + m) % FW_WIRES] = a;
    b->span_e[(h + m) % FW_WIRES] = e;
    b->span_len = m + 1;
    b->span_n++;
}

/* the span number `seq` (span()) gets the real start and end the port reported; one that has rolled out of the ring is gone */
static void span_set(fw_bus *b, int64_t seq, double a, double e) {
    int64_t oldest = b->span_n - b->span_len;
    if (seq < oldest || seq >= b->span_n) return;
    int i = (b->span_h + (int)(seq - oldest)) % FW_WIRES;
    b->span_s[i] = a;
    b->span_e[i] = e;
}

/* our frame queued on the port: its span is corrected when it is reported. More queued than the record holds (a port with a deeper FIFO
 * than FW_TXQ_MAX, or one that never reports): which report is whose is lost, so no span is corrected until the queue drains */
static void txq_push(fw_bus *b, int64_t seq, double dt) {
    if (b->q_lost) return;
    if (b->q_n == FW_TXQ_MAX) {
        b->q_lost = true;
        b->q_n = 0;
        return;
    }
    int i = (b->q_h + b->q_n) % FW_TXQ_MAX;
    b->q_seq[i] = seq;
    b->q_dt[i] = dt;
    b->q_n++;
}

bool fw_txq_pop(fw_bus *b, int64_t *seq, double *dt) {
    if (b->q_lost || b->q_n == 0) return false;
    *seq = b->q_seq[b->q_h];
    *dt = b->q_dt[b->q_h];
    b->q_h = (b->q_h + 1) % FW_TXQ_MAX;
    b->q_n--;
    return true;
}

/* a frame to drive `leg` over its bus (hw/can.py Bus.send's timing): its wire time is its exact length (fw_can_bits, the
 * bits the port times it by too), so a reply that waited for it is seen to (fw_reply_tick). Booked only once the port has
 * it: a refused frame is not on the wire and leaves no trace. Its start is predicted (a drive's frame may take the wire
 * first); the port's TX-complete report (fw_tx_done) gives its real end */
bool fw_tx(fw_t *f, int leg, const fw_frame *fr) {
    fw_bus *b = &f->bus[fw_bus_of(f, leg)];
    if (fw_lt(f->now, b->quiet_until)) return false; /* bus recovering from bus-off: nothing goes out (fw_buserr.c) */
    if (!f->port.can_tx(f->port.ctx, fw_bus_of(f, leg), fr)) { /* the port's FIFO is full: the frame is not on the wire */
        f->tx_refused++;
        return false;
    }
    double start = fw_gt(f->now, b->free) ? f->now : b->free;
    double dt = fw_bits_secs(fw_can_bits(fr->id, fr->dlc, fr->d)); /* (the frame's wire time: the table of fw_canbits.c) */
    b->free = start + dt;
    FW_PROBE_FREE(fw_bus_of(f, leg), fr->d[0]); /* (an own frame: its command byte) */
    span(b, b->free - dt, b->free);
    txq_push(b, b->span_n - 1, dt);
    b->txq++;
    if (f->cfg.hardened) { /* these draw a reply too: late for a 0x92 */
        uint8_t c = fr->d[0];
        if (c == 0x92 || c == 0xF3 || c == 0xF7 || c == 0x3D) {
            f->leg[leg].reply_due = f->now + (c == 0x92 ? FW_ZERO_REPLY : FW_REPLY_PENDING);
            f->leg[leg].reply_code = c;
        }
    }
    return true;
}

/* the port knows the wire is busy until `until` (a drive's frame on it, seen from its SOF): the dispatcher's
 * `go` waits for it. The Python bus knows a drive's reply from the moment the drive sends it; the silicon can
 * only tell at the frame's end (fw_can_rx), so what the port can know earlier is the port's to say */
void fw_bus_busy(fw_t *f, int bus, double until) {
    if (until > f->bus[bus].free) {
        f->bus[bus].free = until;
        FW_PROBE_FREE(bus, 0x104);
    }
}

/* the port's TX event: the oldest queued frame has left, its last bit at t_end. Its span gets that end (the frame's start is
 * its exact length before it); `free` follows once nothing is queued */
void fw_tx_done(fw_t *f, int bus, double t_end) {
    fw_bus *b = &f->bus[bus];
    if (b->txq == 0) return;
    int64_t seq;
    double dt;
    if (fw_txq_pop(b, &seq, &dt)) span_set(b, seq, t_end - dt, t_end);
    if (--b->txq == 0) {
        /* a busy mark later than the frame's end (fw_bus_busy) stands: the wire is busy to the later of the two */
        if (t_end > b->free) {
            b->free = t_end;
            FW_PROBE_FREE(bus, 0x105);
        }
        fw_txq_clear(b);
    }
}

void fw_txq_clear(fw_bus *b) { /* nothing of ours is queued: the record starts again */
    b->q_n = b->q_h = 0;
    b->q_lost = false;
}

/* a frame to drive `leg` queued now could start together with its reply: the reply carries the request's CAN ID, so a frame of
 * ours that reaches the wire in the same bit time (both wait for the same frame to end, or the drive's tick fires as ours is
 * queued) is not arbitrated but a bit error: both retried in step, ~1.6 ms of error frames, the reply lost and its read 150 ms
 * silent, an F3 0 not taken (bench 2026-11-25; same-ID rule of servo42d-model §1, which C2 kept only for requests). So no frame
 * to a drive goes while its reply may still be on its way (until it came, at most FW_REPLY_PENDING): F5s and control frames wait
 * in the control queue (fw_ctl.c). The unhardened core is the Python model, which has no such wait (parity runs) */
bool fw_reply_hazard(const fw_t *f, int leg) {
    const fw_leg *l = &f->leg[leg];
    return f->cfg.hardened && ((!isnan(l->asked) && f->now < l->asked + FW_REPLY_PENDING) || f->now < l->reply_due);
}

void fw_f5(fw_t *f, int leg, double x) {
    fw_frame fr;
    /* an adopted drive (enabled at power-up) is never sent an absolute target: its command coordinates are its 0x31's shifted by a Δ no
     * register gives (servo42d-model §5), so "F5 where it reads" moves it by Δ, and the F3 0 of a Release then finds it running and is
     * refused (bench 12-04: leg 4 after a motor power cycle, every Release, Stop between or not). It is held by its own reference,
     * brought to rest by F7 (fw_boot.c adopted_at), and gets F5 only after a reboot's 0x92 */
    if (f->leg[leg].adopted) return;
    if (f->nctl && fw_ctl_leg_waiting(f, leg)) return; /* a 0x92 or F3 for this drive is still waiting for its bus: its F5 would overtake it (the next tick sends it) */
    if (f->cfg.hardened) { /* a target the 24-bit F5 field cannot hold (or NaN) is a fault, not a clipped count or an undefined cast */
        double counts = x * (FW_ABS_AXIS / FW_TWO_PI);
        if (!(fabs(counts) <= 8388607.0)) {
            char m[96];
            snprintf(m, sizeof m, "leg %d: F5 target %.4g rad is outside the drive's range, not sent", leg, x);
            fw_fail(f, m, false);
            return;
        }
    }
    if (can42d_f5(&fr, f->addr[leg], (uint16_t)f->cfg.rpm, (uint8_t)f->cfg.acc, (int32_t)can42d_quant(x)))
        f->f5_clipped++;
    f->f5_sent++;
    f->f5_t = f->now;
    if (fw_reply_hazard(f, leg)) { /* waits with the control frames (the next F5 of its stream holds the same: one is queued per drive) */
        f->f5_deferred++;
        fw_ctl_push(f, leg, &fr);
        return;
    }
    fw_tx(f, leg, &fr);
}

void fw_f5_legs(fw_t *f, unsigned legs) {
    for (int i = 0; i < FW_N; i++)
        if ((legs >> i & 1) && f->leg[i].drive == DV_ON && isfinite(f->leg[i].target)) fw_f5(f, i, f->leg[i].target); /* (no target: nothing to hold at) */
    f->f5_t = f->now;
}

void fw_f5_all(fw_t *f) { fw_f5_legs(f, FW_ALL_LEGS); }

void fw_set_target_all(fw_t *f) { /* `self.target = N (q - c)`: the setter, the playout restarts */
    unsigned stale = fw_stale_legs(f); /* a leg that stopped answering keeps the command it has: its last read is not where it is now */
    for (int i = 0; i < FW_N; i++)
        if (!(stale >> i & 1) && !(f->unzeroed >> i & 1)) { /* (a leg re-enabled and not zeroed has no target: fw_enable_drives) */
            f->leg[i].target = motor(f, i, f->leg[i].q);
            f->leg[i].fz_t = f->leg[i].fz_c = NAN; /* (the step to where it stands is no travel the drive failed to follow: its follow window starts over, #953) */
        }
    fw_play_reset(&f->play);
}

/* an F5 to drive `leg` whose hold is centred at `mid` (G474 s): the trajectory LAG before it while on
 * and streaming, else the target in force */
void fw_stream(fw_t *f, int leg, double mid) {
    if (f->state != FW_ON || !fw_play_on(&f->play)) {
        if (isfinite(f->leg[leg].target)) fw_f5(f, leg, f->leg[leg].target);
        return;
    }
    double q = fw_play_at(&f->play, leg, mid - FW_LAG);
    if (f->cfg.hardened) { /* the playout extrapolates up to FW_HOLD past the last frame: never beyond the certified range it was admitted in */
        double lo, hi;
        fw_q_range(leg, &lo, &hi);
        q = q < lo ? lo : q > hi ? hi : q;
    }
    fw_f5(f, leg, motor(f, leg, q));
}

/* a read's reply from drive i on the wire from `start` (its first bit) to tr: its first bit gives the drive's tick, unless it waited
 * for the bus (it began where another frame ended: an interval). Not `current`: the tick only
 */
void fw_reply_tick(fw_t *f, int i, double start, double tr, bool current) {
    fw_bus *b = &f->bus[fw_bus_of(f, i)];
    fw_leg *l = &f->leg[i];
    double lo = start;
    bool found = true;
    while (found) { /* the bus busy back to there without a break */
        found = false;
        for (int j = 0; j < b->span_len; j++) {
            int e = (b->span_h + j) % FW_WIRES;
            if (fabs(b->span_e[e] - lo) < FW_WAIT_TOL) {
                lo = b->span_s[e];
                found = true;
                break;
            }
        }
    }
    span(b, start, tr);
    double gap = current ? l->read_slot : INFINITY;
    if (current) l->read_slot = l->rw0 = l->rw1 = INFINITY;
    double tick = start - FW_REPLY_C;
    if (lo < start) { /* it waited for the bus: its tick where that busy run began, or later */
        fw_tick_confirm(&l->tick, lo - FW_REPLY_C, tick);
        return;
    }
    if (tick - gap > 0.5 * l->tick.period) l->slips++;
    fw_tick_sample(&l->tick, tick);
}

/* drive i's read for its gap at tau is out: its reply due on the wire from then */
void fw_expect_reply(fw_t *f, int i, double tau) {
    fw_leg *l = &f->leg[i];
    l->read_slot = tau;
    double r0 = tau + FW_REPLY_C;
    l->rw0 = r0;
    l->rw1 = r0 + FW_F5_TX;
}

/* s until which a read of a drive on bus b not locked yet is out (the timer's frames wait for it) */
double fw_acquiring(const fw_t *f, int bus) {
    const fw_bus *b = &f->bus[bus];
    double a = -INFINITY;
    for (int k = 0; k < b->nlegs; k++)
        if (f->leg[b->legs[k]].acq_hold) return INFINITY;
    for (int k = 0; k < b->nlegs; k++) {
        const fw_leg *l = &f->leg[b->legs[k]];
        if (!isfinite(l->slot_t) && !isnan(l->asked)) {
            double x = l->asked + FW_ACQUIRE;
            if (x > a) a = x;
        }
    }
    return a;
}

double fw_send_wake(const fw_t *f) {
    double w = f->tim_next;
    if (isnan(w)) return w; /* (nothing is earlier than NaN) */
    int64_t wk = fw_ord(w); /* the earliest by its ordering key: fw_lt(x, w) for each leg, a NaN skipped, with one NaN test per leg and no repeated key of w */
    for (int i = 0; i < FW_N; i++) {
        double s = f->leg[i].send_at;
        if (!isnan(s) && fw_ord(s) < wk) {
            w = s;
            wk = fw_ord(s);
        }
    }
    for (int k = 0; k < FW_NB; k++) {
        double a;
        if (f->bus[k].nheld && (a = fw_acquiring(f, k)) < INFINITY && a < w) w = a;
    }
    return w;
}

bool fw_locked(const fw_t *f, int leg) { return isfinite(f->leg[leg].slot_t); }

/* the F5 timer's tick (sending): each drive on its own tick if that is known and fresh, else it gets
 * this tick's F5 */
static void lock(fw_t *f, double t) {
    for (int i = 0; i < FW_N; i++) {
        fw_leg *l = &f->leg[i];
        if (l->drive != DV_ON || !fw_tick_fresh(&l->tick, t)) {
            if (isfinite(l->slot_t)) fw_unhold(f, i);
            l->slot_t = l->send_at = INFINITY;
        } else if (!isfinite(l->slot_t)) {
            l->slot_i = fw_tick_index(&l->tick, t + FW_AIM * l->tick.period + (FW_F5_TX + FW_DRIVE_TICK));
            l->slot_ep = l->tick.epoch;
            l->slot_t = fw_tick_time(&l->tick, l->slot_i);
            l->slot_k = fw_start_k(f, i);
            l->send_at = fw_send_time(f, i);
            FW_PROBE_SEND(i, f->now, 1);
        }
        if (l->drive == DV_ON) l->on_ticks++;
        if (!isfinite(l->slot_t) && l->drive == DV_ON) {
            l->unl_ticks++;
            fw_bus *b = &f->bus[fw_bus_of(f, i)];
            if (t < fw_acquiring(f, fw_bus_of(f, i))) { /* a reply that gives a tick is due: after it */
                bool in = false;
                for (int k = 0; k < b->nheld; k++) in = in || b->held[k] == i;
                if (!in) b->held[b->nheld++] = i;
            } else if (f->tim_k % FW_UNLOCKED_EVERY == i % FW_UNLOCKED_EVERY) { /* an unlocked drive's timer F5 only every FW_UNLOCKED_EVERY-th tick, staggered by leg */
                fw_stream(f, i, t + (FW_F5_TX + FW_DRIVE_TICK / 2) + FW_HOLD_TIMER);
            }
        }
    }
}

/* the sends due at t: on the F5 timer the drives not locked, then each bus's slot frames due */
void fw_sends(fw_t *f, double t) {
    bool sending = f->state == FW_ON || (f->state == FW_FAULT && !f->braked) || (f->state == FW_BOOTING && f->adopted_mask && !f->braked) ||
                   (f->state == FW_ENABLING && f->en_mask != FW_ALL_LEGS); /* (the legs Enable does not touch go on holding) */
    if (!sending) { /* an E-stop's F7 stands at once: no slot frame after it */
        for (int i = 0; i < FW_N; i++) {
            f->leg[i].slot_t = f->leg[i].send_at = INFINITY;
            f->leg[i].acq_hold = false;
        }
    }
    if (t >= f->tim_next) {
        f->tim_next += f->cfg.tim_period;
        f->tim_k++;
        if (sending) lock(f, t);
        fw_slots(f);
        if (f->port.report) f->port.report(f->port.ctx);
    }
    for (int k = 0; k < FW_NB; k++) {
        fw_bus *b = &f->bus[k];
        if (b->nheld && (!sending || t >= fw_acquiring(f, k))) {
            int held[FW_PER_BUS], n = b->nheld;
            memcpy(held, b->held, sizeof held);
            b->nheld = 0;
            for (int h = 0; h < (sending ? n : 0); h++) {
                int i = held[h];
                if (f->leg[i].drive == DV_ON && !isfinite(f->leg[i].slot_t))
                    fw_stream(f, i, t + (FW_F5_TX + FW_DRIVE_TICK / 2) + FW_HOLD_TIMER);
            }
        }
        bool due = false;
        for (int j = 0; j < b->nlegs; j++) due = due || fw_le(f->leg[b->legs[j]].send_at, t);
        if (due) fw_dispatch(f, k, t);
    }
}
