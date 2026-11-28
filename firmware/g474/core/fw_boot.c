/* The G474's boot (controller-g474 §6 steps 2-3; host/fwboot.py): each drive, side by side, one request out
 * at a time (C2), each step on the last one's reply:
 *   stall?   read back what 0x9D holds (its answer 7 bytes);
 *   stall    0x9D written only if it differs (C4: a flash write, ~5.4 ms, the drive deaf meanwhile);
 *   silence  0x98 (written every boot: not kept);
 *   origin   0x35 single-turn angle -> the motor angle at the landing pose (the turn from the
 *            calibration's landing window) -> 0x92 there: the drive's origin. Then off once every drive has one.
 * The real build (cfg.hardened, the default) first asks every drive 0x3A, before any write that could move it, and
 * provisions it: the version, then 0x8C (ack mode off: a drive in the factory's ack mode answers each F5 with frames
 * nobody asked for), 0x82, 0x83, 0x96, 0x95, each read back and written only if it differs, and 0x4A / 0x01 after the
 * stall and silence settings. Every write's answer is checked: a refused one is a fault, never a machine that runs on
 * settings it does not have. A drive found enabled (the G474 reset under it, not the power) is not written and not
 * zeroed: it is adopted, held where it stands (slow F5), its q relative to that pose, and the boot ends in fault.
 * The Python model leaves all of it out (its drives are in the state the boot wants), so the parity runs do too. */
#include <stdio.h>
#include <string.h>

#include "fw_core.h"

enum { B_ENQ, B_VER, B_ACK, B_MODE, B_CUR, B_PID0, B_PID1, B_REACH, B_STALLQ, B_STALL, B_SILENCE, B_SYNC, B_AUTO, B_ORIGIN, B_ADOPT };
static const uint8_t SHORT[] = {B_STALLQ, B_STALL, B_SILENCE, B_ORIGIN};
static const uint8_t FULL[] = {B_ENQ, B_VER, B_ACK, B_MODE, B_CUR, B_PID0, B_PID1, B_REACH, B_STALLQ, B_STALL, B_SILENCE, B_SYNC, B_AUTO, B_ORIGIN};
static const uint8_t ADOPT[] = {B_ENQ, B_SILENCE, B_ADOPT}; /* (index 0 is shared with FULL: the 0x3A decides) */

/* a setting read back with 0x00 code [sub] and written if it differs; ne = the bytes it ends with */
typedef struct { uint8_t code; int8_t sub; uint8_t ne; uint8_t exp[4]; uint8_t nw; uint8_t wr[6]; } cfgstep;
static const cfgstep CFG[] = {
    [B_ACK] = {0x8C, -1, 2, {0, 0}, 3, {0x8C, 0, 0}},
    [B_MODE] = {0x82, -1, 1, {5}, 2, {0x82, 5}},
    [B_CUR] = {0x83, -1, 2, {0, 0}, 4, {0x83, 0, 0, 0}}, /* (the current is the leg's: cfg_of) */
    [B_PID0] = {0x96, 0, 4, {FW_KP >> 8, FW_KP & 255, 0, 0}, 6, {0x96, 0, FW_KP >> 8, FW_KP & 255, 0, 0}},
    [B_PID1] = {0x96, 1, 4, {0, 0, 0, 0}, 6, {0x96, 1, 0, 0, 0, 0}},
    [B_REACH] = {0x95, -1, 3, {1, 0, 200}, 4, {0x95, 1, 0, 200}},
    [B_SYNC] = {0x4A, -1, 1, {0}, 2, {0x4A, 0}},
    [B_AUTO] = {0x01, -1, 0, {0}, 4, {0x01, 0x31, 0, 0}}, /* written blind: 0x31 auto-report off */
};

/* the step's setting for leg i: B_CUR carries that leg's working current (the host's CONFIG: host/calib.py current_ma) */
static const cfgstep *cfg_of(const fw_t *f, int i, int s, cfgstep *tmp) {
    if (s != B_CUR) return &CFG[s];
    *tmp = CFG[s];
    tmp->exp[0] = tmp->wr[1] = (uint8_t)(f->current_ma[i] >> 8);
    tmp->exp[1] = tmp->wr[2] = (uint8_t)(f->current_ma[i] & 255);
    return tmp;
}

