/* The G474's reads of its drives and the replies to every request (controller-g474 §3,
 * §5). Over a bus each read is its own request frame served on a drive tick and answered over the
 * bus: one outstanding per drive (C2), given up on after NO_REPLY (fw_run), a reply asked before a
 * 0x92 or 0x3D (an epoch) dropped. A drive's read slot asks one register by ROTATION (0x31 mostly, the
 * flags between), unless a check wants one first (`want`). */
#include <limits.h>
#include <stdio.h>
#include <string.h>

#include "fw_canbits.h"
#include "fw_core.h"

static const int ROTATION[6] = {RQ_POS, RQ_POS, RQ_TRIP, RQ_POS, RQ_POS, RQ_EN};

static double rad_of(int64_t counts) { return (double)counts / (FW_ABS_AXIS / FW_TWO_PI); }

/* the reply a request waits for: its code and length (0: any length) */
static void expected(int kind, uint8_t *code, uint8_t *dlc) {
    static const uint8_t C[] = {0, 0x31, 0x3A, 0x3E, 0x9D, 0x9D, 0x98, 0x35, 0x39, 0x32};
    static const uint8_t L[] = {0, 8, 3, 3, 7, 3, 3, 8, 6, 4};
    *code = kind < RQ_CFG ? C[kind] : 0;
    *dlc = kind < RQ_CFG ? L[kind] : 0;
}

static bool is_read(int kind) { return kind != RQ_NONE && kind != RQ_STALL_WR && kind != RQ_SILENCE && kind != RQ_CFGW; }

/* ask drive i with a frame `fr` for a reply (code, dlc) of kind `kind`; false if one is out (C2) */
bool fw_request_frame(fw_t *f, int i, int kind, const fw_frame *fr, uint8_t code, uint8_t dlc) {
    fw_leg *l = &f->leg[i];
    bool old = f->state == FW_ON && isfinite(l->t_read) && f->now - l->t_read > FW_READ_MAX;
    if (!isnan(l->asked)) {
        l->old_n[8] += old;
        return false;
    }
    if (f->now < l->reply_due || fw_ctl_leg_waiting(f, i)) {
        l->old_n[f->now < l->reply_due ? 9 : 10] += old;
        return false;
    } /* a control frame's reply is still due (fw_reply_hazard), or one waits to go out (fw_ctl.c): a read asked now is answered from before it
                                                                                                * (a release's 0x3A would say "still running" of a drive whose F3 0 is queued behind another leg's, bench 2026-11-25) */
    int64_t asks = l->asks, ep = l->req_ep, k = l->req_k, kind0 = l->req_kind, code0 = l->req_code, dlc0 = l->req_dlc;
    l->asks++;
    l->retry = false;
    l->asked = f->now;
    l->req_ep = l->epoch;
    l->req_k = l->asks;
    l->req_kind = kind;
    l->req_code = code;
    l->req_dlc = dlc;
    if (!fw_tx(f, i, fr)) { /* not on the wire (the port's FIFO full, or the bus recovering from bus-off): no reply is due (else 3 of them lost = a "no reply" fault); asked again at its next slot */
        l->old_n[11] += old;
        l->retry = true;
        l->asks = asks;
        l->asked = NAN;
        l->req_ep = ep; l->req_k = k; l->req_kind = kind0; l->req_code = code0; l->req_dlc = dlc0;
        return false;
    }
    return true;
}

