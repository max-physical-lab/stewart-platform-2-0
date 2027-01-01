/* The wiring the host tells the G474 at every connect (host/link/wire.py CONFIG, host/cal/calib.py): each leg's drive
 * address, which way +q turns it, the whole crank turns its boot residue is off, and the drive's working current. The firmware keeps
 * nothing across a reset: until the first CONFIG it does not know which address is which leg, so it does not boot. */
#include <math.h>
#include <stdio.h>
#include <string.h>

#include "fw_core.h"

uint32_t fw_crc32(const uint8_t *p, size_t n) { /* zlib.crc32 */
    uint32_t c = 0xFFFFFFFFu;
    while (n--) {
        c ^= *p++;
        for (int k = 0; k < 8; k++) c = c & 1 ? (c >> 1) ^ 0xEDB88320u : c >> 1;
    }
    return ~c;
}

int fw_leg_of(const fw_t *f, int bus, unsigned id) {
    for (int i = 0; i < FW_N; i++)
        if (f->addr[i] == id && f->bus_of[i] == bus) return i;
    return -1;
}

static bool refuse(fw_t *f, const char *why) {
    snprintf(f->err, sizeof f->err, "config: %s", why);
    return false;
}

/* struct.pack("<{N}B{N}b{N}h{N}H", ...), N = FW_N: what the host's crc32 is over */
static uint32_t config_crc(const uint8_t *addr, const int8_t *sign, const int16_t *turns, const uint16_t *current) {
    uint8_t raw[6 * FW_N];
    memcpy(raw, addr, FW_N);
    memcpy(raw + FW_N, sign, FW_N);
    for (int i = 0; i < FW_N; i++) {
        raw[2 * FW_N + 2 * i] = (uint8_t)(turns[i] & 0xFF);
        raw[2 * FW_N + 2 * i + 1] = (uint8_t)((uint16_t)turns[i] >> 8);
        raw[4 * FW_N + 2 * i] = (uint8_t)(current[i] & 0xFF);
        raw[4 * FW_N + 2 * i + 1] = (uint8_t)(current[i] >> 8);
    }
    return fw_crc32(raw, sizeof raw);
}

