/* The G474's boot (controller-g474 §6 steps 2-3): each drive, side by side, one request out
 * at a time (C2), each step on the last one's reply:
 *   stall?   read back what 0x9D holds (its answer 7 bytes);
 *   stall    0x9D written only if it differs (C4: a flash write, ~5.4 ms, the drive deaf meanwhile);
 *   silence  0x98 (written every boot: not kept);
 *   origin   0x35 single-turn angle -> the motor angle at the landing pose (the turn from the
 *            calibration's landing window) -> 0x92 there: the drive's origin. Then off once every drive has one.
 * The boot first asks every drive 0x3A, before any write that could move it, and
 * provisions it: the version, then 0x8C (ack mode off: a drive in the factory's ack mode answers each F5 with frames
 * nobody asked for), 0x82, 0x83, 0x84 and 0x9B or 0x96 (by machine), 0x95, each read back and written only if it differs, and 0x4A / 0x01 after the
 * stall and silence settings. Every write's answer is checked: a refused one is a fault, never a machine that runs on
 * settings it does not have. A drive found enabled (the G474 reset under it, not the power) is not written and not
 * zeroed: it is adopted, braked to rest where it stands (F7: no F5, its command coordinates are unknown), its q relative to that pose, and the boot ends in fault.
 *
 * A drive the G474's own switch powered (fw_run.c fw_supply: the leg is `fresh` until its boot is done) is another case, and the G474 knows it: nothing
 * has moved that drive since it had no power, so it is at rest in its power-up state, which for a SERVO42D is enabled, a moment after it first answers
 * (bench 12-04, 12-11). Its leg first waits its power-up out (`up`: only 0x3A asked, until fw_up_end, timed from its own answers), then disables it (F3 0, judged by
 * the boot's own 0x3A) and boots it as any drive found disabled. Each leg does this alone, on its own drive's answers: no leg waits for another, and the
 * host sends nothing (until 12-11 the host released and rebooted the legs one by one as they came back, and a Release was refused while any leg was
 * still unbooted: the legs that came back first were found disabled and booted, the later ones enabled and held, and nothing could release them). A fresh
 * drive that stays enabled after FW_UP_OFF_TRIES F3 0 is adopted, as above. */
#include <stdarg.h>
#include <stdio.h>
#include <string.h>

#include "fw_core.h"
#include "fw_log.h"

enum { B_ENQ, B_VER, B_ACK, B_MODE, B_CUR, B_SUB, B_HOLD, B_PID0, B_PID1, B_REACH, B_STALLQ, B_STALL, B_SILENCE, B_SYNC, B_AUTO, B_ORIGIN, B_ADOPT };
static const uint8_t FULL[] = {B_ENQ, B_VER, B_ACK, B_MODE, B_CUR,
#if FW_SUBDIV
    B_SUB, B_HOLD,
#endif
#if FW_PID_WRITE
    B_PID0, B_PID1,
#endif
    B_REACH, B_STALLQ, B_STALL, B_SILENCE, B_SYNC, B_AUTO, B_ORIGIN};
static const uint8_t ADOPT[] = {B_ENQ, B_SILENCE, B_ADOPT}; /* (index 0 is shared with FULL: the 0x3A decides) */

/* a setting read back with 0x00 code [sub] and written if it differs; ne = the bytes it ends with */
typedef struct { uint8_t code; int8_t sub; uint8_t ne; uint8_t exp[4]; uint8_t nw; uint8_t wr[6]; } cfgstep;
static const cfgstep CFG[] = {
    [B_ACK] = {0x8C, -1, 2, {0, 0}, 3, {0x8C, 0, 0}},
    [B_MODE] = {0x82, -1, 1, {FW_WORKMODE}, 2, {0x82, FW_WORKMODE}},
    [B_CUR] = {0x83, -1, 2, {0, 0}, 4, {0x83, 0, 0, 0}}, /* (the current is the leg's: cfg_of) */
#if FW_SUBDIV
    [B_SUB] = {0x84, -1, 1, {FW_SUBDIV}, 2, {0x84, FW_SUBDIV}},
    [B_HOLD] = {0x9B, -1, 1, {FW_HOLD_CUR}, 2, {0x9B, FW_HOLD_CUR}},
#endif
#if FW_PID_WRITE
    [B_PID0] = {0x96, 0, 4, {FW_KP >> 8, FW_KP & 255, 0, 0}, 6, {0x96, 0, FW_KP >> 8, FW_KP & 255, 0, 0}},
    [B_PID1] = {0x96, 1, 4, {0, 0, 0, 0}, 6, {0x96, 1, 0, 0, 0, 0}},
#endif
    [B_REACH] = {0x95, -1, 3, {1, 0, 200}, 4, {0x95, 1, 0, 200}},
    [B_SYNC] = {0x4A, -1, 1, {0}, 2, {0x4A, 0}},
    [B_AUTO] = {0x01, -1, 0, {0}, 4, {0x01, 0x31, 0, 0}}, /* written blind: 0x31 auto-report off */
};

