/* A core with the frames it sends collected, for the C unit tests that need no drive at all (the drives'
 * behaviour is the Python co-simulation's job, tests/test_g474c_cosim.py). */
#ifndef UT_WORLD_H
#define UT_WORLD_H
#include "fw_core.h"

#define UW_MAX 65536 /* frames kept: a held machine sends ~5000 a second; a full log refuses the port's frames, as a full FIFO does */

typedef struct {
    fw_t f;
    fw_frame fr[UW_MAX];
    int bus[UW_MAX];
    double t[UW_MAX];
    int n, reports;
    double now;
    bool refuse;   /* the port's TX FIFO is full: can_tx says so and the frame is not queued */
} uw;

static inline bool uw_tx(void *c, int bus, const fw_frame *fr) {
    uw *w = c;
    if (w->n == UW_MAX || w->refuse) return false;
    w->fr[w->n] = *fr;
    w->bus[w->n] = bus;
    w->t[w->n++] = w->now;
    return true;
}

static inline void uw_report(void *c) { ((uw *)c)->reports++; }

static inline void uw_init_cfg(uw *w, bool hardened) {
    fw_cfg_t cfg;
    fw_port p = {w, uw_tx, uw_report, NULL};
    w->n = w->reports = 0;
    w->now = 0.0;
    w->refuse = false;
    fw_cfg_default(&cfg);
    cfg.hardened = hardened; /* the unit tests of the unhardened core are the Python model's; hardened ones say so */
    fw_init(&w->f, &cfg, &p, 0.0);
}

static inline void uw_init(uw *w) { uw_init_cfg(w, false); }

static inline void uw_run(uw *w, double until) { /* 0.1 ms steps, the plant's */
    for (; w->now < until; w->now += 1e-4) fw_run(&w->f, w->now);
}

static inline void uw_identity_cal(uw *w) {
    static const double zero[FW_N];
    fw_set_cal(&w->f, zero, zero);
}
#endif
