#include "fw_play.h"

void fw_play_init(fw_play *p) {
    p->count = 0;
    p->off = NAN;
    p->seen = -INFINITY;
}

void fw_play_reset(fw_play *p) { p->count = 0; }

/* balance/usblink.py play_put: the offset leaks up RISE s per s, down to the least arrival - tag */
void fw_play_put(fw_play *p, double local, double tag, const double *q) {
    double d = local - tag;
    if (isnan(p->off) || d > p->off + FW_PLAY_REBASE) {
        p->off = d;
    } else {
        double x = p->off + FW_RISE * (local - p->seen);
        p->off = d < x ? d : x;
    }
    p->seen = local;
    int m = p->count;
    if (m && tag <= p->tag[m - 1]) return; /* out of order or repeated */
    if (m == 3) {                          /* a deque of 3: the oldest goes */
        for (int k = 0; k < 2; k++) {
            p->tag[k] = p->tag[k + 1];
            for (int i = 0; i < FW_N; i++) p->q[k][i] = p->q[k + 1][i];
        }
        m = 2;
    }
    p->tag[m] = tag;
    for (int i = 0; i < FW_N; i++) p->q[m][i] = q[i];
    p->count = m + 1;
}

/* a spacing of frames the slopes divide by, never less than FW_PLAY_DT: two frames a microsecond apart (a jittery or
 * hostile tag) would otherwise extrapolate a huge rate for FW_QUAD. The host's 1.25 ms never reaches the floor, so the
 * parity with the Python is unchanged */
static double gap(double d) { return d < FW_PLAY_DT ? FW_PLAY_DT : d; }

void fw_play_curve(const fw_play *p, int i, double h, double *q, double *qd) {
    int m = p->count;
    double t2 = p->tag[m - 1], q2 = p->q[m - 1][i];
    if (m == 1) {
        *q = q2;
        *qd = 0.0;
        return;
    }
    if (m == 2) {
        double t1 = p->tag[0], q1 = p->q[0][i];
        double v = (q2 - q1) / gap(t2 - t1);
        *q = q2 + v * (h - t2);
        *qd = v;
        return;
    }
    double t0 = p->tag[0], q0 = p->q[0][i], t1 = p->tag[1], q1 = p->q[1][i];
    double d01 = (q1 - q0) / gap(t1 - t0), d12 = (q2 - q1) / gap(t2 - t1);
    double c = (d12 - d01) / gap(t2 - t0);
    *q = q2 + d12 * (h - t2) + c * (h - t2) * (h - t1);
    *qd = d12 + c * (2 * h - t1 - t2);
}

double fw_play_at(const fw_play *p, int i, double local) {
    double h = local - p->off, t2 = p->tag[p->count - 1];
    double over = h - t2, q, qd;
    if (over <= FW_QUAD) {
        fw_play_curve(p, i, h, &q, &qd);
        return q;
    }
    fw_play_curve(p, i, t2 + FW_QUAD, &q, &qd);
    if (over > FW_HOLD) return q + qd * (FW_HOLD - FW_QUAD);
    return q + qd * (over - FW_QUAD);
}
