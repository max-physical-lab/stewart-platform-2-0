/* The USB side as a shared library for the Python parity tests (tests/test_g474c_wire.py, tests/test_g474c_app.py): the codec
 * alone (status/reply encoders, a stream decoder) and the whole fw_app over flat calls, its CAN frames in a ring and
 * its USB bytes in a buffer the test drains. Not firmware. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "fw_app.h"
#include "fw_diag.h"

/* ---- the codec alone ---- */
size_t sw_status(uint8_t *out, int seq, const double *t, const double *q, double now, double off, int state, const int *drives,
                 int clearable, int has_fault, const char *fault, uint32_t fw_id, uint32_t cfg, int tgt, int ack, int qok, int back, int pings) {
    fw_status_t s;
    memset(&s, 0, sizeof s);
    for (int i = 0; i < FW_N; i++) { s.t[i] = t[i]; s.q[i] = q[i]; s.drive[i] = drives[i]; }
    s.qok = (unsigned)qok; s.back = (unsigned)back; s.pings = pings != 0; s.now = now; s.off = off; s.state = state; s.clearable = clearable != 0; s.has_fault = has_fault != 0;
    snprintf(s.fault, sizeof s.fault, "%s", fault);
    return fw_wire_status(out, (uint16_t)seq, &s, fw_id, cfg, (uint16_t)tgt, (uint16_t)ack);
}

size_t sw_reply(uint8_t *out, int seq, int ok, const char *text) { return fw_wire_reply(out, (uint16_t)seq, ok != 0, text); }

size_t sw_auxline(uint8_t *out, int seq, const char *body) { return fw_wire_auxline(out, (uint16_t)seq, body); }

/* FANST: the firmware's own encoder; fan = level, pm, duty, kick */
size_t sw_fanst(uint8_t *out, int seq, const uint32_t *fan) {
    fw_fan_state f = {(uint16_t)fan[0], (uint16_t)fan[1], (uint16_t)fan[2], (uint8_t)fan[3]};
    return fw_wire_fanst(out, (uint16_t)seq, &f);
}

/* LIGHTST: the firmware's own encoder */
size_t sw_lightst(uint8_t *out, int seq, int level) { return fw_wire_lightst(out, (uint16_t)seq, (uint16_t)level); }

/* MPWRST: the firmware's own encoder; st = on, ms, dwell_ms */
size_t sw_mpwrst(uint8_t *out, int seq, const uint32_t *st) {
    fw_mpwr_state m = {(uint8_t)st[0], st[1], (uint16_t)st[2]};
    return fw_wire_mpwrst(out, (uint16_t)seq, &m);
}

/* FDIAG: the firmware's own encoder; h = n, leg, end, hold, then each register's code and length; v = t, done, command, read, origin, then each
 * register's asked and answered (s, NaN none); data = 6 bytes a register */
size_t sw_fdiag(uint8_t *out, const int *h, const double *v, const uint8_t *data) {
    fw_diagrec d = {.n = (uint16_t)h[0], .leg = (uint8_t)h[1], .end = (uint8_t)h[2], .hold = (uint8_t)h[3],
                    .t = v[0], .done = v[1], .cmd = v[2], .read = v[3], .origin = v[4]};
    for (int k = 0; k < DG_END - 1; k++) {
        fw_dread *x = &d.rd[k];
        x->code = (uint8_t)h[4 + 2 * k];
        x->n = (uint8_t)h[5 + 2 * k];
        x->asked = v[5 + 2 * k];
        x->answered = v[6 + 2 * k];
        memcpy(x->data, data + 6 * k, sizeof x->data);
    }
    return fw_wire_fdiag(out, &d);
}

/* HEALTH: the firmware's own encoder. c = f5_deferred, f5_clipped, stray, bad_crc, tx_refused, then asks, misses, skips, slips,
 * giveups (FW_N each); ec = tec[2], rec[2]; aux = the ESP link's bytes, good, bad, uart_err, gaps, last_seq, age_ms; fan = level, pm, duty, kick;
 * mpwr = on, ms, dwell_ms; amb_mask, amb_tenths = the ambiguity tail (wire rev 3: bit i = leg i refused, its Δ in tenths); down = the downlink
 * frames dropped: bad COBS, bad CRC, overrun, other; quiet = the host-silence tail: episodes, now, longest ms;
 * tgt = the TARGET drops: late, rejected, slewed (#1158). */
