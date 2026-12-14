/* The host's crank angles as a trajectory in time (g474-delivery §2). */
#ifndef FW_PLAY_H
#define FW_PLAY_H
#include "fw_cfg.h"

typedef struct {
    int count;            /* frames held, 0..3 */
    double off;           /* G474 local - host time, the leaky minimum of arrival - tag (NaN: none yet) */
    double seen;          /* local s of the last frame */
    double tag[3];        /* host time of each, oldest first */
    double q[3][FW_N];    /* crank rad */
} fw_play;

void fw_play_init(fw_play *p);
void fw_play_reset(fw_play *p);                                     /* forget the frames (off and seen stay) */
void fw_play_put(fw_play *p, double local, double tag, const double *q);
/* how much later than the least latency a frame the host made at `tag` arrives at `local` (NaN: no offset held yet) */
static inline double fw_play_age(const fw_play *p, double local, double tag) { return local - tag - p->off; }
static inline bool fw_play_on(const fw_play *p) { return p->count > 0; }
/* the curve through the frames at host time h: drive i's angle and rate (Playout._curve) */
void fw_play_curve(const fw_play *p, int i, double h, double *q, double *qd);
/* drive i's angle at G474 time `local` (Playout.at) */
double fw_play_at(const fw_play *p, int i, double local);
#endif
