/* The soft-double rewrites on the ISR path are bit-identical to the code they replaced. The old code is copied here verbatim from the commit
 * before them (05cb31510: fw_play.c's curve and turn, fw_send.c's and fw_reads.c's wire times, fw_slots.c's tick residue) and run beside the
 * new, over dense inputs; every output word is compared as its bits. A difference in one bit anywhere is a failure. */
#include <limits.h>
#include <math.h>
#include <stdint.h>
#include <string.h>

#include "fw_canbits.h"
#include "fw_cfg.h"
#include "fw_internal.h"
#include "fw_play.h"
#include "ut.h"

/* ---- the old fw_play.c (05cb31510), verbatim from its gap() to fw_play_at() ---- */
static double old_gap(double d) { return d < FW_PLAY_DT ? FW_PLAY_DT : d; }

static void old_fw_play_curve(const fw_play *p, int i, double h, double *q, double *qd) {
    int m = p->count;
    double t2 = p->tag[m - 1], q2 = p->q[m - 1][i];
    if (m == 1) {
        *q = q2;
        *qd = 0.0;
        return;
    }
    if (m == 2) {
        double t1 = p->tag[0], q1 = p->q[0][i];
        double v = (q2 - q1) / old_gap(t2 - t1);
        *q = q2 + v * (h - t2);
        *qd = v;
        return;
    }
    double t0 = p->tag[0], q0 = p->q[0][i], t1 = p->tag[1], q1 = p->q[1][i];
    double d01 = (q1 - q0) / old_gap(t1 - t0), d12 = (q2 - q1) / old_gap(t2 - t1);
    double c = (d12 - d01) / old_gap(t2 - t0);
    *q = q2 + d12 * (h - t2) + c * (h - t2) * (h - t1);
    *qd = d12 + c * (2 * h - t1 - t2);
}

static double old_turn(const fw_play *p, int i) {
    if (p->count < 3) return INFINITY;
    double t0 = p->tag[0], t1 = p->tag[1], t2 = p->tag[2];
    double q0 = p->q[0][i], q1 = p->q[1][i], q2 = p->q[2][i];
    double d01 = (q1 - q0) / old_gap(t1 - t0), d12 = (q2 - q1) / old_gap(t2 - t1), c = (d12 - d01) / old_gap(t2 - t0);
    if ((d12 + c * (t2 - t1)) * d12 <= 0) return t2;
    if (c * d12 >= 0) return INFINITY;
    return (t1 + t2) / 2 - d12 / (2 * c);
}

static double old_fw_play_at(const fw_play *p, int i, double local) {
    double h = local - p->off, t2 = p->tag[p->count - 1];
    double stop = fmin(h, old_turn(p, i)), q, qd;
    if (stop - t2 <= FW_QUAD) {
        old_fw_play_curve(p, i, stop, &q, &qd);
        return q;
    }
    old_fw_play_curve(p, i, t2 + FW_QUAD, &q, &qd);
    return q + qd * (fmin(stop, t2 + FW_HOLD) - (t2 + FW_QUAD));
}

/* ---- the comparison ---- */
static int same(double a, double b) { return memcmp(&a, &b, sizeof a) == 0; }

/* splitmix64: a fixed stream, the same on every host */
static uint64_t rng_s = 0x9E3779B97F4A7C15ULL;
static uint64_t rnd(void) {
    uint64_t z = (rng_s += 0x9E3779B97F4A7C15ULL);
    z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ULL;
    z = (z ^ (z >> 27)) * 0x94D049BB133111EBULL;
    return z ^ (z >> 31);
}
static double unit(void) { return (double)(rnd() >> 11) * (1.0 / 9007199254740992.0); } /* [0, 1) */
static double span(double lo, double hi) { return lo + (hi - lo) * unit(); }

/* a tag spacing: the floor, the host's 1.25 ms, and everything between (a jittery host) */
static double spacing(void) {
    switch (rnd() % 6) {
    case 0: return FW_PLAY_DT;
    case 1: return FW_PLAY_DT * (1.0 + unit());
    case 2: return 1.25e-3;
    case 3: return 0.5e-3 * (1.0 + unit());
    case 4: return span(1e-6, 0.02);
    default: return span(0.1e-3, 2e-3);
    }
}

