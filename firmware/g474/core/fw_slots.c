/* The locked delivery's slots (g474-delivery §4). Per drive the next slot is its tick
 * slot_t and its place in the pattern slot_k (0 .. f5n-1 an F5, f5n .. pattern-1 a gap), sent at send_at:
 * AIM of a period before the tick, less its wire time. Per bus the frames due go earliest tick first
 * (earliest-deadline-first, non-preemptive as a CAN controller is, a frame that would miss its
 * deadline dropped, Liu & Layland 1973); a gap read's reply has its window kept clear. */
#include "fw_core.h"

static double wire_of(const fw_t *f, int i) { return f->leg[i].slot_k < f->f5n ? FW_F5_TX : FW_ASK_TX; }

double fw_send_time(const fw_t *f, int i) {
    const fw_leg *l = &f->leg[i];
    return (l->slot_t - FW_AIM * l->tick.period) - wire_of(f, i);
}

/* the last F5 before a partner's gap went / is about to: i's partner not locked yet reads in the quiet
 * (_acquire); i's own read waits a gap */
static void acquire(fw_t *f, int i, bool has_gap, double gap) {
    fw_bus *b = &f->bus[fw_bus_of(f, i)];
    for (int k = 0; k < b->nlegs; k++) {
        int j = b->legs[k];
        fw_leg *l = &f->leg[j];
        if (j == i || isfinite(l->slot_t) || l->drive != DV_ON) continue;
        bool due = isnan(l->asked) && f->now - l->acq_t >= f->acq_gap && f->now >= l->quiet;
        if (!has_gap) {
            l->acq_hold = due;
        } else if (l->acq_hold) {
            l->acq_hold = false;
            if (due) {
                l->acq_t = f->now;
                int64_t asks = l->asks;
                l->read_slot = INFINITY;
                fw_read(f, 1u << j, -1);
                if (l->asks > asks) l->read_at = gap; /* (read_at is when a read went out: a refused one must not stagger its partners, #1984) */
            }
        }
    }
}

void fw_unhold(fw_t *f, int i) { /* i's gap will not be quiet: its partner's timer F5s, held for a read in that gap, go again */
    fw_bus *b = &f->bus[fw_bus_of(f, i)];
    for (int k = 0; k < b->nlegs; k++)
        if (b->legs[k] != i) f->leg[b->legs[k]].acq_hold = false;
}

static bool partner_read(const fw_t *f, int i, double tau) {
    const fw_bus *b = &f->bus[fw_bus_of(f, i)];
    double st = FW_FLAG_EVERY > 0 ? FW_STAGGER_BEAT : FW_STAGGER;
    for (int k = 0; k < b->nlegs; k++) {
        int j = b->legs[k];
        if (j != i && fabs(tau - f->leg[j].read_at) < st * f->leg[i].tick.period) return true;
    }
    return false;
}

static bool yields(const fw_t *f, int i, double tau) {
    const fw_bus *b = &f->bus[fw_bus_of(f, i)];
    for (int k = 0; k < b->nlegs; k++) {
        int j = b->legs[k];
        const fw_leg *l = &f->leg[j];
        if (j != i && isfinite(l->slot_t) && l->drive == DV_ON && isnan(l->asked) && l->gaps + 1 >= f->read_gaps &&
            l->gaps + 1 > f->leg[i].gaps) {
            double gap = l->slot_t + (double)(f->f5n > l->slot_k ? f->f5n - l->slot_k : 0) * l->tick.period;
            if (fabs(gap - tau) < FW_STAGGER * f->leg[i].tick.period) return true;
        }
    }
    return false;
}

/* the place in the pattern drive i starts at (its slot_t set): of a pattern with F5s on at most half its ticks, the one that
 * puts its F5s farthest (round the pattern's length) from those of the drives of its bus already locked; else 0 */
int fw_start_k(const fw_t *f, int i) {
    int pat = f->pattern, f5n = f->f5n;
    if (2 * f5n > pat) return 0;
    const fw_leg *li = &f->leg[i];
    const fw_bus *b = &f->bus[fw_bus_of(f, i)];
    double P = li->tick.period, w = pat * P, best = -1.0;
    int best_k = 0;
    for (int k = 0; k < pat; k++) {
        double far = INFINITY;
        for (int m = 0; m < f5n; m++) {
            double a = li->slot_t + (double)(((m - k) % pat + pat) % pat) * P;
            for (int q = 0; q < b->nlegs; q++) {
                int j = b->legs[q];
                const fw_leg *lj = &f->leg[j];
                if (j == i || !isfinite(lj->slot_t)) continue;
                for (int mj = 0; mj < f5n; mj++) {
                    double d = fmod(fabs(a - (lj->slot_t + (double)(((mj - lj->slot_k) % pat + pat) % pat) * lj->tick.period)), w);
                    double e = d < w - d ? d : w - d;
                    if (e < far) far = e;
                }
            }
        }
        if (far > best) {
            best = far;
            best_k = k;
        }
    }
    return best_k;
}