bool fw_request(fw_t *f, int i, int kind) {
    fw_frame fr;
    uint8_t id = f->addr[i], code, dlc;
    expected(kind, &code, &dlc);
    switch (kind) {
    case RQ_STALL_RD: can42d_cfg_read(&fr, id, 0x9D, -1); break;
    case RQ_STALL_WR: can42d_stall(&fr, id, FW_STALL_ON, FW_STALL_TIME, FW_STALL_ERR); break;
    case RQ_SILENCE: can42d_silence(&fr, id, FW_SILENCE_MS); break;
    case RQ_DSTAT: can42d_cmd(&fr, id, 0x3E); code = 0x3E; dlc = 3; break; /* a follow fault's diagnosis: the status byte, ... */
    case RQ_DIO: can42d_cmd(&fr, id, 0x34); code = 0x34; dlc = 3; break;   /* ... the IO port byte, ... */
    case RQ_DORIGIN: can42d_cmd(&fr, id, 0x35); code = 0x35; dlc = 8; break;
    case RQ_DHOME: can42d_cfg_read(&fr, id, 0x90, -1); code = 0x90; dlc = 0; break; /* ... the end-limit configuration (any length) */
    default: can42d_cmd(&fr, id, code); break; /* 0x31 0x3A 0x3E 0x35 */
    }
    return fw_request_frame(f, i, kind, &fr, code, dlc);
}

/* the states where a 0x3A = 0 of a DV_ON drive the core holds is a lost enable (fw_got_en suspects
 * it, disabled faults it): without BOOTING an adopted leg's loss waited for the boot's end, and
 * without ENABLING a leg Enable does not touch (a follow fault's resume) waited for ON (#1774). The
 * legs are limited by their own gates, not this one: in BOOTING only an adopted leg is DV_ON, a
 * clearing leg is DV_CLEARING, and disabled() requires en_seen, which fw_enable_drives clears for
 * the legs being enabled. Braked or not does not matter here: where slots park (braked) the timer
 * rotation asks the flag (held, below), where they send the locked gaps do */
static bool en_watch(fw_t *f) {
    return f->state == FW_ON || f->state == FW_STOPPED || f->state == FW_FAULT || f->state == FW_CLEARING || f->state == FW_BOOTING ||
           f->state == FW_ENABLING;
}

/* a read of each drive in `which`: the register its slot is on (or `reg`, or what a check wants) */
void fw_read(fw_t *f, unsigned which, int reg) {
    for (int i = 0; i < FW_N; i++) {
        fw_leg *l = &f->leg[i];
        if (!(which >> i & 1) || !(f->now >= l->quiet)) continue;
#if FW_ENDLESS
        int fold = fw_fold_rq(l);
#else
        const int fold = RQ_NONE;
#endif
        int wanted = fold ? fold : l->diag ? fw_diag_rq(l) : l->want == WANT_EN ? RQ_EN : l->want == WANT_TRIP ? RQ_TRIP : 0;
        /* every slot is a position read; the flags have their own gap (fw_slots.c).
         * held with no slot sending (a braked fault or boot, STOPPED, CLEARING park every slot): no locked gap will ask a flag, so
         * the timer reads rotate through them (0x3A once in six reads) or a held drive that loses its enable is never seen. Derived
         * from en_watch and fw_sending, so a state joins both or neither: where slots send (ON, an unbraked fault or boot, a
         * follow-fault ENABLING) the gaps carry the flags instead. ENABLING is excluded: the enable check asks 0x3A by `want` for
         * the legs it enables, and an all-legs ENABLING's legs are those legs */
        bool held = en_watch(f) && !fw_sending(f) && f->state != FW_ENABLING && l->drive == DV_ON && !isfinite(l->slot_t);
        int r = reg >= 0 ? reg : wanted ? wanted : !held ? RQ_POS : ROTATION[l->rot % 6];
        if (fw_request(f, i, r) && !(reg >= 0 || wanted)) {
            l->rot = (l->rot + 1) % 6;
            if (l->flag_pos < INT_MAX) l->flag_pos++; /* (held timer reads reset it nowhere: saturate, never overflow) */
        }
    }
}

/* a drive that reports on and untripped yet no longer follows its F5s (it holds its last read for seconds; not a bus fault, F5s go out and
 * nothing is lost) is found by the read alone: a window in which the reads have spanned less than FW_FOLLOW_MOVE, with the F5s' travel in
 * it. The reads' span, not their distance from the window's first read: a drive that follows a swing with lag swings about that read and
 * stayed within ±FW_FOLLOW_MOVE of it while it moved 0.44 deg (12-05: five faults on following drives, #382) */