static const uint8_t *steps(const fw_t *f, int i, int *n) {
    if (f->leg[i].adopted) { *n = (int)sizeof ADOPT; return ADOPT; }
    if (f->cfg.hardened) { *n = (int)sizeof FULL; return FULL; }
    *n = (int)sizeof SHORT;
    return SHORT;
}
static int nsteps(const fw_t *f, int i) { int n; steps(f, i, &n); return n; }
static int step_of(const fw_t *f, int i) { int n; return steps(f, i, &n)[f->leg[i].boot]; }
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

/* POWER reboot of leg i (fw_power.c checked it is disabled and has no crank angle): its boot from the 0x3A, only its drive is
 * asked, nothing else is touched. Like a power-up it takes the leg to be on its landing (the origin is the residue plus the
 * CONFIG's turns). A request already out for it is waited out by the leg's read slot (fw_boot_retry). */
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
    l->drive = DV_OFF;
    boot_step(f, i);
}

/* The drives of `mask` may have restarted (they were silent): each one's 0x31 begins again at 0 where its shaft is, but the core's q is that 0x31 plus
 * the c of the last 0x92, so a read after it is the pose of that 0x92, not the crank (bench 2026-11-28). Their angles are taken away (qok 0: no Enable,
 * TARGET or confirmed-less Release) and the last q kept as the reference of the origin that takes them again (POWER reboot). */
void fw_q_forget(fw_t *f, unsigned mask) {
    for (int i = 0; i < FW_N; i++) {
        unsigned bit = 1u << i;
        if (!(mask & bit) || !(f->qok_mask & bit)) continue;
        f->leg[i].q_ref = f->leg[i].q;
        f->qok_mask &= ~bit;
    }
}

void fw_boot_start(fw_t *f) {
    f->boot_sent = true;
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
            fw_fail(f, s, false, false);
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
    if (f->booted_mask == (1u << FW_N) - 1) fw_boot_finished(f);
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
    double N = f->cfg.ratio, sg = f->cfg.sign[i];
    l->t_read = t;
    if (f->use_turns) { /* the crank is its residue in [0, 22.5 deg) plus a whole number of turns: the one nearest where it was when its drive went silent, else the host's (calibration.json) */
        double turn = FW_TWO_PI / N, res = pymod(sg * (a - f->abs_zero[i]), FW_TWO_PI) / N;
        l->q = isfinite(l->q_ref) ? res + turn * nearbyint((l->q_ref - res) / turn) : res + f->turns[i] * turn;
    } else { /* the sim: the turn from the factory's landing window */
        double m = pymod(a - f->abs_zero[i] + FW_TWO_PI / 2, FW_TWO_PI) - FW_TWO_PI / 2;
        m += FW_TWO_PI * nearbyint((sg * (N * f->land[i]) - m) / FW_TWO_PI);
        l->q = (sg * m) / N; /* the crank then; no motion yet */
    }
    l->qd = 0.0;
    l->q_ref = NAN; /* used */
    fw_zero_here(f, i);
    f->qok_mask |= 1u << i;
    leg_done(f, i);
}

/* 0x3A said drive i is enabled: the G474 was reset under a running machine. Held where it stands (0x98 re-armed,
 * then its position read, then F5 there); no write, no 0x92 */
static void adopt(fw_t *f, int i) {
    fw_leg *l = &f->leg[i];
    l->adopted = true; /* (not DV_ON yet: no F5 goes to it before its position is read, or it would be sent to its old zero) */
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
    l->drive = DV_ON; /* now the held-F5 heartbeat starts: at the position it was read at */
    bool again = f->state != FW_BOOTING; /* a reboot that finds the drive enabled: held, and the machine is in fault, not "off" */
    leg_done(f, i);
    if (again) {
        char m[96];
        snprintf(m, sizeof m, "leg %d: enabled at reboot (0x3A = 1), held where it stands, crank angle unknown", i);
        fw_fail(f, m, false, true);
    }
}