bool fw_config(fw_t *f, double now, const uint8_t *addr, const int8_t *sign, const int16_t *turns, const uint16_t *current) {
    unsigned seen = 0;
    for (int i = 0; i < FW_N; i++) {
        if (addr[i] < 1 || addr[i] > FW_N || (seen >> addr[i] & 1)) return refuse(f, "addresses must be 1-" FW_STR(FW_N) ", each once");
        seen |= 1u << addr[i];
        if (FW_RATIO_OF(i) != FW_RATIO_OF(addr[i] - 1)) return refuse(f, "legs of different gears do not swap addresses");
        if (sign[i] != 1 && sign[i] != -1) return refuse(f, "a sign is +1 or -1");
        if (turns[i] > FW_MAX_TURNS || turns[i] < -FW_MAX_TURNS) return refuse(f, "a turn count is within +-" FW_STR(FW_MAX_TURNS));
        if (current[i] < FW_CURRENT_MA_MIN || current[i] > FW_CURRENT_MA_CAP) return refuse(f, "a working current is within " FW_STR(FW_CURRENT_MA_MIN) "-" FW_STR(FW_CURRENT_MA_CAP) " mA");
    }
    /* the wiring is never re-mapped under power: only while the machine is booting (a boot waiting for it, or one under
     * way) or off. Anywhere else the answer is no, even for the wiring it already has (nothing to resend then). */
    if (f->state != FW_OFF && f->state != FW_BOOTING) return refuse(f, "the machine is not off or booting: Release first");
    uint32_t crc = config_crc(addr, sign, turns, current);
    if (f->cal_valid && crc == f->cfg_crc) return true; /* the host asking again (its reply was lost) */
    if (f->cal_valid) { /* another wiring: start over, as a reset would (the USB link stays; the boot asks every drive 0x3A again) */
        bool held = false;
        for (int i = 0; i < FW_N; i++) held = held || f->leg[i].drive == DV_ON;
        if (f->ndue || f->nctl || held || (fw_legs_where(f, 2) & ~f->fresh_mask)) /* a Release still to finish, a frame waiting, a drive enabled or held: not the moment
            * to forget them all. A fresh drive's enabled is its power-up state, which its own boot ends (fw_boot.c): the wiring is taken while it is waited out,
            * as it is anywhere in a boot (until 12-11 evening it was refused with "Release it", which a boot does not take) */
            return refuse(f, "a command is still being carried out, or a drive is enabled or held: Release it, wait for off, then CONFIG");
        fw_cfg_t c = f->cfg;
        fw_port p = f->port;
        fw_bus saved[FW_NB];
        uint32_t offs = f->bus_fault_n;
        fw_diagrec dg = f->dg;
        bool unpowered = f->unpowered;
        unsigned fresh = 0; /* by the new leg numbers: what is waited out is a physical drive (its address), and a CONFIG may give its address to another leg */
        double up_at = f->up_at, heard[FW_N], en[FW_N], by[FW_N], ref[FW_N];
        bool amb[FW_N];
        for (int i = 0; i < FW_N; i++) {
            int j = -1; /* the leg that held this address (every address 1-FW_N is held once, above: always found once a wiring is known) */
            for (int k = 0; k < FW_N; k++)
                if (f->addr[k] == addr[i]) j = k;
            if (j < 0) { /* not known before: a drive nobody waited for */
                heard[i] = en[i] = NAN, by[i] = now + FW_MPWR_UP_S, ref[i] = NAN, amb[i] = false;
                continue;
            }
            fw_leg *l = &f->leg[j];
            if (f->fresh_mask >> j & 1) fresh |= 1u << i;
            heard[i] = l->up_heard, en[i] = l->up_en, by[i] = l->up_by;
            /* a drive read the same way keeps its reference: the angle it has, while it has one (a CONFIG rewires nothing the drive depends on, so
             * the window is not its origin: #524, the probe's +45 deg), else the angle it had before it went silent (q_ref). A drive read another
             * way boots again from the window: its angle means something else now. */
            bool same = f->cfg.sign[j] == sign[i], has = f->qok_mask >> j & 1;
            ref[i] = !same ? NAN : has ? l->q : l->q_ref, amb[i] = same && !has && l->amb;
        }
        memcpy(saved, f->bus, sizeof saved); /* the bus-off history (3 in 10 s) is the controller's, not the wiring's */
        fw_init(f, &c, &p, now);
        for (int k = 0; k < FW_NB; k++) {
            memcpy(f->bus[k].bus_offs, saved[k].bus_offs, sizeof saved[k].bus_offs);
            f->bus[k].quiet_until = saved[k].quiet_until;
        }
        f->bus_fault_n = offs;
        f->dg = dg; /* the last diagnosis and its count are the board's: fw_app.c tells a new one from the last one sent by the count, and this one may still wait for the port */
        f->unpowered = unpowered; /* what the supply's switch said is the switch's, not the wiring's (fw_supply): the drives it powered are fresh still */
        f->fresh_mask = f->reboot_mask = fresh;
        f->up_at = up_at;
        for (int i = 0; i < FW_N; i++) {
            fw_leg *l = &f->leg[i];
            l->up_heard = heard[i], l->up_en = en[i], l->up_by = by[i];
            l->up = (fresh >> i & 1) && now < fw_up_end(l);
            l->q_ref = ref[i], l->amb = amb[i]; /* the reference of its next origin (its angle, or the one it had before its drive went silent: fw_turn.c) is the
                                                 * drive's, not the wiring's: without it the origin takes the CONFIG's window, a whole turn off wherever the leg stands outside it */
        }
    }
    static const double zero[FW_N];
    fw_set_cal(f, zero, zero); /* the encoders' own zero; their error is the host's (calibration JSON "zero") */
    f->use_turns = true;
    f->cfg_crc = crc;
    int n[FW_NB] = {0};
    for (int i = 0; i < FW_N; i++) {
        int b = (addr[i] - 1) / FW_PER_BUS; /* FW_PER_BUS ids in a row on each bus (machine.h) */
        f->addr[i] = addr[i];
        f->bus_of[i] = (uint8_t)b;
        f->cfg.sign[i] = sign[i];
        f->turns[i] = f->picked[i] = turns[i];
        f->current_ma[i] = current[i];
        f->bus[b].legs[n[b]++] = i;
    }
    for (int k = 0; k < FW_NB; k++) f->bus[k].nlegs = n[k];
    return true;
}