/* a read of drive i at its gap tau, `reg` (-1: the position / what a check wants): its reply is waited for */
static bool gap_read(fw_t *f, int i, double tau, int reg) {
    fw_leg *l = &f->leg[i];
    int64_t asks = l->asks;
    l->read_at = tau; /* MUTANT fb-mut2-1984: read_at written before the ask, as before the fix */
    l->read_slot = INFINITY;
    fw_read(f, 1u << i, reg);
    if (l->asks > asks) fw_expect_reply(f, i, tau);
    return l->asks > asks;
}

/* a read in gap k is answered before its drive's next F5 goes (AIM before the tick after the gap): not so in the gap right before
 * an F5, whose reply is due as that F5 is sent; the F5 waits for it (fw_reply_hazard: the same CAN ID) behind the bus's other F5s
 * and missed its tick (12-01, host/session/delivery.py on the emulated bus: 1-5 F5s a 2 s sweep a tick late, the worst chatter 712 against
 * 320 for the Python model, which had no such wait; reads here only: none late, 320). A pattern with one gap has no other place */
static bool reply_clear(const fw_t *f, int k) {
    return f->pattern - f->f5n < 2 || (k + 1) % f->pattern >= f->f5n;
}

/* ticks from gap k to the next gap a read may take */
static int next_clear(const fw_t *f, int k) {
    for (int m = 1; m <= f->pattern; m++) {
        int kk = (k + m) % f->pattern;
        if (kk >= f->f5n && reply_clear(f, kk)) return m;
    }
    return f->pattern;
}

/* a drive of i's bus other than i whose position read is due at its next gap a read may take, that gap within the partner stagger
 * of tau: a read of i's at tau would push it a pattern on (FW_FLAG_EVERY: a flag read yields to it; while the bus's F5s share a tick,
 * its read slots do too) */
static bool partner_due(const fw_t *f, int i, double tau) {
    const fw_bus *b = &f->bus[fw_bus_of(f, i)];
    for (int q = 0; q < b->nlegs; q++) {
        int j = b->legs[q];
        const fw_leg *l = &f->leg[j];
        if (j == i || l->drive != DV_ON || !isfinite(l->slot_t) || isnan(l->read_due)) continue;
        int k = l->slot_k, d = 0;
        while (d < f->pattern && !((k + d) % f->pattern >= f->f5n && reply_clear(f, (k + d) % f->pattern))) d++;
        double gap = l->slot_t + d * l->tick.period, P = l->tick.period;
        if (fabs(gap - tau) < FW_STAGGER_BEAT * P && gap + 0.5 * next_clear(f, (k + d) % f->pattern) * P >= l->read_due) return true;
    }
    return false;
}

/* FW_FLAG_EVERY > 0: the position is read on a fixed beat of the reads' period 1/read_hz in the G474's time (the drives of a bus a third of it
 * apart), at the gap a read may take (reply_clear) nearest the beat, not every n gaps (which alternated 10 and 11 ticks, and a read pushed aside by a partner's
 * made the next one a slot later too: 89 Hz of the 100 asked, measured 2026-11-25); the flags take a gap of their own at least two ticks from a position
 * read, yielding to a partner's due position read (12-01, emulated bus: position reads 100 Hz, the oldest 12.3 ms; each flag ~8 Hz) */
static void uniform_read(fw_t *f, int i, double tau, int k) {
    if (!reply_clear(f, k)) return;
    fw_leg *l = &f->leg[i];
    double T = FW_BEAT_PATTERNS > 0 ? FW_BEAT_PATTERNS * f->pattern * FW_DRIVE_TICK : 1.0 / f->cfg.read_hz, P = l->tick.period;
    const fw_bus *b = &f->bus[fw_bus_of(f, i)];
    int m = 0;
    for (int q = 0; q < b->nlegs; q++)
        if (b->legs[q] == i) m = q;
    double ph = T * m / (double)b->nlegs; /* one grid for every leg: the drives of a bus a third of the period apart, whenever each locked */
    if (isnan(l->read_due)) l->read_due = ph + T * ceil((tau - ph) / T);
    if (tau + 0.5 * next_clear(f, k) * P >= l->read_due) { /* (the gap nearest the beat of those a read may take) */
        if (partner_read(f, i, tau)) return;
        if (!gap_read(f, i, tau, -1)) return; /* (nothing asked: one is out, or the port was full: the next slot tries again) */
        l->read_due += T;
        if (l->read_due < tau + P) l->read_due = ph + T * ceil((tau + P - ph) / T); /* behind by more than a beat: the next beat of the grid, not a burst to catch up */
    } else if (l->flag_pos >= FW_FLAG_EVERY && isnan(l->asked) && l->read_due - tau <= T - 2.0 * P && l->read_due - tau > 2.0 * P &&
               !partner_read(f, i, tau) && !partner_due(f, i, tau)) { /* (a position read first) */
        l->flag_pos = 0;
        int rq = l->flag_alt ? RQ_EN : RQ_TRIP;
        l->flag_alt = !l->flag_alt; /* (only the parity is used: toggle it, never count up to overflow) */
        gap_read(f, i, tau, rq);
    }
}