size_t sw_health(uint8_t *out, int seq, const uint32_t *c, const uint8_t *ec, int reset, uint32_t up_ms, const int16_t *turns, uint32_t turns_crc,
                 const uint32_t *aux, const uint32_t *fan, const uint32_t *mpwr, uint32_t amb_mask, const int16_t *amb_tenths, const uint32_t *down, const uint32_t *quiet, const uint32_t *tgt) {
    fw_health_t h;
    memset(&h, 0, sizeof h);
    h.f5_deferred = c[0]; h.f5_clipped = c[1]; h.stray = c[2]; h.bad_crc = c[3]; h.tx_refused = c[4];
    for (int i = 0; i < FW_N; i++) {
        h.asks[i] = c[5 + i]; h.misses[i] = c[5 + FW_N + i]; h.skips[i] = c[5 + 2 * FW_N + i];
        h.slips[i] = c[5 + 3 * FW_N + i]; h.giveups[i] = c[5 + 4 * FW_N + i];
    }
    h.tec[0] = ec[0]; h.tec[1] = ec[1]; h.rec[0] = ec[2]; h.rec[1] = ec[3];
    h.reset = (uint8_t)reset; h.up_ms = up_ms;
    for (int i = 0; i < FW_N; i++) h.turns[i] = turns[i];
    h.turns_crc = turns_crc;
    h.aux_bytes = aux[0]; h.aux_good = aux[1]; h.aux_bad = aux[2]; h.aux_uart_err = aux[3]; h.aux_gaps = aux[4];
    h.aux_last_seq = aux[5]; h.aux_age_ms = aux[6];
    h.fan.level = (uint16_t)fan[0]; h.fan.pm = (uint16_t)fan[1]; h.fan.duty = (uint16_t)fan[2]; h.fan.kick = (uint8_t)fan[3];
    h.mpwr.on = (uint8_t)mpwr[0]; h.mpwr.ms = mpwr[1]; h.mpwr.dwell_ms = (uint16_t)mpwr[2];
    h.amb_mask = (uint8_t)amb_mask;
    for (int i = 0; i < FW_N; i++) h.amb_tenths[i] = amb_tenths[i];
    h.down_cobs = down[0]; h.down_crc = down[1]; h.down_overrun = down[2]; h.down_other = down[3];
    h.quiet_n = quiet[0]; h.quiet_now = (uint8_t)quiet[1]; h.quiet_max_ms = (uint16_t)quiet[2];
    h.tgt_late = tgt[0]; h.tgt_rejected = tgt[1]; h.tgt_slewed = tgt[2]; /* (#1158) */
    return fw_wire_health(out, (uint16_t)seq, &h);
}

/* ORIGIN is a G474 down frame: the firmware only reads it, so its bytes are framed here (type, seq, six turns, the CRC of
 * those, COBS, 0x00) from the layout in fw_wire.h, with the firmware's own CRC and COBS. */
size_t sw_origin(uint8_t *out, int seq, const int16_t *turns) {
    uint8_t body[1 + 2 + 2 * FW_N + 2];
    const size_t n = 1 + 2 + 2 * FW_N;
    body[0] = WT_ORIGIN;
    body[1] = (uint8_t)(seq & 0xFF);
    body[2] = (uint8_t)((seq >> 8) & 0xFF);
    for (int i = 0; i < FW_N; i++) {
        uint16_t u = (uint16_t)turns[i];
        body[3 + 2 * i] = (uint8_t)(u & 0xFF);
        body[4 + 2 * i] = (uint8_t)(u >> 8);
    }
    uint16_t crc = fw_crc16(body, n);
    body[n] = (uint8_t)(crc & 0xFF);
    body[n + 1] = (uint8_t)(crc >> 8);
    size_t k = fw_cobs_encode(body, n + 2, out);
    out[k++] = 0;
    return k;
}

