/* The motor supply's switch (firmware/g474/core/fw_mpwr.c, and the app's MPWR path in fw_app.c): OFF at the boot, OFF accepted in every state, ON only after the
 * off-dwell (FW_MPWR_DWELL_S) from the moment it went off (or the boot), ON idempotent, a refused level or ON within the dwell changes nothing and is a REPLY ok=0;
 * an OFF that switches the supply off is the no-reply fault (qok cleared, the crank angle kept as q_ref); the pin is given the state when the core says so, and
 * the answer (MPWRST) carries the state, the ms since it changed and the dwell left. */
#include "fw_cfg.h"
#include "ut.h"
#if FW_N == 6
#include <math.h>
#include <string.h>

#include "fw_app.h"
#include "ut.h"

typedef struct {
    fw_app a;
    uint8_t out[128][FW_WIRE_OUT];
    size_t len[128];
    int nout;
    bool pin[32];   /* every level the port was given, in order */
    int npin;
} rig;

static rig r;

static bool can_tx(void *ctx, int bus, const fw_frame *f) { (void)ctx; (void)bus; (void)f; return true; }
static bool usb_write(void *ctx, const uint8_t *p, size_t n, bool droppable) {
    rig *x = ctx;
    (void)droppable;
    if (x->nout < 128) memcpy(x->out[x->nout], p, n), x->len[x->nout] = n;
    x->nout++;
    return true;
}
static void can_ec(void *ctx, int bus, uint8_t *tec, uint8_t *rec) { (void)ctx; (void)bus; *tec = *rec = 0; }
static void mpwr_set(void *ctx, bool on) {
    rig *x = ctx;
    if (x->npin < 32) x->pin[x->npin] = on;
    x->npin++;
}

static void start(void) {
    memset(&r, 0, sizeof r);
    fw_cfg_t cfg;
    fw_cfg_default(&cfg);
    fw_app_port io = {&r, can_tx, usb_write, NULL, can_ec, NULL, NULL, mpwr_set, NULL};
    fw_app_init(&r.a, &cfg, &io, FW_RESET_POWER, 10.0);
}

/* an MPWR frame (type 0x07, seq u16, level u8), COBS and CRC framed as the host frames it */
static void send_mpwr(double now, uint16_t seq, uint8_t level) {
    uint8_t body[4 + 2], f[32];
    body[0] = WT_MPWR;
    memcpy(body + 1, &seq, 2);
    body[3] = level;
    uint16_t crc = fw_crc16(body, 4);
    memcpy(body + 4, &crc, 2);
    size_t k = fw_cobs_encode(body, 6, f);
    f[k++] = 0;
    fw_app_rx(&r.a, now, f, k);
}

/* frame i, unframed (CRC checked): its body */
static bool up(int i, uint8_t *body, size_t *len) {
    uint8_t raw[FW_WIRE_OUT];
    bool ok = false;
    if (i < 0 || i >= r.nout || i >= 128 || r.len[i] < 2) return false;
    size_t m = fw_cobs_decode(r.out[i], r.len[i] - 1, raw, &ok);
    if (!ok || m < 3 || fw_crc16(raw, m - 2) != (uint16_t)(raw[m - 2] | raw[m - 1] << 8)) return false;
    memcpy(body, raw, m - 2);
    *len = m - 2;
    return true;
}

static uint16_t rd16(const uint8_t *p) { uint16_t v; memcpy(&v, p, 2); return v; }
static uint32_t rd32(const uint8_t *p) { uint32_t v; memcpy(&v, p, 4); return v; }

/* the last frame the app wrote, if it is an MPWRST: its seq, and (on, ms, dwell) */
static bool last_mpwrst(uint16_t *seq, uint8_t *on, uint32_t *ms, uint16_t *dwell) {
    uint8_t b[FW_WIRE_OUT]; /* (a reply can be a long text: up() copies a whole frame) */
    size_t n;
    if (!up(r.nout - 1, b, &n) || n != 10 || b[0] != WT_MPWRST) return false;
    *seq = rd16(b + 1);
    *on = b[3];
    *ms = rd32(b + 4);
    *dwell = rd16(b + 8);
    return true;
}