static double read_span(const fw_leg *l, double r) { /* the window's reads' span (motor rad) with r taken in */
    return (r > l->fz_rhi ? r : l->fz_rhi) - (r < l->fz_rlo ? r : l->fz_rlo);
}

static void follow_widen(fw_leg *l, double r) { /* the window takes in this read and the target now */
    if (r < l->fz_rlo) l->fz_rlo = r;
    if (r > l->fz_rhi) l->fz_rhi = r;
    if (l->target < l->fz_lo) l->fz_lo = l->target;
    if (l->target > l->fz_hi) l->fz_hi = l->target;
}

static void follow_fault(fw_t *f, int i, double t, double k) {
    fw_leg *l = &f->leg[i];
    char s[144];
    snprintf(s, sizeof s, "leg %d: drive does not follow F5 (reads within %.2f deg for %.0f ms, target moved %.2f deg, the last %ld replies carried the same bytes)", i,
             (l->fz_rhi - l->fz_rlo) / k, (t - l->fz_t) * 1e3, (l->fz_hi - l->fz_lo) / k, (long)l->same);
    l->fz_t = l->fz_c = NAN;
    fw_fail_defer(f, s, i); /* (the others held where they read; this leg keeps its command until its diagnosis is in, so the drive's lag is still there to read, fw_boot.c) */
}

static void follow_check(fw_t *f, int i, double r, double t) {
    fw_leg *l = &f->leg[i];
    double k = f->cfg.ratio[i] * (FW_TWO_PI / 360.0); /* crank deg to motor rad */
    if (f->state != FW_ON || l->drive != DV_ON || l->adopted || !isfinite(l->target)) {
        l->fz_t = l->fz_c = NAN;
        return;
    }
    if (isnan(l->fz_t) || read_span(l, r) > FW_FOLLOW_MOVE_OF(i) * k) { /* moved (or no window): a new one from here */
        l->fz_t = t;
        l->fz_rlo = l->fz_rhi = r;
        l->fz_lo = l->fz_hi = l->target;
        l->fz_c = NAN;
        return;
    }
    follow_widen(l, r);
    /* the drive gets FW_FOLLOW_WIN to answer the travel from when it began (a step of the target begins it at once: a still drive
     * is not judged before it could have moved) */
    if (isnan(l->fz_c) && l->fz_hi - l->fz_lo > FW_FOLLOW_SPAN_OF(i) * k) l->fz_c = t;
    if (!isnan(l->fz_c) && t - l->fz_c > FW_FOLLOW_WIN) follow_fault(f, i, t, k);
}

void fw_got_pos(fw_t *f, int i, double r, double t) {
    fw_leg *l = &f->leg[i];
    follow_check(f, i, r, t);
    double q = (f->cfg.sign[i] * r) / f->cfg.ratio[i] + l->c;
    if (fw_restart_seen(f, i, q, t)) return; /* the drive restarted: this read is not the crank's (fw_turn.c) */
    bool ok = l->st_ok;
    l->st_ok = f->state == FW_ON;
    if (ok && l->st_ok && t - l->t_read > FW_STALL_READ) {
        l->st_n++;
        if (l->tick.epoch != l->ep_p) l->st_ep++;
        if (!isfinite(l->slot_t)) l->st_unl++;
        if (t - l->t_read > l->st_gap) {
            l->st_gap = t - l->t_read;
            l->st_wait = l->ask_t - l->t_read;
            l->st_rt = t - l->ask_t;
            l->st_asks = l->req_k - 1 - l->asks_p;
        }
    }
    l->asks_p = l->req_k;
    l->ep_p = l->tick.epoch;
    if (t > l->t_read) l->qd = (q - l->q) / (t - l->t_read);
    l->t_read = t;
    l->q = q;
    if (fw_proving(f)) fw_prove_got(f, i, r);
}