typedef struct { int32_t type, seq, action, leg; int64_t tag_us; float q[FW_N]; uint8_t addr[FW_N]; int8_t sign[FW_N]; int16_t turns[FW_N]; uint16_t current[FW_N]; uint8_t ref_mask; float q_ref[FW_N]; char aux[FW_AUX_TEXT + 1]; uint16_t fan_level, light_level; uint8_t mpwr_level; uint32_t epoch; } sw_msg;

/* a fresh deframer over `in`: the messages (up to `max`), then its counters */
int sw_decode(const uint8_t *in, size_t n, sw_msg *out, int max, uint32_t *frames, uint32_t *bad) {
    fw_deframer *d = calloc(1, sizeof *d);
    int k = 0;
    fw_down m;
    for (size_t i = 0; i < n; i++)
        if (fw_deframer_push(d, in[i], &m) && k < max) {
            sw_msg *o = &out[k++];
            o->type = m.type; o->seq = m.seq; o->action = m.action; o->leg = m.leg; o->tag_us = m.tag_us;
            memcpy(o->q, m.q, sizeof o->q); memcpy(o->addr, m.addr, sizeof o->addr);
            memcpy(o->sign, m.sign, sizeof o->sign); memcpy(o->turns, m.turns, sizeof o->turns); memcpy(o->current, m.current, sizeof o->current);
            o->ref_mask = m.ref_mask; memcpy(o->q_ref, m.q_ref, sizeof o->q_ref); memcpy(o->aux, m.aux, sizeof o->aux); o->fan_level = m.fan_level; o->light_level = m.light_level; o->mpwr_level = m.mpwr_level; o->epoch = m.epoch;
        }
    *frames = d->frames; *bad = d->bad;
    free(d);
    return k;
}

/* ---- the whole app ---- */
typedef struct { int bus; uint16_t id; uint8_t dlc; uint8_t d[8]; double t; } sa_out;
#define SA_RING 16384
#define SA_UP 65536
#define SA_AUX 512 /* USART3's TX ring (hal_aux.c TX_RING) */
#define SA_CHUNK 512 /* bytes one USB transfer takes (usb_cdc.c chunk) */

typedef struct {
    fw_app app;
    sa_out *ring;
    int head, len;
    uint8_t *up;
    size_t up_n;
    char console[4096];
    size_t console_n;
    fw_hist hist;      /* the console's last lines: what LOG! dumps (the board's hal_uart.c keeps the same ring) */
    fw_word log_w;     /* the LOG! word on the link (the board's usb_link.c matches it the same way) */
    int reset;         /* this boot's reset cause (fw_reset): LOG! reports it */
    uint32_t usb_n;    /* USB packets in: the board's usb_n */
    bool busy;
    bool status_waits; /* a STATUS taken while the endpoint was busy, still behind it: another is refused (usb_cdc.c status_at) */
    uint32_t lost, up_lost;
    size_t room;  /* bytes the port's TX ring has free (sa_set_room: the emulator's ring less what it holds; usb_cdc.c ring) */
    uint8_t ec[2][2];  /* per bus: TEC, REC as the HEALTH frame reads them (0: the mock's; sa_set_ec sets them) */
    int depth, fifo[2], refused;  /* the port's TX FIFO (0: no limit, none reported done: the Python mirror's world): frames queued, not yet on the wire, by bus */
    char aux[SA_AUX];  /* bytes to the ESP not yet taken (sa_aux_out): USART3's transmit buffer (hal_aux.c), its size the board's */
    size_t aux_n;
    int fan_pm;        /* the fan's PWM duty the core last gave the port (fw_app_port.fan_pwm), per mille: what the pin does */
    uint32_t fan_calls; /* how many times it was given */
    bool mpwr_on;       /* the motor supply's switch as the core last gave the port (fw_app_port.mpwr_set): what the pin does */
    uint32_t mpwr_calls;
} sa;