/* the last frame the app wrote is a REPLY ok=0 whose text holds `want` */
static bool last_refused(const char *want) {
    uint8_t b[256];
    size_t n;
    if (!up(r.nout - 1, b, &n) || b[0] != WT_REPLY || b[3] != 0) return false;
    char text[200];
    size_t tl = b[4];
    memcpy(text, b + 5, tl);
    text[tl] = 0;
    return strstr(text, want) != NULL;
}

static void the_core_is_off_at_boot_and_on_only_after_the_dwell(void) {
    fw_mpwr m;
    char why[160];
    fw_mpwr_init(&m, 0.0);
    CHECK(!m.on);
    CHECK(!fw_mpwr_set(&m, FW_MPWR_ON, 0.5, why, sizeof why)); /* within the dwell after the boot */
    CHECK(strstr(why, "refused") != NULL && m.on == false);
    CHECK(fw_mpwr_set(&m, FW_MPWR_ON, FW_MPWR_DWELL_S, why, sizeof why) && m.on); /* exactly the dwell: passed */
    CHECK(fw_mpwr_set(&m, FW_MPWR_ON, FW_MPWR_DWELL_S + 1.0, why, sizeof why) && m.on); /* on already: idempotent, nothing restarts */
    CHECK(m.since == FW_MPWR_DWELL_S);
}

static void off_is_accepted_always_and_the_dwell_runs_from_it(void) {
    fw_mpwr m;
    char why[160];
    fw_mpwr_init(&m, 0.0);
    CHECK(fw_mpwr_set(&m, FW_MPWR_OFF, 1.0, why, sizeof why) && !m.on && m.since == 0.0); /* off already: nothing changes, the boot's time stays */
    CHECK(fw_mpwr_set(&m, FW_MPWR_ON, 10.0, why, sizeof why) && m.on);
    CHECK(fw_mpwr_set(&m, FW_MPWR_OFF, 20.0, why, sizeof why) && !m.on && m.since == 20.0);
    CHECK(!fw_mpwr_set(&m, FW_MPWR_ON, 20.0 + FW_MPWR_DWELL_S - 0.001, why, sizeof why)); /* chattering: one millisecond short of the dwell is refused */
    CHECK(fw_mpwr_set(&m, FW_MPWR_ON, 20.0 + FW_MPWR_DWELL_S, why, sizeof why) && m.on);
}

static void a_level_that_is_none_of_the_three_is_refused_and_the_query_changes_nothing(void) {
    fw_mpwr m;
    char why[160];
    fw_mpwr_init(&m, 0.0);
    CHECK(!fw_mpwr_set(&m, 2, 100.0, why, sizeof why) && strstr(why, "0 (off), 1 (on)") != NULL && !m.on);
    CHECK(fw_mpwr_set(&m, FW_MPWR_QUERY, 100.0, why, sizeof why) && !m.on && m.since == 0.0);
    CHECK(fw_mpwr_set(&m, FW_MPWR_ON, 100.0, why, sizeof why) && m.on);
    CHECK(fw_mpwr_set(&m, FW_MPWR_QUERY, 101.0, why, sizeof why) && m.on && m.since == 100.0);
}

static void the_state_answers_the_ms_since_the_change_and_the_dwell_left(void) {
    fw_mpwr m;
    fw_mpwr_init(&m, 2.0);
    fw_mpwr_state s = fw_mpwr_get(&m, 2.5); /* off since the boot: 500 ms, 2.5 s of dwell left */
    CHECK(s.on == 0 && s.ms == 500 && s.dwell_ms == 2500);
    s = fw_mpwr_get(&m, 6.0);
    CHECK(s.on == 0 && s.dwell_ms == 0 && s.ms == 4000); /* past the dwell: nothing left */
    char why[160];
    CHECK(fw_mpwr_set(&m, FW_MPWR_ON, 10.0, why, sizeof why));
    s = fw_mpwr_get(&m, 10.25);
    CHECK(s.on == 1 && s.ms == 250 && s.dwell_ms == 0); /* on: no dwell is counted */
}