/* the step's setting for leg i: B_CUR carries that leg's working current (the host's CONFIG: host/cal/calib.py current_ma) */
static const cfgstep *cfg_of(const fw_t *f, int i, int s, cfgstep *tmp) {
    if (s != B_CUR) return &CFG[s];
    *tmp = CFG[s];
    tmp->exp[0] = tmp->wr[1] = (uint8_t)(f->current_ma[i] >> 8);
    tmp->exp[1] = tmp->wr[2] = (uint8_t)(f->current_ma[i] & 255);
    return tmp;
}

static const uint8_t *steps(const fw_t *f, int i, int *n) {
    if (f->leg[i].adopted) { *n = (int)sizeof ADOPT; return ADOPT; }
    *n = (int)sizeof FULL;
    return FULL;
}
static int nsteps(const fw_t *f, int i) { int n; steps(f, i, &n); return n; }
static int step_of(const fw_t *f, int i) { /* the step this leg's boot is at; -1 once its boot is over (boot == n: a late answer finds no step) */
    int n;
    const uint8_t *s = steps(f, i, &n);
    int b = f->leg[i].boot;
    return b >= 0 && b < n ? s[b] : -1;
}
static int step_index(const fw_t *f, int i, int step) { /* where `step` sits in the boot this leg runs */
    int n;
    const uint8_t *s = steps(f, i, &n);
    for (int k = 0; k < n; k++)
        if (s[k] == step) return k;
    return 0;
}

static void boot_step(fw_t *f, int i) {
    fw_leg *l = &f->leg[i];
    int s = step_of(f, i);
    uint8_t id = f->addr[i];
    fw_frame fr;
    if (l->up) { /* its drive is powering up: only asked whether it is enabled (its own kind: unanswered is no miss, fw_up_given_up); nothing is written to it */
        can42d_cmd(&fr, id, 0x3A);
        fw_request_frame(f, i, RQ_UP, &fr, 0x3A, 3);
        return;
    }
    if (s < 0) return; /* its boot is over: nothing to ask */
    if (s == B_STALLQ) fw_request(f, i, RQ_STALL_RD);
    else if (s == B_STALL) fw_request(f, i, RQ_STALL_WR);
    else if (s == B_SILENCE) fw_request(f, i, RQ_SILENCE);
    else if (s == B_ORIGIN) fw_request(f, i, RQ_ORIGIN);
    else if (s == B_ENQ || s == B_ADOPT) { /* 0x3A: enabled? / 0x31: where it stands (asked as a config read: the boot takes the answer) */
        can42d_cmd(&fr, id, s == B_ENQ ? 0x3A : 0x31);
        fw_request_frame(f, i, RQ_CFG, &fr, s == B_ENQ ? 0x3A : 0x31, s == B_ENQ ? 3 : 8);
    } else if (s == B_VER) {
        can42d_cmd(&fr, id, 0x40);
        fw_request_frame(f, i, RQ_CFG, &fr, 0x40, 6); /* (the real drive: 40 12 01 00 09 + crc) */
    } else {
        cfgstep tmp;
        const cfgstep *c = cfg_of(f, i, s, &tmp);
        if (s == B_AUTO || l->boot_wr) {
            can42d_make(&fr, id, c->wr, c->nw);
            fw_request_frame(f, i, RQ_CFGW, &fr, c->wr[0], 0);
        } else {
            can42d_cfg_read(&fr, id, c->code, c->sub);
            fw_request_frame(f, i, RQ_CFG, &fr, c->code, 0);
        }
    }
}

