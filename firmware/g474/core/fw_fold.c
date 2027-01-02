/* The fold of an endless axis. The drive's F5 coordinate is a signed 24 bits counted from its last 0x92; an axis that keeps
 * turning one way runs out of it. So an axis that is ON, at rest and past half of it is zeroed where it stands (F7, 0x92) with
 * nothing moved: the drive's zero in its own raw count (0x35, which a 0x92 leaves alone, minus 0x31) is read before and
 * after, and the crank offset c moves by exactly the difference, whether or not the 0x92 was taken. Before the 0x92 a new
 * TARGET ends the attempt; from it to the second pair no F5 goes to the drive (the old c would name another place), and a
 * TARGET of that time is played when the fold is over. A lost read is asked again by the read slot; a drive that stays silent
 * is the no-reply fault, which takes its angle (qok 0) and ends the fold.
 * The hold at a range end (fw_admit.c at_range_end) ends by itself when the fold is done, so a stream that turns one way goes on
 * after a pause; no MOTION is needed.
 *
 * Not proven on a real SERVO42D; on the bench, one unloaded axis, before the gimbal is left to turn by itself:
 *   1. turn it a few motor turns by F5, wait for rest; read 0x35 and 0x31: expect their difference the same in ten readings,
 *      to a few counts;
 *   2. F7, then 0x92: expect no motion (0x35 as before, to a few counts), 0x31 near 0, and 0x35 - 0x31 moved by the old 0x31;
 *   3. F5 to absolute 0: expect no motion; F5 to one turn: expect exactly one turn;
 *   4. the same with 0x92 while the F5 of the held target is still being sent: a motion there is why the F7 stays. */
#include "fw_core.h"

#if FW_ENDLESS
#include <math.h>
#include <stdio.h>

#include "fw_log.h"

#define FOLD_AT (FW_F5_TURNS / 2.0 * FW_TWO_PI) /* motor rad of target from the drive's zero */
#define FOLD_DWELL 0.5                          /* s the target has stood still */
#define FOLD_STILL 0.01                         /* motor rad a target may wander and still stand */
enum { FD_NONE, FD_RAW, FD_POS, FD_RAW_AFTER, FD_POS_AFTER };

static double counts_rad(int64_t counts) { return (double)counts / (FW_ABS_AXIS / FW_TWO_PI); }

bool fw_fold_holds(const fw_leg *l) { return l->fold >= FD_RAW_AFTER; }

int fw_fold_rq(const fw_leg *l) { return l->fold == FD_RAW || l->fold == FD_RAW_AFTER ? RQ_DORIGIN : RQ_NONE; }

void fw_fold_end(fw_leg *l) { l->fold = FD_NONE; }

static void leg_tick(fw_t *f, int i) {
    fw_leg *l = &f->leg[i];
    if (!(f->qok_mask >> i & 1)) fw_fold_end(l); /* no angle to keep: its next boot zeroes the drive anyway */
    if (fw_fold_holds(l)) return;                /* the 0x92 is out: only the second pair ends it */
    bool stands = f->state == FW_ON && (f->qok_mask >> i & 1) && l->drive == DV_ON && !l->adopted && !l->diag &&
                  fabs(l->target) > FOLD_AT && fabs(l->target - l->fold_target) <= FOLD_STILL && !fw_moving_legs(f, 1u << i);
    if (!stands) {
        fw_fold_end(l);
        l->fold_target = l->target;
        l->fold_since = f->now;
    } else if (l->fold == FD_NONE && f->now - l->fold_since >= FOLD_DWELL) {
        l->fold = FD_RAW;
    }
}

static bool range_left(const fw_t *f) { /* an axis still past half its range, or folding */
    for (int i = 0; i < FW_N; i++)
        if (f->leg[i].fold != FD_NONE || fabs(f->leg[i].target) > FOLD_AT) return true;
    return false;
}

void fw_fold_tick(fw_t *f) {
    for (int i = 0; i < FW_N; i++) leg_tick(f, i);
    if (f->state == FW_ON && f->host_quiet && f->quiet_n == f->range_quiet && !range_left(f)) fw_range_folded(f);
}

bool fw_fold_got(fw_t *f, int i, int kind, int64_t counts, double t) {
    fw_leg *l = &f->leg[i];
    double r = counts_rad(counts);
    if ((l->fold == FD_RAW || l->fold == FD_RAW_AFTER) && kind == RQ_DORIGIN) {
        l->fold_raw = r;
        l->fold++;
        return true;
    }
    if (kind != RQ_POS) return false;
    if (l->fold == FD_POS) {
        l->fold_off = l->fold_raw - r;
        fw_got_pos(f, i, r, t);
        if (l->fold != FD_POS || !(f->qok_mask >> i & 1)) return true;
        fw_ctl_drop_f5(f, i);
        fw_send_ctl(f, i, 0xF7, false);
        fw_send_ctl(f, i, 0x92, false);
        l->epoch++; /* a read still out is in the old coordinate */
        l->quiet = f->now + FW_QUIET;
        l->fold = FD_RAW_AFTER;
        return true;
    }
    if (l->fold == FD_POS_AFTER) {
        double d = f->cfg.sign[i] * (l->fold_raw - r - l->fold_off) / f->cfg.ratio[i];
        double at = f->cfg.sign[i] * l->target / f->cfg.ratio[i] + l->c, hold = f->cfg.sign[i] * l->hold_to / f->cfg.ratio[i] + l->c;
        l->c += d;
        l->target = fw_motor(f, i, at); /* (NaN stays NaN) */
        l->hold_to = fw_motor(f, i, hold);
        l->fz_t = l->fz_c = NAN; /* the follow window was in the old coordinate */
        fw_fold_end(l);
        char line[64], m[48];
        snprintf(m, sizeof m, "axis %d folded: %ld motor turns", i, lround(d * f->cfg.ratio[i] / FW_TWO_PI));
        fw_log_error(line, sizeof line, m);
        if (f->port.log) f->port.log(f->port.ctx, line);
        fw_got_pos(f, i, r, t);
        return true;
    }
    return false;
}
#endif