static bool can_tx(void *ctx, int bus, const fw_frame *fr) {
    sa *s = ctx;
    if (s->len == SA_RING) { s->lost++; return false; }
    if (s->depth && s->fifo[bus] >= s->depth) { s->refused++; return false; } /* full: the frame is not queued (hal_can.c hal_can_tx) */
    s->fifo[bus]++;
    sa_out *o = &s->ring[(s->head + s->len++) % SA_RING];
    o->bus = bus; o->id = fr->id; o->dlc = fr->dlc; o->t = s->app.core.now;
    memcpy(o->d, fr->d, 8);
    return true;
}

static bool usb_write(void *ctx, const uint8_t *p, size_t n, bool droppable) {
    sa *s = ctx;
    /* a STATUS leaves in the next transfer (this pass's bytes, at most one 512-byte chunk) or not at all, and never queues behind a STATUS */
    if ((droppable && (s->status_waits || s->up_n + n > SA_CHUNK)) || s->up_n + n > s->room) { s->up_lost += !droppable; return false; }
    memcpy(s->up + s->up_n, p, n);
    s->up_n += n;
    if (droppable) s->status_waits = s->busy;
    return true;
}

static bool aux_write(void *ctx, const char *p, size_t n) {
    sa *s = ctx;
    if (s->aux_n + n > SA_AUX) return false; /* full: nothing of it sent (fw_app_port.aux_write) */
    memcpy(s->aux + s->aux_n, p, n);
    s->aux_n += n;
    return true;
}

static void fan_pwm(void *ctx, int pm) {
    sa *s = ctx;
    s->fan_pm = pm;
    s->fan_calls++;
}

static void mpwr_set(void *ctx, bool on) {
    sa *s = ctx;
    s->mpwr_on = on;
    s->mpwr_calls++;
}

static void can_ec(void *ctx, int bus, uint8_t *tec, uint8_t *rec) {
    const sa *s = ctx;
    *tec = s->ec[bus][0]; *rec = s->ec[bus][1];
}

static void console(void *ctx, const char *line) {
    sa *s = ctx;
    size_t n = strlen(line);
    fw_hist_put(&s->hist, line, n);
    if (s->console_n + n < sizeof s->console) { memcpy(s->console + s->console_n, line, n); s->console_n += n; }
}

/* cfg: ratio (0: the machine's), rpm, acc, read_hz, pattern, tim_period, tim_phase, isr_margin, fw_id, fifo depth (0: unbounded), drives_switched */
sa *sa_new(const double *c, double now, int reset) {
    sa *s = calloc(1, sizeof *s);
    s->reset = reset;
    s->log_w = (fw_word){"LOG!\n", 5, 0};
    s->ring = calloc(SA_RING, sizeof(sa_out));
    s->up = malloc(SA_UP);
    s->room = SA_UP;
    fw_cfg_t cfg;
    fw_cfg_default(&cfg);
    for (int i = 0; i < FW_N && c[0] > 0; i++) cfg.ratio[i] = c[0];
    cfg.rpm = (int)c[1]; cfg.acc = (int)c[2]; cfg.read_hz = c[3]; cfg.pattern = (int)c[4];
    cfg.tim_period = c[5]; cfg.tim_phase = c[6]; cfg.isr_margin = c[7]; cfg.fw_id = (uint32_t)c[8];
    s->depth = (int)c[9];
    cfg.drives_switched = c[10] != 0; /* the emulator's start: dark until the motor supply is on (#512), or fed past its switch (--powered) */
    fw_app_port io = {s, can_tx, usb_write, console, can_ec, NULL, fan_pwm, mpwr_set, NULL};
    fw_app_init(&s->app, &cfg, &io, (fw_reset)reset, now);
    return s;
}
/* The whole state as bytes (the emulator keeps it picklable as bytes, host/emu/applib.py AppC): the struct, its CAN ring, its uplink buffer. sa_load
 * puts them into an object sa_new made with the same cfg, keeping that object's own pointers (the port's and the app's ctx and
 * functions, the ring, the buffer, the LOG! word's text): a library loaded at another address since. Same build only (its layout). */