static void adopt(fw_t *f, int i);

/* POWER reboot of leg i (fw_power.c checked it is disabled and has no crank angle): its boot from the 0x3A, only its drive is
 * asked, nothing else is touched. The origin is the residue plus the whole turn nearest the leg's q_ref (the angle it had before
 * its drive went silent, or a CONFIG's), else the CONFIG's turns (fw_turn.c). A request already out for it is waited out by the leg's
 * read slot (fw_boot_retry). */
void fw_boot_restart(fw_t *f, int i) {
    fw_leg *l = &f->leg[i];
    unsigned bit = 1u << i;
    f->booted_mask &= ~bit;
    f->qok_mask &= ~bit;
    f->adopted_mask &= ~bit;
    f->reboot_mask |= bit;
    l->adopted = l->enabled = l->tripped = l->suspect = l->boot_wr = false;
    l->boot = 0;
    l->rewrites = l->misses = 0;
    l->offs = 0;
    l->up = f->fresh_mask >> i & 1; /* a fresh drive: its power-up is waited out before anything is written to it */
    if (l->up && f->now >= fw_up_end(l)) { /* its wait was over (a boot that failed after it, or a drive that came up later: its connector, fw_ping.c back): whether
                                            * it restarted since is not known, so it is waited out again, timed from its first answer from here */
        l->up_heard = l->up_en = NAN;
        l->up_by = f->now + FW_MPWR_UP_S;
    }
    l->drive = DV_OFF;
    boot_step(f, i);
}

/* when a powering-up drive's wait ends (fw_cfg.h): FW_UP_READY after it first said enabled; one that answers and has not said so, FW_UP_HEARD after its
 * first answer; one that has not answered, at its up_by (its boot then asks it: its misses are the no-reply fault, its first answer starts the wait) */
double fw_up_end(const fw_leg *l) {
#if !FW_SUPPLY_SWITCH
    return isnan(l->up_heard) ? l->up_by : l->up_heard + FW_MPWR_UP_S; /* (fw_boot_start) */
#endif
    if (!isnan(l->up_en)) return l->up_en + FW_UP_READY;
    if (!isnan(l->up_heard)) return l->up_heard + FW_UP_HEARD;
    return l->up_by;
}

/* The wait for a fresh drive's power-up is over: the console says its times (every power-up measures them again) */
static void up_over(fw_t *f, int i, bool enabled) {
    fw_leg *l = &f->leg[i];
    l->up = false;
    if (f->port.log) {
        char line[56];
        fw_log_up(line, sizeof line, i, l->up_heard - f->up_at, l->up_en - f->up_at, f->now - f->up_at, enabled);
        f->port.log(f->port.ctx, line);
    }
}

/* F3 0 to a fresh drive that powered up enabled; the boot's 0x3A (B_ENQ: where its boot stands) is asked FW_SETTLE after, by its read slot, and judges it */
static void drive_off(fw_t *f, int i) {
    fw_leg *l = &f->leg[i];
    l->offs++;
    fw_send_ctl(f, i, 0xF3, false);
    l->quiet = f->now + FW_SETTLE;
}

/* a fresh drive answered its 0x3A (`enabled`): its times are kept; true while its power-up is still waited out (asked again FW_UP_POLL later, nothing written) */
static bool up_waits(fw_t *f, int i, bool enabled) {
    fw_leg *l = &f->leg[i];
    if (!FW_SUPPLY_SWITCH && isnan(l->up_heard) && !enabled) f->fresh_mask |= 1u << i;
    if (isnan(l->up_heard)) l->up_heard = f->now;
    l->enabled = enabled;
    if (enabled && isnan(l->up_en)) l->up_en = f->now; /* its power-up runs on FW_UP_READY from here (fw_cfg.h: what is written before its end is undone) */
    if (f->now >= fw_up_end(l)) return false;
    l->up = true;
    l->quiet = f->now + FW_UP_POLL;
    return true;
}

