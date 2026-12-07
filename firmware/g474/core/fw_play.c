#include "fw_play.h"

void fw_play_init(fw_play *p) {
    p->count = 0;
    p->off = NAN;
    p->seen = -INFINITY;
}

void fw_play_reset(fw_play *p) { p->count = 0; }

/* the offset leaks up RISE s per s, down to the least arrival - tag */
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

/* the three frames' segments: the slopes of the first two and the second difference (c). Each is a division (a soft-double one on the G474),
 * and the curve through three frames and its turn both need them: computed once per evaluation, in the operations' own order, so every
 * value is the bits the two computed separately (fw_play_at used to divide the same six times) */
typedef struct {
    double d01, d12, c;
} seg3;

static seg3 segments3(const fw_play *p, int i) {
    double t0 = p->tag[0], q0 = p->q[0][i], t1 = p->tag[1], q1 = p->q[1][i], t2 = p->tag[2], q2 = p->q[2][i];
    seg3 s;
    s.d01 = (q1 - q0) / gap(t1 - t0);
    s.d12 = (q2 - q1) / gap(t2 - t1);
    s.c = (s.d12 - s.d01) / gap(t2 - t0);
    return s;
}

/* the curve through three frames at h: its angle and rate (d12 and c from the segments) */
static void curve3(const fw_play *p, int i, const seg3 *s, double h, double *q, double *qd) {
    double t1 = p->tag[1], t2 = p->tag[2], q2 = p->q[2][i];
    *q = q2 + s->d12 * (h - t2) + s->c * (h - t2) * (h - t1);
    *qd = s->d12 + s->c * (2 * h - t1 - t2);
}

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
    seg3 s = segments3(p, i);
    curve3(p, i, &s, h, q, qd);
}

/* the host time past which the curve is not followed: its velocity, linear in h, runs down to zero against the last segment
 * d12 (a decelerating curve turns and would run back past the last frame). A velocity already opposing d12 at t2 (or a
 * stopped last segment) gives t2: hold the last frame. +INFINITY when the velocity never turns */
static double turn3(const fw_play *p, const seg3 *s) {
    double t1 = p->tag[1], t2 = p->tag[2], d12 = s->d12, c = s->c;
    if ((d12 + c * (t2 - t1)) * d12 <= 0) return t2;
    if (c * d12 >= 0) return INFINITY;
    return (t1 + t2) / 2 - d12 / (2 * c);
}

/* the curve through the frames, followed no further than its turn (interior points are never clipped), then a linear
 * extrapolation at the velocity at t2 + FW_QUAD up to FW_HOLD (the design's bound: FW_HOLD · FW_SLEW) */
double fw_play_at(const fw_play *p, int i, double local) {
    double h = local - p->off, t2 = p->tag[p->count - 1];
    bool three = p->count == 3;
    seg3 s = {0.0, 0.0, 0.0};
    if (three) s = segments3(p, i);
    double stop = fmin(h, three ? turn3(p, &s) : INFINITY), q, qd;
    if (stop - t2 <= FW_QUAD) {
        if (three) curve3(p, i, &s, stop, &q, &qd);
        else fw_play_curve(p, i, stop, &q, &qd);
        return q;
    }
    if (three) curve3(p, i, &s, t2 + FW_QUAD, &q, &qd);
    else fw_play_curve(p, i, t2 + FW_QUAD, &q, &qd);
    return q + qd * (fmin(stop, t2 + FW_HOLD) - (t2 + FW_QUAD));
}
