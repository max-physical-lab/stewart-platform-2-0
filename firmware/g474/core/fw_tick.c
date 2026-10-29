#include "fw_tick.h"

/* numpy add.reduce of a[:n], n <= 128 (balance/tickfit.py _sum: pairwise_sum without the halving) */
static double psum(const double *a, int n) {
    if (n < 8) {
        double res = 0.0;
        for (int i = 0; i < n; i++) res += a[i];
        return 0.0 + res;
    }
    double r0 = a[0], r1 = a[1], r2 = a[2], r3 = a[3], r4 = a[4], r5 = a[5], r6 = a[6], r7 = a[7];
    int i = 8;
    while (i < n - n % 8) {
        r0 += a[i]; r1 += a[i + 1]; r2 += a[i + 2]; r3 += a[i + 3];
        r4 += a[i + 4]; r5 += a[i + 5]; r6 += a[i + 6]; r7 += a[i + 7];
        i += 8;
    }
    double res = ((r0 + r1) + (r2 + r3)) + ((r4 + r5) + (r6 + r7));
    while (i < n) res += a[i++];
    return 0.0 + res;
}

static void append(fw_tick *t, double m, double x) {
    int k = t->len;
    if (k == FW_WINDOW) { /* full: the oldest goes */
        for (int j = 0; j < k - 1; j++) { t->n[j] = t->n[j + 1]; t->x[j] = t->x[j + 1]; }
        k--;
    }
    t->n[k] = m;
    t->x[k] = x;
    t->len = k + 1;
}

void fw_tick_reset(fw_tick *t) {
    t->phase = NAN;
    t->period = t->nominal;
    t->last = -INFINITY;
    t->good = t->locked = t->len = 0;
    t->v++;
}

void fw_tick_init(fw_tick *t, double nominal) {
    t->nominal = nominal;
    t->v = 0;
    fw_tick_reset(t);
}

static void anchor(fw_tick *t, double tick) {
    t->phase = tick;
    append(t, 0.0, 0.0);
}

void fw_tick_sample(fw_tick *t, double tick) {
    t->last = tick;
    t->v++;
    if (isnan(t->phase)) { anchor(t, tick); return; }
    double P = t->period;
    double m = nearbyint((tick - t->phase) / P); /* round half to even, as Python's round */
    double e = tick - (t->phase + m * P);
    if (fabs(e) > FW_LOST * P) { /* a slip, or a wrong count: start again from here */
        fw_tick_reset(t);
        t->last = tick;
        anchor(t, tick);
        return;
    }
    if (m <= t->n[t->len - 1]) return; /* the same tick again (or an older one) */
    append(t, m, tick - t->phase);
    int L = t->len;
    if (t->n[L - 1] - t->n[0] >= FW_SPAN) { /* least squares over the window: x = a + P n */
        double sxy[FW_WINDOW], sxx[FW_WINDOW];
        double nm = psum(t->n, L) / L, xm = psum(t->x, L) / L;
        for (int j = 0; j < L; j++) {
            double dn = t->n[j] - nm;
            sxy[j] = dn * (t->x[j] - xm);
            sxx[j] = dn * dn;
        }
        P = psum(sxy, L) / psum(sxx, L);
        t->period = P;
        double a = xm - P * nm;
        t->phase += a;
        for (int j = 0; j < L; j++) t->x[j] = t->x[j] - a;
    }
    t->good = fabs(e) < FW_LOCK_ERR ? t->good + 1 : 0;
    if (t->good >= FW_LOCK_N) t->locked = 1;
}

int64_t fw_tick_index(const fw_tick *t, double local) {
    return (int64_t)ceil((local - t->phase) / t->period - 1e-9);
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
    append(t, 0.0, 0.0);
}