static void the_app_gives_the_pin_the_state_only_when_the_core_says_so(void) {
    start();
    CHECK(r.npin == 0); /* the pin is OFF from the hal's init: the core gives it nothing at the boot */
    send_mpwr(10.0 + 0.5, 1, FW_MPWR_ON); /* within the dwell from the boot (10.0): refused */
    CHECK(r.npin == 0 && last_refused("refused"));
    send_mpwr(10.0 + FW_MPWR_DWELL_S, 2, FW_MPWR_ON);
    CHECK(r.npin == 1 && r.pin[0] == true);
    uint8_t on;
    uint32_t ms;
    uint16_t dwell, seq;
    CHECK(last_mpwrst(&seq, &on, &ms, &dwell) && on == 1 && ms == 0 && dwell == 0 && seq == 2);
    send_mpwr(10.0 + FW_MPWR_DWELL_S + 0.2, 3, FW_MPWR_ON); /* on already: idempotent, no pin write */
    CHECK(r.npin == 1);
    send_mpwr(10.0 + FW_MPWR_DWELL_S + 0.5, 4, FW_MPWR_OFF);
    CHECK(r.npin == 2 && r.pin[1] == false);
    CHECK(last_mpwrst(&seq, &on, &ms, &dwell) && on == 0 && seq == 4 && ms == 0 && dwell == FW_MPWR_DWELL_S * 1000);
}

static void an_off_that_switches_the_supply_off_is_the_no_reply_fault_with_the_angles_kept(void) {
    start();
    send_mpwr(10.0 + FW_MPWR_DWELL_S, 1, FW_MPWR_ON);
    fw_t *f = &r.a.core;
    f->qok_mask = FW_ALL_LEGS; /* as after an origin: every leg has its crank angle */
    for (int i = 0; i < FW_N; i++) f->leg[i].q = 0.1 * (i + 1), f->leg[i].q_ref = NAN, f->leg[i].q_pre = NAN; /* (q_pre NaN: no give-up since, fw_turn.c) */
    f->state = FW_ON;
    send_mpwr(10.0 + FW_MPWR_DWELL_S + 1.0, 2, FW_MPWR_OFF);
    CHECK(f->qok_mask == 0); /* qok cleared on every leg: no Enable, no TARGET */
    for (int i = 0; i < FW_N; i++) CHECK(fabs(f->leg[i].q_ref - 0.1 * (i + 1)) < 1e-12); /* the angle it had is the reference of the next reboot */
    CHECK(f->state == FW_FAULT && strstr(f->fault, "motor power off") != NULL);
    CHECK(r.npin == 2 && r.pin[1] == false);
    /* the same OFF again, and an OFF with the supply off already, change no angle and do not fault again */
    f->state = FW_OFF;
    send_mpwr(10.0 + FW_MPWR_DWELL_S + 2.0, 3, FW_MPWR_OFF);
    CHECK(f->state == FW_OFF && f->qok_mask == 0);
}

static void a_refused_on_is_a_reply_and_the_state_is_not_touched(void) {
    start();
    send_mpwr(10.0 + 0.1, 7, FW_MPWR_ON);
    uint8_t b[FW_WIRE_OUT]; /* (the refusal's text is longer than 32 bytes) */
    size_t n;
    CHECK(up(r.nout - 1, b, &n) && b[0] == WT_REPLY && rd16(b + 1) == 7 && b[3] == 0);
    CHECK(r.npin == 0);
    send_mpwr(10.0 + 0.1, 8, 9); /* a level of none */
    CHECK(last_refused("0 (off), 1 (on)") && r.npin == 0);
}

static void the_answer_to_a_query_is_the_state_and_no_pin_is_written(void) {
    start();
    send_mpwr(10.0, 5, FW_MPWR_QUERY);
    uint8_t on;
    uint32_t ms;
    uint16_t dwell, seq;
    CHECK(last_mpwrst(&seq, &on, &ms, &dwell) && on == 0 && seq == 5 && dwell == FW_MPWR_DWELL_S * 1000 && ms == 0);
    CHECK(r.npin == 0);
}