/* a drive the core holds (driven or held, en_watch) reads 0x3A = 0 and is not tripped: its supply was cut, so it restarted, its
 * 0x31 is 0 where the shaft stands and the crank angle is gone (fw_turn.c): the angle is forgotten and the machine faults. The ON words are
 * the retired Python firmware's (the scenario goldens pin them); the angle forgetting came with the C core (SD9). */
static void disabled(fw_t *f, int i) {
    fw_leg *l = &f->leg[i];
    if (l->enabled || !l->en_seen || l->drive != DV_ON || !en_watch(f)) return;
    char s[120];
    l->drive = DV_OFF;
    if (f->state == FW_ON) snprintf(s, sizeof s, "leg %d: disabled (0x3A = 0) while on", i);
    else snprintf(s, sizeof s, "leg %d: disabled (0x3A = 0) while held (%s): its drive restarted, crank angle lost (qok 0)", i,
                  f->state == FW_STOPPED ? "stopped" : f->state == FW_CLEARING ? "clearing" : f->state == FW_BOOTING ? "booting" : f->state == FW_ENABLING ? "enabling" : "fault");
    fw_q_forget(f, 1u << i);
    fw_fail(f, s, false);
}

void fw_got_trip(fw_t *f, int i, bool tripped) {
    fw_leg *l = &f->leg[i];
    l->tripped = tripped;
    if (l->want == WANT_TRIP) l->want = WANT_NONE;
    if (tripped && l->drive != DV_TRIPPED) {
        l->drive = DV_TRIPPED;
        l->suspect = false;
        if (f->state != FW_OFF && f->state != FW_BOOTING) { /* nothing runs: it shows, and Enable waits for a clear */
            char s[64];
            snprintf(s, sizeof s, "leg %d: stall trip (0x9D)", i);
            fw_fail(f, s, true);
        }
    } else if (!tripped && l->suspect) {
        l->suspect = false;
        disabled(f, i);
    }
}

void fw_got_en(fw_t *f, int i, bool enabled) {
    fw_leg *l = &f->leg[i];
    l->enabled = enabled;
    if (enabled) l->en_seen = true;
    l->k_en = l->asks;
    if (l->want == WANT_EN && l->asks > l->since) l->want = WANT_NONE; /* one asked before the check does not do */
    if (!enabled && l->en_seen && l->drive == DV_ON && en_watch(f)) { /* a trip shows 0x3A = 0 as well: 0x3E tells them apart, asked next; a leg whose enable was not seen since its F3 1 is the enable check's business, not a suspect loss */
        l->suspect = true;
        l->want = WANT_TRIP;
    }
}

/* a check of these legs' 0x3A comes: only a read asked from now on shows it */
void fw_expect(fw_t *f, unsigned legs) {
    for (int i = 0; i < FW_N; i++)
        if (legs >> i & 1) {
            f->leg[i].since = f->leg[i].asks;
            f->leg[i].want = WANT_EN;
        }
}

/* every leg's 0x3A asked after its fw_expect; else those asked next */
bool fw_fresh(fw_t *f, unsigned legs) {
    bool fresh = true;
    for (int i = 0; i < FW_N; i++)
        if ((legs >> i & 1) && f->leg[i].k_en <= f->leg[i].since) {
            f->leg[i].want = WANT_EN;
            fresh = false;
        }
    return fresh;
}

static bool is_read_reply(const fw_reply *r) {
    return (r->code == 0x31 && r->dlc == 8) || (r->code == 0x35 && r->dlc == 8) || (r->code == 0x3A && r->dlc == 3) ||
           (r->code == 0x3E && r->dlc == 3) || (r->code == 0x9D && r->dlc == 7) || (r->code == 0x39 && r->dlc == 6) || (r->code == 0x32 && r->dlc == 4);
}