static long play_mismatch, play_checks;
static void play_state_check(const fw_play *p) {
    /* dense probes: a grid over the window, the frames' own tags and their neighbours (the turn and the stop land anywhere in it) */
    double lo = p->off + p->tag[0] - 0.01, hi = p->off + p->tag[p->count - 1] + FW_HOLD * 2.0;
    for (int i = 0; i < FW_N; i++) {
        for (int k = 0; k < 96; k++) {
            double local = k < 48 ? lo + (hi - lo) * k / 47.0 : span(lo, hi);
            double a = old_fw_play_at(p, i, local), b = fw_play_at(p, i, local);
            play_checks++;
            if (!same(a, b)) play_mismatch++;
        }
        for (int k = 0; k < p->count; k++) {
            double probes[3] = {p->tag[k] + p->off, nextafter(p->tag[k] + p->off, INFINITY), nextafter(p->tag[k] + p->off, -INFINITY)};
            for (int j = 0; j < 3; j++) {
                double a = old_fw_play_at(p, i, probes[j]), b = fw_play_at(p, i, probes[j]);
                play_checks++;
                if (!same(a, b)) play_mismatch++;
            }
        }
        for (int k = 0; k < 24; k++) { /* the curve itself, at any h, the two words it returns */
            double h = span(lo - 1e-3, hi + 1e-3), qa, qda, qb, qdb;
            old_fw_play_curve(p, i, h, &qa, &qda);
            fw_play_curve(p, i, h, &qb, &qdb);
            play_checks += 2;
            if (!same(qa, qb)) play_mismatch++;
            if (!same(qda, qdb)) play_mismatch++;
        }
    }
}

static void play_dense(void) {
    fw_play p;
    for (int trial = 0; trial < 800 * 6 / FW_N; trial++) {
        fw_play_init(&p);
        double tag = span(0.0, 5.0), q[FW_N];
        int puts = 1 + (int)(rnd() % 7);
        for (int k = 0; k < puts; k++) {
            /* an out-of-order or repeated tag now and then (rejected by fw_play_put: the state stays) */
            tag = rnd() % 9 == 0 ? tag - spacing() : tag + spacing();
            double local = tag + span(-0.002, 0.002);
            for (int i = 0; i < FW_N; i++) q[i] = span(-2.0, 2.0) * (rnd() % 4 == 0 ? 1e-3 : 1.0);
            fw_play_put(&p, local, tag, q);
            play_state_check(&p);
        }
    }
}

static long can_mismatch, can_checks;
static void can_dense(void) {
    /* every bit count the table holds, and a little past it (fw_bits_secs divides there) */
    for (unsigned nb = 0; nb < 1100; nb++) {
        double a = (double)nb / FW_CAN_RATE, b = fw_bits_secs(nb);
        can_checks++;
        if (!same(a, b)) can_mismatch++;
    }
    /* whole frames: any id, any length, any data (the wire time of each frame the core sends or takes) */
    for (int trial = 0; trial < 200000; trial++) {
        uint16_t id = (uint16_t)(rnd() & 0x7FFU);
        uint8_t dlc = (uint8_t)(rnd() % 16), d[8];
        for (int i = 0; i < 8; i++) d[i] = (uint8_t)rnd();
        double a = (double)fw_can_bits(id, dlc, d) / FW_CAN_RATE;
        double b = fw_bits_secs(fw_can_bits(id, dlc, d));
        can_checks++;
        if (!same(a, b)) can_mismatch++;
    }
}

static long res_mismatch, res_checks;
static void residue_dense(void) {
    static const int every_set[] = {1, 2, 3, 4, 5, 7, 10, 11, 13, 16, 40, 1000, INT_MAX, -1, -3, -10};
    static const int64_t edge[] = {0, 1, 2, 3, 4095, 4096, INT32_MAX, (int64_t)UINT32_MAX - 1, (int64_t)UINT32_MAX, (int64_t)UINT32_MAX + 1,
                                   (int64_t)1 << 40, INT64_MAX, -1, -2, -((int64_t)1 << 40), INT64_MIN + 1};
    for (unsigned e = 0; e < sizeof every_set / sizeof every_set[0]; e++) {
        int every = every_set[e];
        for (int64_t k = 0; k < 20000; k++) {
            res_checks++;
            if (fw_tim_residue(k, every) != k % every) res_mismatch++;
        }
        for (unsigned j = 0; j < sizeof edge / sizeof edge[0]; j++) {
            res_checks++;
            if (fw_tim_residue(edge[j], every) != edge[j] % every) res_mismatch++;
        }
        for (int trial = 0; trial < 200000; trial++) {
            int64_t k = (int64_t)(rnd() >> (rnd() % 64)); /* every magnitude; the top bit set gives a negative count (the fallback) */
            res_checks++;
            if (fw_tim_residue(k, every) != k % every) res_mismatch++;
        }
    }
}

void ut_dblops(void) {
    rng_s = 0x9E3779B97F4A7C15ULL;
    play_dense();
    can_dense();
    residue_dense();
    printf("dblops: %ld playout words, %ld wire times, %ld tick residues; mismatches %ld, %ld, %ld\n", play_checks, can_checks, res_checks,
           play_mismatch, can_mismatch, res_mismatch);
    CHECK(play_checks > 1000000 && can_checks > 200000 && res_checks > 1000000);
    CHECK(play_mismatch == 0);
    CHECK(can_mismatch == 0);
    CHECK(res_mismatch == 0);
}