bool fw_config_ref(fw_t *f, double now, const uint8_t *addr, const int8_t *sign, const int16_t *turns, const uint16_t *current, unsigned ref_mask, const float *q_ref) {
    for (int i = 0; i < FW_N; i++) {
        const double lim = (FW_MAX_TURNS + 1) * FW_TWO_PI / f->cfg.ratio[i]; /* a q_ref is within the turns a CONFIG may name */
        if ((ref_mask >> i & 1) && !(isfinite(q_ref[i]) && fabs((double)q_ref[i]) <= lim)) return refuse(f, "q_ref is finite and within +-" FW_STR(FW_MAX_TURNS) " turns");
    }
    if (!fw_config(f, now, addr, sign, turns, current)) return false;
    for (int i = 0; i < FW_N; i++) { /* a leg that has its angle, or the one it kept when its drive went silent, is the better reference; unless that one was
                                      * ambiguous (fw_turn_pick refused it): then the host's, which it stands behind (its last pose, its vision check) */
        fw_leg *l = &f->leg[i];
        if ((ref_mask >> i & 1) && !(f->qok_mask >> i & 1) && (!isfinite(l->q_ref) || l->amb)) {
            l->q_ref = (double)q_ref[i];
            l->amb = false;
        }
    }
    return true;
}

uint32_t fw_picked_crc(const fw_t *f) {
    int8_t sign[FW_N];
    int16_t t[FW_N];
    for (int i = 0; i < FW_N; i++) {
        sign[i] = (int8_t)f->cfg.sign[i];
        t[i] = (int16_t)f->picked[i];
    }
    return config_crc(f->addr, sign, t, f->current_ma);
}

/* ORIGIN: "the whole turn of each of these cranks, in the frame we report, is k" - the live re-zero. A boot reads each crank's fraction of a
 * turn off its encoder and takes the whole turns from the calibration (`turns`), so a leg that stands far from the pose the calibration was
 * made at reads wrong by whole 22.5 deg turns. Here the operator has said what a leg truly is: its q becomes (its fraction) + k turns, where
 * its fraction is q mod one turn (what the encoder says; the host's `zero` is the rest). c and the slew base move with q, so
 * N (q - c), what a drive is told, is the same number: nothing moves, nothing is written to a drive. Absolute, so a lost REPLY is
 * asked again harmlessly; `turns` (and so the CRC every STATUS reports) becomes k, which is what a boot at this pose needs, and the
 * host saves the same numbers. Only while no leg is driven (off, or stopped: braked and holding). */
bool fw_origin(fw_t *f, double now, const int16_t *turns) {
    f->now = now;
    f->err[0] = 0;
    if (!f->cal_valid) return refuse(f, "origin: no CONFIG yet");
    if (f->state != FW_OFF && f->state != FW_STOPPED) {
        snprintf(f->err, sizeof f->err, "origin: not while %s (off or stopped only: Stop first)", f->state == FW_ON ? "on" : f->state == FW_BOOTING ? "booting" : f->state == FW_FAULT ? "fault" : "enabling or clearing");
        return false;
    }
    if (f->qok_mask != FW_ALL_LEGS) return refuse(f, "origin: a leg has no crank angle yet");
    if (f->ndue || f->nctl) return refuse(f, "origin: a command is still being carried out: wait");
    for (int i = 0; i < FW_N; i++)
        if (turns[i] != FW_NO_TURN && (turns[i] > FW_MAX_TURNS || turns[i] < -FW_MAX_TURNS)) return refuse(f, "origin: a turn count is within +-" FW_STR(FW_MAX_TURNS));
    int8_t sign[FW_N];
    int16_t held[FW_N];
    for (int i = 0; i < FW_N; i++) {
        sign[i] = (int8_t)f->cfg.sign[i];
        if (turns[i] == FW_NO_TURN) {
            held[i] = (int16_t)f->turns[i];
            continue;
        }
        fw_leg *l = &f->leg[i];
        const double turn = FW_TWO_PI / f->cfg.ratio[i];
        double d = (turns[i] - floor(l->q / turn)) * turn;
        l->q += d;
        l->c += d;
        l->cmd += d;
        f->turns[i] = f->picked[i] = turns[i];
        held[i] = turns[i];
    }
    f->cfg_crc = config_crc(f->addr, sign, held, f->current_ma);
    fw_play_reset(&f->play);
    return true;
}