size_t sa_state_size(void) { return sizeof(sa) + SA_RING * sizeof(sa_out) + SA_UP; }
void sa_save(const sa *s, uint8_t *b) {
    memcpy(b, s, sizeof *s);
    memcpy(b + sizeof *s, s->ring, SA_RING * sizeof(sa_out));
    memcpy(b + sizeof *s + SA_RING * sizeof(sa_out), s->up, SA_UP);
}
void sa_load(sa *s, const uint8_t *b) {
    sa_out *ring = s->ring;
    uint8_t *up = s->up;
    const char *word = s->log_w.word;
    fw_app_port io = s->app.io;
    fw_port port = s->app.core.port;
    memcpy(s, b, sizeof *s);
    s->ring = ring; s->up = up; s->log_w.word = word; s->app.io = io; s->app.core.port = port;
    memcpy(ring, b + sizeof *s, SA_RING * sizeof(sa_out));
    memcpy(up, b + sizeof *s + SA_RING * sizeof(sa_out), SA_UP);
}
/* The ESP32-C3 on USART3 (host/emu/espwire.py): `on` attaches it (the port's aux_write; off, as sa_new makes it: AUX is refused, as a machine with no link).
 * sa_aux_rx: the ESP's bytes in; sa_aux_out: the bytes the G474 wrote for it since the last call. */
void sa_set_aux(sa *s, int on) { s->app.io.aux_write = on ? aux_write : NULL; }
void sa_aux_rx(sa *s, double now, const uint8_t *p, size_t n) {
#if FW_ESP
    fw_app_aux_rx(&s->app, now, p, n, 0);
#endif
}
size_t sa_aux_out(sa *s, char *out, size_t cap) {
    size_t n = s->aux_n < cap ? s->aux_n : cap;
    memcpy(out, s->aux, n);
    memmove(s->aux, s->aux + n, s->aux_n - n);
    s->aux_n -= n;
    return n;
}
void sa_set_cal(sa *s, const double *a, const double *l) { fw_set_cal(&s->app.core, a, l); }
/* LOG!: the board's text (firmware/g474/core/fw_diag.c) from the emulator's own state. The fields it does not model are 0 or empty; nothing is made up.
 * The board writes the same text in 128-byte chunks (usb_link.c). */
static void log_word(sa *s) {
    static char text[FW_DIAG_TEXT_N];
    fw_diag d = {0};
    d.usb_n = s->usb_n;
    d.boot_reset = s->reset;
    d.boot_note = "";   /* the boot's note (hal_stall.c): not modelled here */
    d.boot_note2 = "";
    d.hist = &s->hist;
    size_t m = fw_diag_log(&d, s->app.core.leg, FW_N, text, sizeof text);
    for (size_t o = 0; o < m; o += 128) usb_write(s, (const uint8_t *)text + o, m - o < 128 ? m - o : 128, false);
}

/* the link's bytes: the console words first (the board's dfu_watch, usb_link.c: the same order), then the core; the packet counts after */
void sa_rx(sa *s, double now, const uint8_t *p, size_t n) {
    for (size_t i = 0; i < n; i++)
        if (fw_word_feed(&s->log_w, p[i])) log_word(s);
    fw_app_rx(&s->app, now, p, n);
    s->usb_n++;
}
void sa_run(sa *s, double now) { fw_run(&s->app.core, now); }
void sa_can_rx(sa *s, double now, int leg, const uint8_t *d, int dlc, double t_end) {
    fw_can_rx(&s->app.core, now, leg, d, (uint8_t)dlc, t_end);
}
void sa_bus_busy(sa *s, int bus, double until) { fw_bus_busy(&s->app.core, bus, until); }
/* a frame left the FIFO: its last bit is on the wire at t_end (the port's TX event, hal_can.c) */
void sa_tx_done(sa *s, int bus, double t_end) {
    if (s->fifo[bus] > 0) s->fifo[bus]--;
    fw_tx_done(&s->app.core, bus, t_end);
}
/* the port's stuck-frame watchdog cancelled what was in the FIFO (hal_can_irq.c lose_queued, then hal_can_watch): the caller reports every frame
 * lost first (an F7 goes again into the emptied FIFO, a lost 0x92 faults), then takes each out of the core's wire book */