void fw_up_given_up(fw_t *f, int i) {
    fw_ping_given_up(f, i); /* (the request is consumed; no miss, no fault: an unpowered or still starting drive is expected to be silent) */
    if (f->leg[i].up && f->now >= fw_up_end(&f->leg[i])) up_over(f, i, false); /* silent at the end: its boot's own 0x3A is asked next, and its misses are the no-reply fault */
}

void fw_boot_start(fw_t *f) {
    f->boot_sent = true;
#if !FW_SUPPLY_SWITCH
    /* nobody says when a drive got its supply, so every boot waits: nothing is written to a drive until FW_MPWR_UP_S after its first
     * answer. Only one that answers disabled first is fresh (full provisioning: a drive powered with the controller says so from 0.90
     * to 1.07 s after its supply). One enabled from its first answer is holding across a controller reset, however late that answer:
     * adopted, never disabled. The fault that ends that boot is left by commands alone: POWER release, reboot each leg, enable. */
    f->up_at = f->now;
    f->reboot_mask = FW_ALL_LEGS; /* every boot is under way: a fault of one leg's does not stop the other's */
    for (int i = 0; i < FW_N; i++) {
        fw_leg *l = &f->leg[i];
        l->up = true;
        l->up_heard = l->up_en = NAN;
        l->up_by = f->now + FW_BOOT_UP_S;
    }
#endif
    for (int i = 0; i < FW_N; i++) boot_step(f, i);
}

/* drive i's read slot while booting: its step asked again if the last was given up on; a 0x9D write
 * from its read back (C4: no blind write) */
void fw_boot_retry(fw_t *f, int i) {
    fw_leg *l = &f->leg[i];
    bool stall = step_of(f, i) == B_STALL;
    if (isnan(l->asked) && (stall || l->boot_wr)) {
        l->boot_wr = false;
        if (stall) l->boot = step_index(f, i, B_STALLQ); /* back to its read */
        l->rewrites++;
        if (l->rewrites >= FW_REWRITES) {
            char s[96];
            snprintf(s, sizeof s, "leg %d: 0x9D write unanswered %d\xc3\x97 (\xc2\xa7" "6)", i, FW_REWRITES);
            f->reboot_mask &= ~(1u << i); /* this leg's boot ends here; another leg's goes on */
            fw_fail(f, s, false);
            return;
        }
    }
    boot_step(f, i);
}

static void next_step(fw_t *f, int i, int by) {
    f->leg[i].boot += by;
    boot_step(f, i);
}

static void leg_done(fw_t *f, int i) {
    f->leg[i].boot = nsteps(f, i);
    f->booted_mask |= 1u << i;
    f->reboot_mask &= ~(1u << i);
    f->fresh_mask &= ~(1u << i); /* from here the core has acted on this drive: what it finds enabled later is not a power-up state */
    if (f->booted_mask == FW_ALL_LEGS) fw_boot_finished(f);
}

static double pymod(double a, double b) { /* Python's float % */
    double m = fmod(a, b);
    if (m != 0.0 && (b < 0) != (m < 0)) m += b;
    return m;
}

/* 0x35 -> the motor angle mod 2 pi; the turn from the landing window; then 0x92 there (at rest on its
 * stop: where the 0x35 was read) */
static void origin(fw_t *f, int i, double a, double t) {
    fw_leg *l = &f->leg[i];
    double N = f->cfg.ratio[i], sg = f->cfg.sign[i];
    l->t_read = t;
    if (f->use_turns) { /* the crank is its residue in [0, 22.5 deg) plus a whole number of turns: the one nearest where it was when its drive went silent, else the host's (calibration JSON) */
        if (!fw_turn_pick(f, i, pymod(sg * (a - f->abs_zero[i]), FW_TWO_PI) / N, &l->q)) { /* ambiguous: its boot ends with no angle (qok 0), no 0x92; the fault says why */
            l->qd = 0.0;
            leg_done(f, i);
            return;
        }
    } else { /* the sim: the turn from the factory's landing window */
        double m = pymod(a - f->abs_zero[i] + FW_TWO_PI / 2, FW_TWO_PI) - FW_TWO_PI / 2;
        m += FW_TWO_PI * nearbyint((sg * (N * f->land[i]) - m) / FW_TWO_PI);
        l->q = (sg * m) / N; /* the crank then; no motion yet */
        l->q_ref = NAN;
    }
    l->qd = 0.0;
    fw_zero_here(f, i);
    f->qok_mask |= 1u << i;
    leg_done(f, i);
}

