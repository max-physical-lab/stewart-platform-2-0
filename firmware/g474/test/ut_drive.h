/* Six scripted SERVO42Ds for the C unit tests of the boot and the power states: they answer what the core asks
 * (settings reads and writes, 0x3A/0x3E/0x31/0x35, F3 F7 0x92 0x3D), with the registers of the factory drive (its settings table was removed in ed074840),
 * and can be told to refuse a write, to stay mute or to wake up enabled (the co-simulation has the
 * real Drive models; this is for the cases only C can reach). Identity wiring: address leg + 1, bus leg / 2. */
#ifndef UT_DRIVE_H
#define UT_DRIVE_H
#include <math.h>
#include <string.h>

#include "ut_world.h"

typedef struct {
    uint8_t reg[256][3][8];  /* a written setting: [code][sub + 1][bytes] (sub -1: none) */
    int len[256][3];         /* its length, 0: never written */
    int refuse;              /* a write of this code is answered with status 0 (0: none) */
    bool mute, enabled, tripped;
    bool stale;
    double lag;              /* s: > 0, the shaft follows its F5 target with this first-order lag (a loaded drive behind a swing, #382); 0: at the ceiling */
    bool frozen;             /* an F5 does not move it (the silent hang of bench 2026-11-25: on, untripped, deaf to F5); else its position becomes the F5's at once */
    bool hold31;             /* 0x31 (position) requests are not answered: everything else is */
    bool zeroes;             /* a 0x92 makes where it stands its 0, as the real one's does; else its 0x31 goes on counting (scripts whose frames are pinned) */
    int hang_on;             /* this many of its next F3 1 leave it deaf to F5 until its next F3 0 (#341: it reports on, untripped, and stands still) */
    bool hung;
    double trail;            /* counts: > 0, the shaft stands until its target is farther than this, then follows this far behind (friction) */
    int skip_f3_on;          /* this many F3 1 are lost before it takes one (a frame lost on a loaded bus) */
    bool stuck_on;           /* an F3 0 is not taken: it stays enabled (a drive that refuses to be disabled) */
    int64_t pos, abs;        /* 0x31, 0x35 counts */
    int64_t tgt;             /* the F5 target (counts): the shaft moves toward it at the physical ceiling, as of the last read or F5 (ud_track); a drive
                              * a test starts enabled holds its own reference: set tgt = pos */
    double t_mv;             /* that time; t_seen: a time has been set */
    bool t_seen;
    int sent[256];           /* frames of this first byte seen, by code */
    int writes;              /* settings written */
    int32_t perr;            /* 0x39: the position error (counts, 51200 a motor turn) */
    int16_t rpm;             /* 0x32: the speed */
    uint8_t io;              /* 0x34: the IO port byte */
    bool deaf[256];          /* a request of this code (a 0x00 read: of the code it reads) is not answered: the rest is */
    int nack;                /* ack-mode replies it would have sent unasked (never in this scripted model) */
} udrive;

typedef struct { udrive d[FW_N]; int done; } ubus;

static inline void ud_reply(uw *w, int drive, const uint8_t *p, int n) { /* drive: the physical drive (its address - 1); the leg that reads it is the one wired to that address */
    fw_frame r;
    int leg = drive;
    for (int k = 0; k < FW_N; k++)
        if (w->f.addr[k] == drive + 1) leg = k;
    can42d_make(&r, (uint8_t)(drive + 1), p, (uint8_t)n);
    fw_can_rx(&w->f, w->now, leg, r.d, r.dlc, w->now);
}

static inline void ud_store(udrive *d, int code, int sub, const uint8_t *v, int n) {
    memcpy(d->reg[code][sub + 1], v, (size_t)n);
    d->len[code][sub + 1] = n;
}

/* the shaft of a live drive moves toward its F5 target at most at the slew (FW_SLEW, crank rad/s, through the gear; 16384 counts a motor
 * turn) since the last time it was advanced; a frozen drive (scripted pos) does not move. The first call only sets the clock. */
static inline void ud_track(udrive *d, double now) {
    if (!d->t_seen) { d->t_seen = true; d->t_mv = now; return; }
    double dt = now - d->t_mv;
    d->t_mv = now;
    if (dt <= 0 || d->frozen || d->hung) return;
    double step = dt * FW_SLEW(0) * FW_RATIO_OF(0) * (FW_ABS_AXIS / FW_TWO_PI), e = (double)(d->tgt - d->pos);
    if (d->trail > 0) e = e > d->trail ? e - d->trail : e < -d->trail ? e + d->trail : 0.0;
    if (d->lag > 0) e *= 1.0 - exp(-dt / d->lag);
    int64_t moved = (int64_t)llround(e > step ? step : e < -step ? -step : e);
    d->pos += moved, d->abs += moved;
}

