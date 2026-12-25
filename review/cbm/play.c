/* The board's own playout (fw_play.c, compiled unchanged), its last frame's tag as the time 0 of what is asked. */
#include <math.h>
#include <stdlib.h>
#include "fw_cfg.h"
#include "fw_play.h"
void *play_new(void) { fw_play *p = calloc(1, sizeof *p); fw_play_init(p); return p; }
void play_free(void *p) { free(p); }
void play_reset(void *p) { fw_play_reset(p); }
void play_put(void *p, double tag, const double *q) { fw_play_put(p, tag, tag, q); }
/* what the drives are asked `after` s past the last frame's arrival */
void play_at(const void *p, double now, double *q) { for (int i = 0; i < FW_N; i++) q[i] = fw_play_at(p, i, now - FW_LAG); }