/* 0x3A said drive i is enabled: the G474 was reset under a running machine. Held where it stands (0x98 re-armed,
 * then its position read, then F5 there); no write, no 0x92 */
static void adopt(fw_t *f, int i) {
    fw_leg *l = &f->leg[i];
    l->adopted = true; /* (not DV_ON yet: no F5 goes to it before its position is read, or it would be sent to its old zero) */
    l->en_seen = true; /* (B_ENQ read 0x3A = 1: a later 0x3A = 0 while held is a lost enable, not one not yet seen) */
    l->target = NAN; /* and no target either: should any path send before then, an F5 skips a leg with none */
    f->adopted_mask |= 1u << i;
    l->boot = step_index(f, i, B_SILENCE);
    boot_step(f, i);
}

static void adopted_at(fw_t *f, int i, int64_t counts, double t) { /* its 0x31: the drive's own coordinate (its last 0x92 is the zero) */
    fw_leg *l = &f->leg[i];
    double a = (double)counts / (FW_ABS_AXIS / FW_TWO_PI);
    l->c = 0.0;
    fw_got_pos(f, i, a, t);
    l->target = a;
    l->qd = 0.0;
    l->drive = DV_ON; /* (held by its own reference: fw_f5 sends it none, its Δ is unknown) */
    fw_send_ctl(f, i, 0xF7, false); /* at rest where it stands, needing no coordinates: a Release's F3 0 is then taken */
    bool again = f->state != FW_BOOTING; /* a reboot that finds the drive enabled: held, and the machine is in fault, not "off" */
    leg_done(f, i);
    if (again) {
        char m[96];
        snprintf(m, sizeof m, "leg %d: enabled at reboot (0x3A = 1), held where it stands, crank angle unknown", i);
        fw_fail(f, m, false);
    }
}

/* ---- a follow fault's diagnosis (#341): the drive of the leg that stopped following is asked, one request at a time (a read slot each), 0x39 first (the position
 * error is the lag: whether the drive followed the F5s), then 0x35, 0x32, 0x3E, 0x34 and 0x90. The leg's hold F5 waits for it (fw_fault.c fail), so every answer
 * is the drive's own state under the command that failed; it ends when the last answer is in, at FW_DIAG_CAP, on a second fault or on any power command, and the
 * hold goes out then. */
static const uint8_t DG_RQ[DG_END] = {RQ_NONE, RQ_ERR, RQ_DORIGIN, RQ_SPD, RQ_DSTAT, RQ_DIO, RQ_DHOME};
static const uint8_t DG_CODE[DG_END] = {0, 0x39, 0x35, 0x32, 0x3E, 0x34, 0x90};
#define DG_LINE 256 /* the console line's room; the fault text keeps what fits after its cause */

int fw_diag_rq(const fw_leg *l) { return l->diag > DG_NONE && l->diag < DG_END ? DG_RQ[l->diag] : RQ_NONE; }

void fw_diag_open(fw_t *f, int i) {
    fw_leg *l = &f->leg[i];
    fw_diagrec *d = &f->dg;
    uint16_t n = (uint16_t)(d->n + 1);
    memset(d, 0, sizeof *d);
    d->n = n;
    d->leg = (uint8_t)i;
    d->t = f->now;
    d->done = d->origin = NAN;
    d->cmd = (f->cfg.sign[i] * l->target / f->cfg.ratio[i] + l->c) * (180.0 / M_PI);
    d->read = l->q * (180.0 / M_PI);
    for (int s = DG_ERR; s < DG_END; s++) {
        d->rd[s - 1].code = DG_CODE[s];
        d->rd[s - 1].asked = d->rd[s - 1].answered = NAN;
    }
    l->diag = DG_ERR;
}

