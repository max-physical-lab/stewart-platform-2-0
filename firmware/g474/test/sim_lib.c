/* The core as a shared library for the Python parity tests (tests/g474c/): flat C entry points over
 * opaque handles (ctypes), the frames the core sends collected in a ring the test drains. Not firmware. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "fw_core.h"

typedef struct { int bus; uint16_t id; uint8_t dlc; uint8_t d[8]; double t; } sl_out;
#define SL_RING 16384

typedef struct { fw_t fw; sl_out *ring; int head, len, reports; uint32_t lost; } sl_fw;

static bool port_tx(void *ctx, int bus, const fw_frame *fr) {
    sl_fw *s = ctx;
    if (s->len == SL_RING) { s->lost++; return false; }
    sl_out *o = &s->ring[(s->head + s->len++) % SL_RING];
    o->bus = bus; o->id = fr->id; o->dlc = fr->dlc; o->t = s->fw.now;
    memcpy(o->d, fr->d, 8);
    return true;
}

static void port_report(void *ctx) { ((sl_fw *)ctx)->reports++; }

/* cfg: ratio, rpm (0: the machine's), acc, read_hz, pattern, tim_period, tim_phase, isr_margin, sign[6], f5n (0: the default) */
sl_fw *sl_fw_new(const double *c, double now) {
    sl_fw *s = calloc(1, sizeof *s);
    s->ring = calloc(SL_RING, sizeof(sl_out));
    fw_cfg_t cfg;
    fw_cfg_default(&cfg);
    for (int i = 0; i < FW_N && c[0] > 0; i++) cfg.ratio[i] = c[0];
    if (c[1] > 0) cfg.rpm = (int)c[1]; cfg.acc = (int)c[2]; cfg.read_hz = c[3]; cfg.pattern = (int)c[4];
    cfg.tim_period = c[5]; cfg.tim_phase = c[6]; cfg.isr_margin = c[7];
    for (int i = 0; i < FW_N; i++) cfg.sign[i] = c[8 + i];
    cfg.f5n = (int)c[8 + FW_N];
    cfg.prove = false; /* (the bare core's scenarios begin at `on`; the check stroke of an Enable is firmware/g474/test/ut_prove.c's and the app's, sa_set_prove) */
    fw_port p = {s, port_tx, port_report, NULL};
    fw_init(&s->fw, &cfg, &p, now);
    return s;
}
/* the machine this library is built for: v = FW_N, FW_PER_BUS, each drive's ratio */
void sl_machine(double *v) {
    v[0] = FW_N;
    v[1] = FW_PER_BUS;
    for (int i = 0; i < FW_N; i++) v[2 + i] = FW_RATIO_OF(i);
}
void sl_fw_set_cal(sl_fw *s, const double *a, const double *l) { fw_set_cal(&s->fw, a, l); }
void sl_fw_force_state(sl_fw *s, int state) { s->fw.state = (fw_state)state; } /* tests only: the state a command meets (tests/test_powerrules.py) */
void sl_fw_run(sl_fw *s, double now) { fw_run(&s->fw, now); }
void sl_fw_usb(sl_fw *s, double now, const double *q, double tag, int tagged) { fw_usb(&s->fw, now, q, tag, tagged != 0); }
int sl_fw_power(sl_fw *s, double now, int action) { return fw_power(&s->fw, now, action); }
int sl_fw_reboot(sl_fw *s, double now, int leg) { return fw_reboot(&s->fw, now, leg); }
void sl_fw_supply(sl_fw *s, double now, int on) { fw_supply(&s->fw, now, on != 0); }
void sl_fw_can_rx(sl_fw *s, double now, int leg, const uint8_t *d, int dlc, double t_end) {
    fw_can_rx(&s->fw, now, leg, d, (uint8_t)dlc, t_end);
}
void sl_fw_tx_done(sl_fw *s, int bus, double t_end) { fw_tx_done(&s->fw, bus, t_end); }
void sl_fw_bus_busy(sl_fw *s, int bus, double until) { fw_bus_busy(&s->fw, bus, until); }
double sl_fw_next_wake(sl_fw *s) { return fw_next_wake(&s->fw); }
const char *sl_fw_err(sl_fw *s) { return s->fw.err; }
int sl_fw_reports(sl_fw *s) { return s->reports; }

int sl_fw_pop(sl_fw *s, sl_out *o) {
    if (!s->len) return 0;
    *o = s->ring[s->head];
    s->head = (s->head + 1) % SL_RING;
    s->len--;
    return 1;
}

/* the status: t[6], q[6], now, off, state, drive[6], clearable, has_fault, qok, back, pings (26 doubles); the fault text apart */
void sl_core_status(const fw_t *f, double now, double *v, char *fault, int n) {
    fw_status_t st;
    fw_status(f, now, &st);
    for (int i = 0; i < FW_N; i++) { v[i] = st.t[i]; v[6 + i] = st.q[i]; v[16 + i] = st.drive[i]; }
    v[12] = st.now; v[13] = st.off; v[14] = st.state; v[15] = st.clearable; v[22] = st.has_fault; v[23] = st.qok; v[24] = st.back; v[25] = st.pings;
    snprintf(fault, (size_t)n, "%s", st.fault);
}
void sl_fw_status(sl_fw *s, double now, double *v, char *fault, int n) { sl_core_status(&s->fw, now, v, fault, n); }