static void the_switch_is_told_to_the_core_when_it_changes(void) {
    start();
    fw_t *f = &r.a.core;
    CHECK(!f->unpowered); /* a board whose drives are not behind the switch boots as it always did */
    send_mpwr(10.0 + FW_MPWR_DWELL_S, 1, FW_MPWR_ON);
    CHECK(f->state == FW_BOOTING && f->fresh_mask == FW_ALL_LEGS && !f->unpowered); /* on: the core boots every drive again, by itself */
    double t = f->up_at;
    send_mpwr(10.0 + FW_MPWR_DWELL_S + 0.5, 2, FW_MPWR_ON); /* on already: the power-up under way is not started again */
    CHECK(f->up_at == t && f->state == FW_BOOTING);
    send_mpwr(10.0 + FW_MPWR_DWELL_S + 1.0, 3, FW_MPWR_OFF);
    CHECK(f->unpowered && f->state == FW_FAULT && f->fresh_mask == 0 && strstr(f->fault, "motor power off") != NULL);
    send_mpwr(10.0 + FW_MPWR_DWELL_S + 2.0, 4, FW_MPWR_ON); /* within the dwell: refused, the core is told nothing */
    CHECK(last_refused("refused") && f->unpowered && f->state == FW_FAULT);
    send_mpwr(10.0 + 2 * FW_MPWR_DWELL_S + 1.0, 5, FW_MPWR_ON);
    CHECK(!f->unpowered && f->state == FW_BOOTING && !f->has_fault && f->up_at == 10.0 + 2 * FW_MPWR_DWELL_S + 1.0);
}

static void an_on_is_refused_while_the_core_holds_a_drive_with_the_switch_off(void) {
    /* a machine whose drives are fed past the switch (the emulator, a bench before the MOSFET): its drives are on with the switch off. The ON would
     * tell the core they were unpowered a moment ago, and it would forget one it holds */
    start();
    fw_t *f = &r.a.core;
    f->state = FW_ON;
    f->leg[2].drive = DV_ON;
    send_mpwr(10.0 + FW_MPWR_DWELL_S, 1, FW_MPWR_ON);
    CHECK(last_refused("does not come through the switch") && r.npin == 0 && f->state == FW_ON && f->leg[2].drive == DV_ON && f->fresh_mask == 0);
    f->state = FW_FAULT; /* released, in fault (its boot failed): nothing is held, the ON is taken */
    f->leg[2].drive = DV_OFF;
    send_mpwr(10.0 + FW_MPWR_DWELL_S + 0.1, 2, FW_MPWR_ON);
    CHECK(r.npin == 1 && r.pin[0] && f->state == FW_BOOTING);
}

/* the bench's start (#512): a core whose drives are fed through the switch boots with it off and says so ("motor power off", no drive asked), and the
 * first MPWR ON brings it up with the switch on and no fault; an app whose drives are fed past the switch (cfg.drives_switched off) boots as before */
static void a_switched_supply_starts_the_core_dark_and_says_so(void) {
    memset(&r, 0, sizeof r);
    fw_cfg_t cfg;
    fw_cfg_default(&cfg);
    cfg.drives_switched = true;
    fw_app_port io = {&r, can_tx, usb_write, NULL, can_ec, NULL, NULL, mpwr_set, NULL};
    fw_app_init(&r.a, &cfg, &io, FW_RESET_POWER, 10.0);
    fw_t *f = &r.a.core;
    CHECK(f->unpowered && f->state == FW_FAULT && strstr(f->fault, "motor power off") != NULL);
    CHECK(!r.a.mpwr.on && r.npin == 0);
    send_mpwr(10.0 + FW_MPWR_DWELL_S, 1, FW_MPWR_ON);
    CHECK(!f->unpowered && f->state == FW_BOOTING && !f->has_fault);
    CHECK(r.npin == 1 && r.pin[0] == true);

    start(); /* fed past the switch (the default): the core is not told it is dark, and it is not */
    CHECK(!r.a.core.unpowered && r.a.core.state != FW_FAULT);
}

void ut_mpwr(void) {
    the_core_is_off_at_boot_and_on_only_after_the_dwell();
    off_is_accepted_always_and_the_dwell_runs_from_it();
    a_level_that_is_none_of_the_three_is_refused_and_the_query_changes_nothing();
    the_state_answers_the_ms_since_the_change_and_the_dwell_left();
    the_app_gives_the_pin_the_state_only_when_the_core_says_so();
    an_off_that_switches_the_supply_off_is_the_no_reply_fault_with_the_angles_kept();
    a_refused_on_is_a_reply_and_the_state_is_not_touched();
    the_answer_to_a_query_is_the_state_and_no_pin_is_written();
    the_switch_is_told_to_the_core_when_it_changes();
    an_on_is_refused_while_the_core_holds_a_drive_with_the_switch_off();
    a_switched_supply_starts_the_core_dark_and_says_so();
}
#else
UT_NOT_RUN(ut_mpwr, "six legs (the Stewart's numbers)")
#endif