static void diag_got(fw_t *f, int i, int kind, const fw_reply *r, double tr) {
    fw_leg *l = &f->leg[i];
    fw_dread *x = &f->dg.rd[l->diag - 1];
    x->asked = l->ask_t;
    x->answered = tr;
    x->n = r->dlc >= 2 ? (uint8_t)(r->dlc - 2) : 0;
    if (x->n > sizeof x->data) x->n = sizeof x->data;
    memcpy(x->data, r->body, x->n);
    if (kind == RQ_DORIGIN) { /* 0x35: the drive's own angle as a crank angle */
        double N = f->cfg.ratio[i], sg = f->cfg.sign[i];
        double a = (double)(((r->val % FW_ABS_AXIS) + FW_ABS_AXIS) % FW_ABS_AXIS) / (FW_ABS_AXIS / FW_TWO_PI);
        double turn = FW_TWO_PI / N; /* the residue in the whole turn q is in (not the CONFIG window: a continuity pick may differ from it) */
        f->dg.origin = (pymod(sg * (a - f->abs_zero[i]), FW_TWO_PI) / N + turn * floor(l->q / turn)) * (180.0 / M_PI);
    }
    if (++l->diag == DG_END) fw_diag_end(f, i, DE_COMPLETE);
}

static void say_add(char *m, size_t *n, const char *fmt, ...) {
    va_list ap;
    va_start(ap, fmt);
    if (*n < DG_LINE) *n += (size_t)vsnprintf(m + *n, DG_LINE - *n, fmt, ap);
    va_end(ap);
}

static void say_io(char *m, size_t *n, uint8_t io) { /* 0x34's byte, then the ports that read set: bit0 IN_1, bit1 IN_2, bit2 OUT_1, bit3 OUT_2 (docs/hardware/servo42d/10-io-ports.md) */
    static const char *const PORT[4] = {"IN_1", "IN_2", "OUT_1", "OUT_2"};
    say_add(m, n, "0x34 0x%02X", io);
    for (int k = 0, first = 1; k < 4; k++)
        if (io >> k & 1) say_add(m, n, first-- > 0 ? " %s" : "+%s", PORT[k]);
}

static void say_home(char *m, size_t *n, const fw_dread *x) { /* 0x90, the end-limit configuration: its layout is not documented, so the bytes as sent (an unsupported read answers FF FF) */
    say_add(m, n, "0x90");
    for (int b = 0; b < x->n; b++) say_add(m, n, " %02X", x->data[b]);
}

static bool dg_in(const fw_diagrec *d, int step) { return !isnan(d->rd[step - 1].answered); }

static void say_missing(char *m, size_t *n, const fw_diagrec *d) {
    say_add(m, n, "no answer:");
    for (int s = DG_ERR; s < DG_END; s++)
        if (!dg_in(d, s)) say_add(m, n, " 0x%02X", d->rd[s - 1].code);
}

static double dg_err_deg(const fw_t *f, int i, const uint8_t *b) { /* 0x39: the position error, 51200 per turn of the motor, as crank deg */
    int32_t e = (int32_t)((uint32_t)b[0] << 24 | (uint32_t)b[1] << 16 | (uint32_t)b[2] << 8 | b[3]);
    return (double)e / 51200.0 * 360.0 / f->cfg.ratio[i];
}

/* The diagnosis line, one field at a time in the order of what matters when the text is cut: ends[k] is where field k ends. Returns the fields. */
static int diag_line(const fw_t *f, const char *held, char *m, size_t *ends) {
    const fw_diagrec *d = &f->dg;
    const uint8_t *spd = d->rd[DG_SPD - 1].data;
    size_t n = 0;
    int k = 0, in = 0;
    for (int s = DG_ERR; s < DG_END; s++) in += dg_in(d, s);
    say_add(m, &n, "leg %d: %s", d->leg, held);
    ends[k++] = n;
#define FIELD(have, ...) \
    if (have) { say_add(m, &n, ", "); say_add(m, &n, __VA_ARGS__); ends[k++] = n; }
    if (in < DG_END - 1) {
        say_add(m, &n, ", ");
        say_missing(m, &n, d);
        ends[k++] = n;
    }
    FIELD(dg_in(d, DG_ERR), "0x39 error %.2f deg", dg_err_deg(f, d->leg, d->rd[DG_ERR - 1].data))
    FIELD(dg_in(d, DG_SPD), "0x32 %d rpm", (int16_t)((uint16_t)spd[0] << 8 | spd[1]))
    FIELD(dg_in(d, DG_STAT), "0x3E %d", d->rd[DG_STAT - 1].data[0]) /* (read here, not through fw_got_trip: the diagnosis changes no drive state) */
    if (dg_in(d, DG_IO)) {
        say_add(m, &n, ", ");
        say_io(m, &n, d->rd[DG_IO - 1].data[0]);
        ends[k++] = n;
    }
    if (dg_in(d, DG_HOME)) {
        say_add(m, &n, ", ");
        say_home(m, &n, &d->rd[DG_HOME - 1]);
        ends[k++] = n;
    }
    FIELD(1, "command %.2f deg", d->cmd)
    FIELD(1, "read %.2f", d->read)
    FIELD(dg_in(d, DG_ORIGIN), "0x35 crank %.2f", d->origin)
#undef FIELD
    return k;
}

