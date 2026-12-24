/* The firmware's own admission of a TARGET (fw_admit.c, compiled unchanged): state ON, identity calibration. fw_fail only latches. */
#include <math.h>
#include <stdlib.h>
#include <string.h>
#include <stdio.h>
#include "fw_core.h"
#include "fw_log.h"
void fw_fail(fw_t *f, const char *why, bool trip) { (void)trip; if (f->state != FW_FAULT) snprintf(f->err, sizeof f->err, "%s", why); f->state = FW_FAULT; }
double fw_motor(const fw_t *f, int i, double q) { return f->cfg.sign[i] * (f->cfg.ratio * (q - f->leg[i].c)); }
void fw_legs_str(char *o, size_t n, unsigned m) { (void)m; if (n) o[0] = 0; }
int fw_log_error(char *o, size_t n, const char *m) { return snprintf(o, n, "%s", m); }
void fw_quiet_note(fw_t *f, double ms) { (void)f; (void)ms; }
void *judge_new(void) { fw_t *f = calloc(1, sizeof *f); return f; }
void judge_free(void *p) { free(p); }
void judge_enable(void *p, const double *q) {
    fw_t *f = p; memset(f, 0, sizeof *f);
    f->state = FW_ON; f->qok_mask = FW_ALL_LEGS; f->cfg.ratio = 16; fw_play_init(&f->play);
    for (int i = 0; i < FW_N; i++) { f->cfg.sign[i] = 1; f->leg[i].q = q[i]; }
    fw_admit_reset(f);
}
/* 0 taken, 1 dropped late, 2 fault */
int judge_frame(void *p, double tag, const float *q32) {
    fw_t *f = p; double q[FW_N];
    for (int i = 0; i < FW_N; i++) q[i] = q32[i];
    if (f->state != FW_ON) return 2;
    bool ok = fw_usb(f, tag + 0.002, q, tag, true);
    return f->state == FW_FAULT ? 2 : ok ? 0 : 1;
}
unsigned judge_slewed(void *p) { return ((fw_t *)p)->usb_slewed; }
const char *judge_why(void *p) { return ((fw_t *)p)->err; }