void sa_tx_lost(sa *s, double now, int bus, int id, const uint8_t *d, int dlc) {
    fw_frame fr = {.id = (uint16_t)id, .dlc = (uint8_t)dlc};
    memcpy(fr.d, d, (size_t)dlc);
    if (s->fifo[bus] > 0) s->fifo[bus]--;
    fw_tx_lost(&s->app.core, now, bus, &fr);
}
void sa_tx_cancelled(sa *s, double now, int bus) { fw_tx_cancelled(&s->app.core, now, bus); }
void sa_set_busy(sa *s, int busy) {
    s->busy = busy != 0;
    if (!s->busy) s->status_waits = false; /* the endpoint took what waited */
}
void sa_set_room(sa *s, int room) { s->room = room < 0 ? 0 : (size_t)room < SA_UP ? (size_t)room : SA_UP; }
/* off: an Enable is on without its check stroke (firmware/g474/core/fw_prove.c), for a start that is a machine already on */
void sa_set_prove(sa *s, int on) { s->app.core.cfg.prove = on != 0; }
void sa_set_ec(sa *s, int bus, int tec, int rec) { s->ec[bus][0] = (uint8_t)tec; s->ec[bus][1] = (uint8_t)rec; }
double sa_next_wake(sa *s) { return fw_next_wake(&s->app.core); }

int sa_pop(sa *s, sa_out *o) {
    if (!s->len) return 0;
    *o = s->ring[s->head];
    s->head = (s->head + 1) % SA_RING;
    s->len--;
    return 1;
}

size_t sa_up(sa *s, uint8_t *out, size_t cap) { /* the USB bytes written since the last call */
    size_t n = s->up_n < cap ? s->up_n : cap;
    memcpy(out, s->up, n);
    memmove(s->up, s->up + n, s->up_n - n);
    s->up_n -= n;
    return n;
}

size_t sa_console(sa *s, char *out, size_t cap) {
    size_t n = s->console_n < cap - 1 ? s->console_n : cap - 1;
    memcpy(out, s->console, n);
    out[n] = 0;
    s->console_n = 0;
    return n;
}

/* counters: status_sent status_dropped targets powers configs bad_frames cfg_crc state up_lost; legs: q c drive */
extern double sl_core_get(const fw_t *f, int what, int i);
extern void sl_core_status(const fw_t *f, double now, double *v, char *fault, int n);
double sa_core_get(sa *s, int what, int i) { return sl_core_get(&s->app.core, what, i); }
void sa_core_status(sa *s, double now, double *v, char *fault, int n) { sl_core_status(&s->app.core, now, v, fault, n); }
double sa_get(sa *s, int what, int i) { /* app counters */
    const fw_app *a = &s->app;
    switch (what) {
    case 0: return a->status_sent; case 1: return a->status_dropped; case 2: return a->targets; case 3: return a->powers;
    case 4: return a->configs; case 5: return a->bad_frames; case 6: return a->core.cfg_crc; case 7: return a->core.state;
    case 8: return s->up_lost; case 9: return a->core.leg[i].q; case 10: return a->core.leg[i].c;
    case 11: return a->core.leg[i].drive; case 12: return a->core.booted_mask; case 13: return a->core.leg[i].t_read; case 14: return a->ack;
    case 15: return a->core.usb_slewed; case 16: return a->core.usb_late; case 17: return a->core.adopted_mask;
    case 18: return a->core.qok_mask; case 19: return a->core.leg[i].cmd; case 20: return s->refused;
    case 21: return s->fan_pm; case 22: return s->fan_calls;
    case 23: return s->mpwr_on; case 24: return s->mpwr_calls; case 25: return a->core.usb_accel;
    }
    return NAN;
}