void fw_diag_close(fw_t *f, int i, fw_dend end, fw_dhold hold) {
    fw_leg *l = &f->leg[i];
    fw_diagrec *d = &f->dg;
    if (fw_diag_rq(l) != RQ_NONE && !isnan(l->asked) && l->req_kind == fw_diag_rq(l)) d->rd[l->diag - 1].asked = l->asked; /* still out: asked, not answered */
    d->end = (uint8_t)end;
    d->hold = (uint8_t)hold;
    d->done = f->now;
    l->diag = 0;
    l->hold_wait = false;
}

/* The diagnosis is over: the leg's deferred hold goes out, at the pose fixed at the fault (fw_fault.c fail), unless the state moved on (a Stop's F7 stands: no F5 over it); then
 * the line says what was read, and whether and when the hold went. `end`: every answer came, or what cut it short. The fault text keeps its cause (the host reads it),
 * so the line gets what room is left and is cut at a field, the ones that matter first; the console gets all of it, and the host the record itself (FDIAG). */
void fw_diag_end(fw_t *f, int i, fw_dend end) {
    static const char *const WHY[] = {[DE_CAP] = "cap", [DE_SECOND_FAULT] = "second fault", [DE_POWER_COMMAND] = "power command", [DE_SUPPLY_OFF] = NULL};
    fw_leg *l = &f->leg[i];
    if (!l->diag && !l->hold_wait) return;
    char held[96] = "not held";
    fw_dhold hold = DH_NOT_HELD;
    if (l->hold_wait && f->state == FW_FAULT && !f->braked) {
        l->hold_wait = false;
        l->target = l->hold_to;
        l->fz_t = l->fz_c = NAN;
        fw_f5_legs(f, 1u << i);
        hold = l->hold_stale ? DH_READ_TOO_OLD : DH_HELD;
        if (l->hold_stale) snprintf(held, sizeof held, "read older than %.0f ms at the fault, keeps its command", FW_READ_FRESH * 1e3);
        else snprintf(held, sizeof held, "held after %.0f ms", (f->now - (l->hold_by - FW_DIAG_CAP)) * 1e3);
    }
    fw_diag_close(f, i, end, hold);
    if (WHY[end]) snprintf(held + strlen(held), sizeof held - strlen(held), " (%s)", WHY[end]);
    char m[DG_LINE];
    size_t ends[16];
    int k = diag_line(f, held, m, ends);
    if (f->port.log) {
        char line[DG_LINE + 4];
        fw_log_error(line, sizeof line, m);
        f->port.log(f->port.ctx, line);
    }
    size_t room = f->has_fault ? FW_FAULT_LEN - 3 - strlen(f->fault) : FW_FAULT_LEN - 1;
    while (k > 0 && ends[k - 1] > room) k--;
    if (!k) return;
    m[ends[k - 1]] = 0;
    fw_say(f, m);
}

void fw_diag_end_all(fw_t *f, fw_dend end) {
    for (int i = 0; i < FW_N; i++)
        if (f->leg[i].diag || f->leg[i].hold_wait) fw_diag_end(f, i, end);
}