void fw_boot_done(fw_t *f, int i, int kind, const fw_reply *r, double tr) {
    fw_leg *l = &f->leg[i];
    int s = step_of(f, i);
    if (kind == RQ_STALL_RD) { /* already so: no write (C4) */
        bool same = r->body[0] == FW_STALL_ON && ((r->body[1] << 8) | r->body[2]) == FW_STALL_TIME &&
                    ((r->body[3] << 8) | r->body[4]) == FW_STALL_ERR;
        next_step(f, i, 1 + same);
    } else if (kind == RQ_STALL_WR || kind == RQ_SILENCE) {
        if (r->val == 1) {
            next_step(f, i, 1);
        } else { /* 0x9D / 0x98 answer 1 = done; anything else, the drive is not guarding the machine */
            char m[96];
            snprintf(m, sizeof m, "leg %d: setting 0x%02X refused (status %d)", i, kind == RQ_STALL_WR ? 0x9D : 0x98, (int)r->val);
            fw_fail(f, m, false, false);
        }
    } else if (kind == RQ_ORIGIN && l->diag == 1) { /* (a follow fault's diagnosis, not an origin: nothing is zeroed) the drive's own angle as a crank angle */
        double N = f->cfg.ratio, sg = f->cfg.sign[i];
        double a = (double)(((r->val % FW_ABS_AXIS) + FW_ABS_AXIS) % FW_ABS_AXIS) / (FW_ABS_AXIS / FW_TWO_PI);
        l->dg_q = (pymod(sg * (a - f->abs_zero[i]), FW_TWO_PI) / N + f->turns[i] * (FW_TWO_PI / N)) * (180.0 / M_PI);
        l->diag = 2;
    } else if (kind == RQ_ERR) { /* 0x39: the position error, 51200 per turn of the motor */
        int32_t e = (int32_t)((uint32_t)r->body[0] << 24 | (uint32_t)r->body[1] << 16 | (uint32_t)r->body[2] << 8 | r->body[3]);
        l->dg_e = (double)e / 51200.0 * 360.0 / f->cfg.ratio;
        l->diag = 3;
    } else if (kind == RQ_SPD) { /* 0x32: the speed, RPM of the motor */
        int rpm = (int16_t)((uint16_t)r->body[0] << 8 | r->body[1]);
        double qc = f->cfg.sign[i] * l->target / f->cfg.ratio + l->c;
        char m[120];
        l->diag = 0;
        snprintf(m, sizeof m, "leg %d: 0x35 crank %.2f deg, read %.2f, command %.2f, 0x39 error %.2f deg(crank), 0x32 %d rpm", i, l->dg_q, l->q * (180.0 / M_PI), qc * (180.0 / M_PI), l->dg_e, rpm);
        fw_say(f, m);
    } else if (kind == RQ_ORIGIN) {
        double a = (double)(((r->val % FW_ABS_AXIS) + FW_ABS_AXIS) % FW_ABS_AXIS) / (FW_ABS_AXIS / FW_TWO_PI);
        origin(f, i, a, tr);
    } else if (kind == RQ_CFG && s == B_ENQ) {
        l->enabled = r->val != 0;
        if (l->enabled) adopt(f, i);
        else next_step(f, i, 1);
    } else if (kind == RQ_CFG && s == B_ADOPT) {
        adopted_at(f, i, r->val, tr);
    } else if (kind == RQ_CFG) {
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
    } else if (kind == RQ_CFGW) {
        l->boot_wr = false;
        /* 2: 0x83 saved nowhere; 0x01 (auto-report) answers [01, code, status] */
        if (s == B_AUTO ? (r->dlc >= 4 && r->body[1] == 1) : (r->val == 1 || r->val == 2)) {
            next_step(f, i, 1);
        } else {
            char m[96];
            snprintf(m, sizeof m, "leg %d: setting 0x%02X refused (status %d)", i, CFG[s].code, (int)r->val);
            fw_fail(f, m, false, false);
        }
    }
}
