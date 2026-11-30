#include "fw_tick.h"

#include <math.h>
#include <string.h>

#define FW_REBASE 4096.0 /* ticks: the running sums are rebuilt from the window once n is this far past their reference (precision) */

#define AT(t, j) (((t)->head + (j)) % FW_WINDOW)

/* the sums over the samples there are, from the first one as the reference */
static void rebuild(fw_tick *t) {
    double nref = t->n[t->head], tref = t->x[t->head], sn = 0.0, sy = 0.0, snn = 0.0, sny = 0.0;
    for (int j = 0; j < t->len; j++) {
        int a = AT(t, j);
        double dn = t->n[a] - nref, dy = t->x[a] - tref;
        sn += dn;
        sy += dy;
        snn += dn * dn;
        sny += dn * dy;
    }
    t->nref = nref; t->tref = tref; t->sn = sn; t->sy = sy; t->snn = snn; t->sny = sny;
}

static void append(fw_tick *t, double m, double x) {
    int k = t->len;
    if (k == FW_WINDOW) { /* full: the oldest goes (out of the sums too) */
        double dn = t->n[t->head] - t->nref, dy = t->x[t->head] - t->tref;
        t->sn -= dn;
        t->sy -= dy;
        t->snn -= dn * dn;
        t->sny -= dn * dy;
        t->head = (t->head + 1) % FW_WINDOW;
        k--;
    }
    int a = AT(t, k);
    t->n[a] = m;
    t->x[a] = x;
    t->len = k + 1;
    if (k == 0 || m - t->nref > FW_REBASE) {
        rebuild(t);
    } else {
        double dn = m - t->nref, dy = x - t->tref;
        t->sn += dn;
        t->sy += dy;
        t->snn += dn * dn;
        t->sny += dn * dy;
    }
}

void fw_tick_reset(fw_tick *t) {
    t->epoch++;
    t->phase = NAN;
    t->period = t->nominal;
    t->last = -INFINITY;
    t->good = t->locked = t->len = t->head = t->wild = 0;
    t->low = 0.0;
    t->nref = t->tref = t->sn = t->sy = t->snn = t->sny = 0.0;
    t->v++;
}

void fw_tick_init(fw_tick *t, double nominal) {
    t->nominal = nominal;
    t->v = 0;
    fw_tick_reset(t);
}

static void anchor(fw_tick *t, double tick) {
    t->phase = tick;
    append(t, 0.0, tick);
}

void fw_tick_sample(fw_tick *t, double tick) {
    t->last = tick;
    t->v++;
    if (isnan(t->phase)) { anchor(t, tick); return; }
    double P = t->period;
    double m = nearbyint((tick - t->phase) / P); /* round half to even, as Python's round */
    double e = tick - (t->phase + m * P);
    {
        double a = fabs(e) * 1e6;
        t->st_n++;
        t->st_h[a < 10 ? 0 : a < 20 ? 1 : a < 50 ? 2 : a < 100 ? 3 : a < 200 ? 4 : 5]++;
    }
    if (fabs(e) > FW_LOST * P) { /* off the prediction: one is a late reply (left out), FW_LOST_N in a row a slip or a wrong count */
        if (++t->wild < FW_LOST_N) return;
        fw_tick_reset(t);
        t->last = tick;
        anchor(t, tick);
        return;
    }
    t->wild = 0;
    if (m <= t->n[AT(t, t->len - 1)]) return; /* the same tick again (or an older one) */
    append(t, m, tick);
    int L = t->len;
    if (t->n[AT(t, L - 1)] - t->n[t->head] >= FW_SPAN) { /* least squares over the window: t = phase + P n */
        double fit = ((double)L * t->sny - t->sn * t->sy) / ((double)L * t->snn - t->sn * t->sn);
        t->period = fit;
        t->phase = (t->tref + t->sy / (double)L) - fit * (t->nref + t->sn / (double)L);
        /* the tick is the earliest a reply can come: every delay (the drive's reply jitter, a wait for the wire) only adds, so the line runs
         * late by their mean (32-61 us on the rig's jitter) and F5s aimed at it reached the drive just past its tick: a 2/4 hold, the chatter's
         * peak. The ticks are told at the window's lower envelope (NTP's minimum filter); the lock is still judged on the line (its spread) */
        double lo = 0.0;
        for (int j = 0; j < L; j++) {
            int a = AT(t, j);
            double r = t->x[a] - (t->phase + fit * t->n[a]);
            if (r < lo) lo = r;
        }
        t->low = lo;
    }
    t->good = fabs(e) < FW_LOCK_ERR ? t->good + 1 : 0;
    if (t->good >= FW_LOCK_N) t->locked = 1;
}

int64_t fw_tick_index(const fw_tick *t, double local) {
    return (int64_t)ceil((local - (t->phase + t->low)) / t->period - 1e-9); /* (phase + low: the fit's lower envelope) */
}

void fw_tick_confirm(fw_tick *t, double lo, double hi) {
    if (!t->locked) return;
    double k = fw_tick_time(t, fw_tick_index(t, lo - FW_LOCK_ERR));
    if (lo - FW_LOCK_ERR <= k && k <= hi + FW_LOCK_ERR) {
        t->last = hi;
        t->v++;
    }
}

void fw_tick_known(fw_tick *t, double tick, double period, double local) {
    fw_tick_reset(t);
    t->phase = tick;
    t->period = period;
    t->last = local;
    t->locked = 1;
    append(t, 0.0, tick);
}