/* internals the parity tests compare: what 0..: slot_t send_at q qd t_read c target quiet phase period
 * last locked slot_k skips gaps slips asks epoch misses asked read_at; globals (i = 0): tim_next tim_k usb_t
 * booted_mask trip_only relapse braked off */
double sl_core_get(const fw_t *f, int what, int i) {
    const fw_leg *l = &f->leg[i];
    switch (what) {
    case 0: return l->slot_t; case 1: return l->send_at; case 2: return l->q; case 3: return l->qd;
    case 4: return l->t_read; case 5: return l->c; case 6: return l->target; case 7: return l->quiet;
    case 8: return l->tick.phase; case 9: return l->tick.period; case 10: return l->tick.last;
    case 11: return l->tick.locked; case 12: return l->slot_k; case 13: return (double)l->skips;
    case 14: return (double)l->gaps; case 15: return (double)l->slips; case 16: return (double)l->asks;
    case 17: return (double)l->epoch; case 18: return l->misses; case 19: return l->asked;
    case 20: return l->read_at; case 21: return l->enabled; case 22: return l->tripped; case 23: return l->tick.good;
    case 24: return l->rw0; case 25: return l->rw1; case 26: return l->read_slot; case 27: return l->acq_hold;
    case 28: return l->want; case 29: return l->boot;
    case 100: return f->tim_next; case 101: return (double)f->tim_k; case 102: return f->usb_t;
    case 103: return f->booted_mask; case 104: return f->trip_only; case 105: return f->relapse;
    case 106: return f->braked; case 107: return f->play.off; case 108: return f->play.count;
    case 109: return f->bus[i].free; case 110: return f->f5_clipped; case 111: return f->stray;
    case 112: return f->state; case 113: return fw_next_wake(f);
    }
    return NAN;
}

double sl_fw_get(sl_fw *s, int what, int i) { return sl_core_get(&s->fw, what, i); }

/* ---- the pieces alone ---- */
fw_play *sl_play_new(void) { fw_play *p = calloc(1, sizeof *p); fw_play_init(p); return p; }
void sl_play_put(fw_play *p, double local, double tag, const double *q) { fw_play_put(p, local, tag, q); }
double sl_play_at(fw_play *p, int i, double local) { return fw_play_at(p, i, local); }
void sl_play_reset(fw_play *p) { fw_play_reset(p); }
double sl_play_get(fw_play *p, int what) { return what == 0 ? p->off : what == 1 ? p->seen : p->count; }

fw_tick *sl_tick_new(double nominal) { fw_tick *t = calloc(1, sizeof *t); fw_tick_init(t, nominal); return t; }
void sl_tick_sample(fw_tick *t, double x) { fw_tick_sample(t, x); }
void sl_tick_reset(fw_tick *t) { fw_tick_reset(t); }
void sl_tick_confirm(fw_tick *t, double lo, double hi) { fw_tick_confirm(t, lo, hi); }
void sl_tick_known(fw_tick *t, double tick, double period, double local) { fw_tick_known(t, tick, period, local); }
double sl_tick_get(fw_tick *t, int what) {
    switch (what) {
    case 0: return t->phase; case 1: return t->period; case 2: return t->last; case 3: return t->good;
    case 4: return t->locked; case 5: return t->len; case 6: return t->wild; default: return NAN;
    }
}
int sl_tick_fresh(fw_tick *t, double local) { return fw_tick_fresh(t, local); }
int64_t sl_tick_index(fw_tick *t, double local) { return fw_tick_index(t, local); }
double sl_tick_time(fw_tick *t, int64_t k) { return fw_tick_time(t, k); }
void sl_tick_samples(fw_tick *t, double *n, double *x) { /* oldest first: the window is a ring from `head` */
    for (int j = 0; j < t->len; j++) {
        n[j] = t->n[(t->head + j) % FW_WINDOW];
        x[j] = t->x[(t->head + j) % FW_WINDOW];
    }
}

/* ---- the frames ---- */
int sl_f5(int id, int rpm, int acc, int counts, uint8_t *out) {
    fw_frame f; can42d_f5(&f, (uint8_t)id, (uint16_t)rpm, (uint8_t)acc, counts); memcpy(out, f.d, 8); return f.dlc;
}
int sl_make(int id, const uint8_t *payload, int n, uint8_t *out) {
    fw_frame f; can42d_make(&f, (uint8_t)id, payload, (uint8_t)n); memcpy(out, f.d, 8); return f.dlc;
}
int sl_stall(int id, int on, int time_units, int err, uint8_t *out) {
    fw_frame f; can42d_stall(&f, (uint8_t)id, on != 0, (uint16_t)time_units, (uint16_t)err); memcpy(out, f.d, 8); return f.dlc;
}
int sl_silence(int id, unsigned ms, uint8_t *out) {
    fw_frame f; can42d_silence(&f, (uint8_t)id, ms); memcpy(out, f.d, 8); return f.dlc;
}
int sl_cfg_read(int id, int code, int sub, uint8_t *out) {
    fw_frame f; can42d_cfg_read(&f, (uint8_t)id, (uint8_t)code, sub); memcpy(out, f.d, 8); return f.dlc;
}
long long sl_quant(double x) { return can42d_quant(x); }