/* drive i's slot: its F5 (the hold to the next F5's tick), or the gap's read; none if skipped */
static void slot(fw_t *f, int i, bool skip) {
    fw_leg *l = &f->leg[i];
    double tau = l->slot_t, P = l->tick.period;
    int k = l->slot_k;
    int hold_k = ((f->f5n - 2) % f->pattern + f->pattern) % f->pattern; /* the tick before the last F5 (a pattern of one F5: the gap before it) */
    if (skip || l->drive != DV_ON) { /* (a drive tripped: off the slots on the timer's next tick) */
        if (k == f->f5n - 1) fw_unhold(f, i);
    } else if (k < f->f5n) {
        double nxt = tau + P * (k + 1 < f->f5n ? 1 : f->pattern - k);
        fw_stream(f, i, (tau + nxt) / 2);
        if (k == hold_k) acquire(f, i, false, 0.0);
        else if (k == f->f5n - 1) acquire(f, i, true, nxt - P);
    } else {
        l->gaps++;
        if (FW_FLAG_EVERY > 0) {
            uniform_read(f, i, tau, k);
        } else if (l->gaps >= f->read_gaps && !partner_read(f, i, tau) && !yields(f, i, tau)) {
            l->gaps = 0;
            int64_t asks = l->asks;
            l->read_slot = INFINITY;
            fw_read(f, 1u << i, -1);
            if (l->asks > asks) { /* asked (none while one is out, C2); read_at only then, #1984 */
                l->read_at = tau;
                fw_expect_reply(f, i, tau);
            }
        }
        if (k == hold_k) acquire(f, i, false, 0.0);
    }
    /* the tick after this one: index + 1 (tau is a tick of the fit, half a period short of the next, whose refits move by far less than that); the
     * division and ceil of fw_tick_index only when the fit was restarted since tau was taken */
    l->slot_i = l->slot_ep == l->tick.epoch ? l->slot_i + 1 : fw_tick_index(&l->tick, tau + P / 2);
    l->slot_ep = l->tick.epoch;
    l->slot_t = fw_tick_time(&l->tick, l->slot_i);
    l->slot_k = (k + 1) % f->pattern;
    l->send_at = fw_send_time(f, i);
    FW_PROBE_SEND(i, f->now, 0);
}

/* bus b's slot frames due by t, earliest tick first. A frame that would be on the wire while a gap
 * read's reply is due there waits for the reply's end if it still arrives LATE_GUARD before its tick
 * behind the frames already waiting for it and one more; one that would arrive later than its deadline
 * is skipped (the hold before it runs a tick longer instead) */
void fw_dispatch(fw_t *f, int bus, double t) {
    fw_bus *b = &f->bus[bus];
    int waiting = 0;
    for (;;) {
        int j = -1;
        for (int k = 0; k < b->nlegs; k++) {
            int c = b->legs[k];
            if (fw_le(f->leg[c].send_at, t) && (j < 0 || fw_lt(f->leg[c].slot_t, f->leg[j].slot_t))) j = c;
        }
        if (j < 0) return;
        double wire = wire_of(f, j), dead = f->leg[j].slot_t - FW_LATE_GUARD;
        double go = t > b->free ? t : b->free;
        if (go + wire > dead) {
            FW_PROBE_SKIP(bus, j, f->leg[j].slot_k < f->f5n, t, go, wire, dead, f->leg[j].send_at, f->leg[j].slot_t);
            f->leg[j].skips++;
            slot(f, j, true);
            continue;
        }
        bool quiet = false;
        double after = -INFINITY;
        for (int k = 0; k < b->nlegs; k++) {
            const fw_leg *c = &f->leg[b->legs[k]];
            if (isfinite(c->rw0) && go + wire > c->rw0 - FW_REPLY_GUARD && go < c->rw1 + FW_REPLY_GUARD) { /* (no window: rw0 = +inf, never) */
                quiet = true;
                if (c->rw1 > after) after = c->rw1;
            }
        }
        if (quiet) {
            after = after + FW_REPLY_GUARD;
            if (after + f->cfg.isr_margin + (waiting + 2) * FW_F5_TX <= dead) { /* (on the step after; one more may cut in) */
                f->leg[j].send_at = after;
                FW_PROBE_SEND(j, f->now, 2);
                waiting++;
                continue;
            }
        }
        slot(f, j, false);
    }
}