void fw_boot_done(fw_t *f, int i, int kind, const fw_reply *r, double tr) {
    fw_leg *l = &f->leg[i];
    int s = step_of(f, i);
    if (l->diag && kind == fw_diag_rq(l)) { /* (a follow fault's diagnosis, not a boot step) */
        diag_got(f, i, kind, r, tr);
        return;
    }
    if (kind == RQ_UP) { /* a powering-up drive's 0x3A */
        if (!l->up) return; /* (its wait ended while this was out) */
        if (up_waits(f, i, r->val != 0)) return; /* still powering up: asked again, nothing written */
        up_over(f, i, l->enabled);
        if (l->enabled && !FW_SUPPLY_SWITCH && !(f->fresh_mask >> i & 1)) adopt(f, i);
        else if (l->enabled) drive_off(f, i); /* its power-up state: disabled first (then the boot from its 0x3A, which must read 0) */
        else next_step(f, i, 1); /* disabled at the end of the wait: this was its B_ENQ's answer */
    } else if (kind == RQ_STALL_RD) { /* already so: no write (C4) */
        bool same = r->body[0] == FW_STALL_ON && ((r->body[1] << 8) | r->body[2]) == FW_STALL_TIME &&
                    ((r->body[3] << 8) | r->body[4]) == FW_STALL_ERR;
        next_step(f, i, 1 + same);
    } else if (kind == RQ_STALL_WR || kind == RQ_SILENCE) {
        if (r->val == 1) {
            next_step(f, i, 1);
        } else { /* 0x9D / 0x98 answer 1 = done; anything else, the drive is not guarding the machine */
            char m[96];
            snprintf(m, sizeof m, "leg %d: setting 0x%02X refused (status %d)", i, kind == RQ_STALL_WR ? 0x9D : 0x98, (int)r->val);
            f->reboot_mask &= ~(1u << i);
            fw_fail(f, m, false);
        }
    } else if (kind == RQ_ORIGIN) {
        double a = (double)(((r->val % FW_ABS_AXIS) + FW_ABS_AXIS) % FW_ABS_AXIS) / (FW_ABS_AXIS / FW_TWO_PI);
        origin(f, i, a, tr);
    } else if (kind == RQ_CFG && s == B_ENQ) {
        if ((f->fresh_mask >> i & 1) && isnan(l->up_heard) && up_waits(f, i, r->val != 0)) return; /* a fresh drive's first answer, after its
            * wait for one had ended (it came up later): its power-up runs from about here, and is waited out before anything is written (fw_cfg.h) */
        l->enabled = r->val != 0;
        if (!l->enabled) next_step(f, i, 1);
        else if ((f->fresh_mask >> i & 1) && l->offs < FW_UP_OFF_TRIES) drive_off(f, i); /* a fresh drive in its power-up state (or one whose F3 0 was lost): disabled, asked again */
        else adopt(f, i);
    } else if (kind == RQ_CFG && s == B_ADOPT) {
        adopted_at(f, i, r->val, tr);
    } else if (kind == RQ_CFG && s >= 0) { /* (a late answer after the leg's boot is over: ignored) */
        cfgstep tmp;
        const cfgstep *c = cfg_of(f, i, s, &tmp);
        unsigned have = r->dlc >= 2 ? (unsigned)r->dlc - 2 : 0;
        bool same = s == B_VER || (c->ne <= have && memcmp(r->body + have - c->ne, c->exp, c->ne) == 0);
        if (same) {
            next_step(f, i, 1);
        } else {
            l->boot_wr = true; /* differs: write it, then the next step */
            boot_step(f, i);
        }
    } else if (kind == RQ_CFGW && s >= 0) {
        l->boot_wr = false;
        /* 2: 0x83 saved nowhere; 0x01 (auto-report) answers [01, code, status] */
        if (s == B_AUTO ? (r->dlc >= 4 && r->body[1] == 1) : (r->val == 1 || r->val == 2)) {
            next_step(f, i, 1);
        } else {
            char m[96];
            snprintf(m, sizeof m, "leg %d: setting 0x%02X refused (status %d)", i, CFG[s].code, (int)r->val);
            f->reboot_mask &= ~(1u << i);
            fw_fail(f, m, false);
        }
    }
}