/* the first bit of a frame from drive `leg` that ended at t_end: less its exact length (fw_can_bits, which the port's t_end is
 * the SOF timestamp plus); not a flat stuffing, which is off by up to ~20 us with the payload, the tick lock's whole tolerance */
static double rx_start(const fw_t *f, int leg, const uint8_t *d, uint8_t dlc, double t_end) {
    return t_end - fw_bits_secs(fw_can_bits(f->addr[leg], dlc, d));
}

/* the drive's payload bytes against the last reply's: a drive that answers the same 0x31 for 0.5 s (12-13, #341: the cache stood while the drive's own 0x35/0x39 said it had arrived) counts up here, a parse that drops bytes does not */
static void note_repeat(fw_leg *l, int kind, const uint8_t *d, uint8_t dlc) {
    if (kind != RQ_POS || dlc != 8) return;
    if (memcmp(l->raw_p, d + 1, sizeof l->raw_p) == 0) {
        l->same++;
        return;
    }
    l->same = 0;
    memcpy(l->raw_p, d + 1, sizeof l->raw_p);
}

/* a reply that answers the request out, to whom asked */
static void take_reply(fw_t *f, int leg, int kind, const fw_reply *r, double t_end) {
#if FW_ENDLESS
    if (fw_fold_got(f, leg, kind, r->val, t_end)) return;
#endif
    if (kind == RQ_POS) fw_got_pos(f, leg, rad_of(r->val), t_end);
    else if (kind == RQ_EN) fw_got_en(f, leg, r->val != 0);
    else if (kind == RQ_TRIP) fw_got_trip(f, leg, r->val != 0);
    else if (kind == RQ_PING) return; /* the heartbeat's answer: `heard` (fw_can_rx) is all it says */
    else fw_boot_done(f, leg, kind, r, t_end);
}

/* a frame from drive `leg` in at t_end (its last bit): the answer to the request out, a late one's
 * (its tick only), or a reply to F3, 0x92, F7, 0x3D that nothing waits for (servo42d-model §1) */
void fw_can_rx(fw_t *f, double now, int leg, const uint8_t *d, uint8_t dlc, double t_end) {
    fw_reply r;
    fw_leg *l = &f->leg[leg];
    f->now = now;
    fw_bus_busy(f, fw_bus_of(f, leg), t_end);
    if (!can42d_parse(f->addr[leg], d, dlc, &r)) {
        f->bad_crc++;
        return;
    }
    l->heard = now; /* a good frame of this drive: it is there (the drive heartbeat's evidence, fw_ping.c) */
    bool mine = !isnan(l->asked) && r.code == l->req_code && (l->req_dlc == 0 || r.dlc == l->req_dlc);
    if (!mine) {
        if (is_read_reply(&r)) fw_reply_tick(f, leg, rx_start(f, leg, d, dlc, t_end), t_end, false); /* given up on: its tick, not that request's slot */
        else {
            f->stray++;
            if (r.code == l->reply_code) l->reply_due = -INFINITY; /* the control frame's reply came */
        }
        return;
    }
    int kind = l->req_kind;
    if (is_read(kind)) fw_reply_tick(f, leg, rx_start(f, leg, d, dlc, t_end), t_end, true);
    l->ask_t = l->asked;
    l->asked = NAN;
    l->misses = 0;
    if (l->req_ep != l->epoch) return; /* asked before a 0x92 or 0x3D: its reading means another coordinate */
    note_repeat(l, kind, d, dlc);
    take_reply(f, leg, kind, &r, t_end);
}

double fw_amin(const fw_t *f) {
    double a = NAN;
    int64_t ak = 0;
    for (int i = 0; i < FW_N; i++) {
        double x = f->leg[i].asked;
        if (isnan(x)) continue;
        int64_t k = fw_ord(x);
        if (isnan(a) || k < ak) {
            a = x;
            ak = k;
        }
    }
    return a;
}
