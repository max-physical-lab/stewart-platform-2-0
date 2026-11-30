/* One drive's tick as the G474 fits it from the replies to its reads (balance/tickfit.py Tick;
 * g474-delivery §3): a least-squares line x = a + P n over the last WINDOW samples. */
#ifndef FW_TICK_H
#define FW_TICK_H
#include "fw_cfg.h"

typedef struct {
    double phase, period, nominal, last; /* G474 s: the anchor tick, the period, the nominal, the last sample */
    double low;                          /* s (<= 0): the window's lower envelope below the least-squares line: the tick itself (see fw_tick_sample) */
    double nref, tref, sn, sy, snn, sny; /* the fit's running sums of n - nref and t - tref (balance/tickfit.py) */
    int32_t good, locked, len, head;     /* head: where the oldest sample is in the ring n[], x[] */
    int32_t wild;                        /* off-lock samples in a row (FW_LOST_N of them: a slip) */
    uint32_t v;                          /* counts the fit's changes */
    uint32_t epoch;                      /* counts its restarts (fw_tick_reset): tick counts n are comparable within one */
    uint32_t st_n, st_h[6];              /* diagnostics (kept across restarts): samples, and |error| against the fit by bin: <10 <20 <50 <100 <200 >=200 us */
    double n[FW_WINDOW], x[FW_WINDOW];   /* the ring of samples: tick counts from the anchor, their times */
} fw_tick;

void fw_tick_init(fw_tick *t, double nominal);
void fw_tick_reset(fw_tick *t);
void fw_tick_sample(fw_tick *t, double tick);                /* a tick seen: the reply's first bit less REPLY_C */
void fw_tick_confirm(fw_tick *t, double lo, double hi);      /* a reply that waited for the bus: the tick lies in [lo, hi] */
void fw_tick_known(fw_tick *t, double tick, double period, double local);
static inline bool fw_tick_fresh(const fw_tick *t, double local) { return t->locked && local - t->last < FW_STALE; }
int64_t fw_tick_index(const fw_tick *t, double local);       /* the first tick at or after local, from the anchor */
static inline double fw_tick_time(const fw_tick *t, int64_t k) { return t->phase + t->low + (double)k * t->period; }
#endif