/* one frame the core sent, answered */
static inline void ud_serve(uw *w, ubus *b, const fw_frame *fr) {
    int leg = fr->id - 1;
    udrive *d = &b->d[leg];
    uint8_t code = fr->d[0];
    d->sent[code]++;
    if (d->mute || d->deaf[code == 0x00 ? fr->d[1] : code]) return;
    uint8_t p[8];
    int64_t v;
    switch (code) {
    case 0x00: { /* read a setting: [00 code sub?] */
        int rc = fr->d[1], sub = fr->dlc == 4 ? fr->d[2] : -1;
        p[0] = (uint8_t)rc;
        if (d->len[rc][sub + 1]) {
            memcpy(p + 1, d->reg[rc][sub + 1], 7);
            ud_reply(w, leg, p, 1 + d->len[rc][sub + 1]);
        } else if (rc == 0x9D) { /* the factory's: stall guard off */
            memset(p + 1, 0, 5);
            ud_reply(w, leg, p, 6);
        } else {
            p[1] = p[2] = 0xFF; /* not set / unsupported */
            ud_reply(w, leg, p, 3);
        }
        break;
    }
    case 0x39: p[0] = code; for (int i = 0; i < 4; i++) p[1 + i] = (uint8_t)((uint32_t)d->perr >> (8 * (3 - i))); ud_reply(w, leg, p, 5); break;
    case 0x32: p[0] = code; p[1] = (uint8_t)((uint16_t)d->rpm >> 8); p[2] = (uint8_t)d->rpm; ud_reply(w, leg, p, 3); break;
    case 0x34: p[0] = code; p[1] = d->io; ud_reply(w, leg, p, 2); break;
    case 0x3A: case 0x3E: p[0] = code; p[1] = code == 0x3A ? d->enabled : d->tripped; ud_reply(w, leg, p, 2); break;
    case 0x31: case 0x35:
        if (code == 0x31 && d->hold31) break;
        if (code == 0x31) ud_track(d, w->now);
        v = code == 0x31 ? d->pos : d->abs;
        p[0] = code;
        for (int i = 0; i < 6; i++) p[1 + i] = (uint8_t)(v >> (8 * (5 - i)));
        ud_reply(w, leg, p, 7);
        break;
    case 0x40: p[0] = 0x40; p[1] = 0x12; p[2] = 1; p[3] = 0; p[4] = 9; ud_reply(w, leg, p, 5); break; /* (a real drive's: 40 12 01 00 09 + crc) */
    case 0x8C: case 0x82: case 0x83: case 0x95: case 0x4A: case 0x96: case 0x9D: case 0x98: case 0x01: case 0x84: case 0x9B: {
        bool ok = d->refuse != code;
        if (ok) {
            d->writes++;
            if (code == 0x96) ud_store(d, 0x96, fr->d[1], fr->d + 2, 4);
            else if (code == 0x8C) ud_store(d, code, -1, fr->d + 1, 2);
            else if (code == 0x82 || code == 0x4A || code == 0x84 || code == 0x9B) ud_store(d, code, -1, fr->d + 1, 1);
            else if (code == 0x83) ud_store(d, code, -1, fr->d + 1, 2);
            else if (code == 0x95) ud_store(d, code, -1, fr->d + 1, 3);
            else if (code == 0x9D) ud_store(d, code, -1, fr->d + 1, 5); /* on, time hi lo, err hi lo */
            else if (code == 0x98) ud_store(d, code, -1, fr->d + 1, 4);
        }
        p[0] = code;
        if (code == 0x01) {
                p[1] = d->stale && fr->d[1] == 0x35 ? 0x31 : fr->d[1]; /* (`stale`: the 0x31 write's answer once more, in the 0x35 write's place) */
                d->stale = d->stale && fr->d[1] != 0x35;
                p[2] = ok;
                ud_reply(w, leg, p, 3);
            }
        else { p[1] = code == 0x83 && ok ? 2 : ok; ud_reply(w, leg, p, 2); }
        break;
    }
    case 0xF3:
        if (fr->d[1] && d->skip_f3_on > 0) d->skip_f3_on--;
        else if (!fr->d[1] && d->stuck_on) break;
        else {
            ud_track(d, w->now);
            d->hung = fr->d[1] && !d->enabled && d->hang_on > 0;
            if (d->hung) d->hang_on--;
            d->enabled = fr->d[1] != 0;
        }
        break;
    case 0xF5: /* the F5 target: the shaft follows it at the physical ceiling (ud_track), not at once */
        if (!d->frozen) {
            ud_track(d, w->now);
            d->tgt = (int32_t)(((uint32_t)fr->d[4] << 16 | (uint32_t)fr->d[5] << 8 | fr->d[6]) << 8) >> 8;
        }
        break;
    case 0xF7: /* brakes to rest where it is (id3 §2: ~0.1 s; at once here) and holds there */
        ud_track(d, w->now);
        d->tgt = d->pos;
        break;
    case 0x92:
        if (d->zeroes) d->pos = d->tgt = 0;
        break;
    case 0x3D: break;
    default: break;
    }
}

/* the core run to `until`, every frame it sends answered at once (the next 0.1 ms step) */
static inline void ud_run(uw *w, ubus *b, double until) {
    for (; w->now < until; w->now += 1e-4) {
        fw_run(&w->f, w->now);
        while (b->done < w->n) ud_serve(w, b, &w->fr[b->done++]);
    }
}
#endif