/* each drive whose reads its locked partner's gaps carry (while sending), not the read slots */
bool fw_acquiring_by_partner(const fw_t *f, int j) {
    const fw_bus *b = &f->bus[fw_bus_of(f, j)];
    bool partner = false;
    for (int k = 0; k < b->nlegs; k++)
        if (b->legs[k] != j && isfinite(f->leg[b->legs[k]].slot_t)) partner = true;
    return f->leg[j].drive == DV_ON && !isfinite(f->leg[j].slot_t) && partner;
}

/* tim_k % every, the one residue of the tick for every drive. While the count fits 32 bits (it always does in practice) the same value by a
 * 32-bit divide: on the G474 a 64-bit one is a library call, six of them a tick. The 64-bit divide stays for any other count */
int64_t fw_tim_residue(int64_t k, int every) {
    if (k >= 0 && k <= (int64_t)UINT32_MAX && every > 0) return (int64_t)((uint32_t)k % (uint32_t)every);
    return k % every;
}

/* the drives whose slot the F5 timer's tick asks for (every n-th tick, or a retry of a reading the port refused) */
static unsigned timer_due(const fw_t *f) {
    unsigned due = 0;
    int64_t r = fw_tim_residue(f->tim_k, f->every);
    for (int i = 0; i < FW_N; i++)
        if (r == f->slot0[i] || f->leg[i].retry) due |= 1u << i;
    return due;
}

/* a drive with no origin reads nothing worth reporting: while a boot is short, its slot asks the boot again (if it is due)
 * and only the booted drives' reads go on */
static unsigned boot_filter(fw_t *f, unsigned due) {
    if (!f->boot_sent || f->booted_mask == (1u << FW_N) - 1) return due;
    for (int i = 0; i < FW_N; i++)
        if ((due >> i & 1) && f->now >= f->leg[i].quiet && !(f->booted_mask >> i & 1) && (f->state == FW_BOOTING || f->reboot_mask >> i & 1))
            fw_boot_retry(f, i); /* its slot asks again one given up on */
    return due & f->booted_mask;
}

/* the bound on a position read's age: a drive its partner's gaps do not reach reads on the timer's slot */
static bool read_starved(const fw_t *f, int i) {
    const fw_leg *l = &f->leg[i];
    return isfinite(l->t_read) && f->now - l->t_read > FW_READ_MAX;
}

/* a starved drive that is on: count which of its reads it lacked (old_n) */
static void count_starved(fw_t *f, int i) {
    fw_leg *w = &f->leg[i];
    w->old_n[fw_locked(f, i) ? 0 : fw_acquiring_by_partner(f, i) ? 1 : 2]++;
    if (!isnan(w->asked)) w->old_n[3]++;
    if (f->now < w->quiet) w->old_n[4]++;
    if (f->now < w->reply_due) w->old_n[5]++;
}

/* a drive on its own tick (locked, or its partner's gaps carry it, unless starved) is not asked on the timer's slot */
static unsigned partner_filter(fw_t *f, unsigned due) {
    for (int i = 0; i < FW_N; i++) {
        bool starved = read_starved(f, i);
        const fw_leg *l = &f->leg[i];
        if (starved && f->state == FW_ON && l->drive == DV_ON) count_starved(f, i);
        if (fw_locked(f, i) || (fw_acquiring_by_partner(f, i) && !starved)) due &= ~(1u << i); /* on its own tick: in its gaps */
    }
    return due;
}

/* a read is late while the drive is on: its position read is older than the bound */
static bool read_late(const fw_t *f, int i) {
    const fw_leg *l = &f->leg[i];
    return f->state == FW_ON && l->drive == DV_ON && isfinite(l->t_read) && f->now - l->t_read > FW_READ_MAX;
}

/* the reads due on this F5 timer tick: its drives' slots */
void fw_slots(fw_t *f) {
    if (!f->cal_valid || f->unpowered) return; /* no wiring told yet, or the supply's switch is off (fw_supply): nothing is asked of any address */
    fw_ping(f); /* the silent legs' heartbeat (fw_ping.c) */
    unsigned due = partner_filter(f, boot_filter(f, timer_due(f)));
    int64_t a0[FW_N];
    for (int i = 0; i < FW_N; i++) {
        a0[i] = f->leg[i].asks;
        if ((due >> i & 1) && read_late(f, i)) f->leg[i].old_n[6]++;
    }
    if (due) fw_read(f, due, -1);
    for (int i = 0; i < FW_N; i++)
        if ((due >> i & 1) && read_late(f, i) && f->leg[i].asks > a0[i]) f->leg[i].old_n[7]++;
}
