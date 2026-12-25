/* Reader 1's checks of the check stroke (#341): prove on, mirrored signs, any pose, random events; and a Stop / a second silent leg / a late main loop at every ms of it.
 *   fuzz A B      seeds A..B          signs        the stroke, a Stop and a resume with every mix of cfg.sign
 *   stopscan      a Stop at every ms  mutescan     another leg silent from every ms on      gapscan      fw_run not called for G ms, at 40 places */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "ut.h"
#include "ut_drive.h"
int ut_failures, ut_checks;
#define CPD (16.0 * FW_ABS_AXIS / 360.0)
static uw w; static ubus b;
static int64_t off[FW_N];         /* the shaft's true place = off + pos (counts), 0 at the boot */
static double q0[FW_N]; static double sg[FW_N];
static double last5[FW_N]; static bool has5[FW_N];
static double max_step, max_away, max_travel; static int f5_dead, f5_braked, f30_many;
static uint64_t rng;
static uint32_t rnd(uint32_t n) { rng = rng * 6364136223846793005ULL + 1442695040888963407ULL; return (uint32_t)((rng >> 33) % n); }
static double shaft(int i) { return sg[i] * (double)(off[i] + b.d[i].pos) / CPD; } /* crank deg moved since the boot */
static int offs(void) { int n = 0; for (int i = 0; i < FW_N; i++) n += !b.d[i].enabled; return n; }

static void serve_all(void) {
    while (b.done < w.n) {
        fw_frame *fr = &w.fr[b.done++];
        int i = fr->id - 1; udrive *d = &b.d[i];
        int64_t p0 = d->pos;
        if (fr->d[0] == 0x92) { ud_track(d, w.now); p0 = d->pos; }
        if (fr->d[0] == 0xF5) {
            int32_t c = (int32_t)(((uint32_t)fr->d[4] << 16 | (uint32_t)fr->d[5] << 8 | fr->d[6]) << 8) >> 8;
            double x = sg[i] * (double)(off[i] + c) / CPD;
            if (has5[i] && fabs(x - last5[i]) > max_step) max_step = fabs(x - last5[i]);
            if (fabs(x - shaft(i)) > max_away) max_away = fabs(x - shaft(i));
            last5[i] = x; has5[i] = true;
            if (!d->enabled) f5_dead++;
            if (w.f.braked && (w.f.state == FW_STOPPED || w.f.state == FW_OFF)) f5_braked++;
        }
        if (fr->d[0] == 0xF3 && !fr->d[1] && w.f.state != FW_OFF && w.f.state != FW_BOOTING && offs() > 0 && d->enabled) f30_many++;
        ud_serve(&w, &b, fr);
        if (fr->d[0] == 0x92 && !d->mute && d->zeroes) off[i] += p0;
        if (w.n > UW_MAX - 64) { memmove(w.fr, w.fr + w.n - 32, 32 * sizeof w.fr[0]); memmove(w.t, w.t + w.n - 32, 32 * sizeof w.t[0]); memmove(w.bus, w.bus + w.n - 32, 32 * sizeof w.bus[0]); b.done -= w.n - 32; w.n = 32; }
    }
}
static void run(double until) { for (; w.now < until; w.now += 1e-4) { fw_run(&w.f, w.now); serve_all(); } }

static void boot(const double *q, int signs) {
    double zero[FW_N] = {0}, land[FW_N];
    memset(&b, 0, sizeof b); memset(off, 0, sizeof off); memset(has5, 0, sizeof has5);
    uw_init(&w);
    w.f.cfg.prove = true;
    for (int i = 0; i < FW_N; i++) {
        sg[i] = signs >> i & 1 ? -1 : 1; w.f.cfg.sign[i] = sg[i]; q0[i] = q[i];
        land[i] = q[i] * (FW_TWO_PI / 360.0);
        int64_t c = (int64_t)llround(sg[i] * q[i] * CPD);
        b.d[i].abs = ((c % FW_ABS_AXIS) + FW_ABS_AXIS) % FW_ABS_AXIS; b.d[i].zeroes = true;
    }
    fw_set_cal(&w.f, zero, land);
    run(0.6);
    if (w.f.state != FW_OFF || w.f.qok_mask != FW_ALL_LEGS) printf("boot: state %d qok %x %s\n", w.f.state, w.f.qok_mask, w.f.fault);
    max_step = max_away = max_travel = 0; f5_dead = f5_braked = f30_many = 0;
}
static double err_q(void) { double e = 0; for (int i = 0; i < FW_N; i++) e = fmax(e, fabs(w.f.leg[i].q * 360 / FW_TWO_PI - q0[i] - shaft(i))); return e; } /* the core's crank angle against the shaft's */
static double travel(void) { double e = 0; for (int i = 0; i < FW_N; i++) e = fmax(e, fabs(shaft(i))); return e; }
static double run_enabling(double cap) { double t0 = w.now; while (w.f.state == FW_ENABLING && w.now < t0 + cap) { run(w.now + 1e-3); max_travel = fmax(max_travel, travel()); } return w.now - t0; }
static const double HOME[FW_N] = {-12.4, 12.4, -12.4, 12.4, -12.4, 12.4};
static const char *ST[] = {"booting", "off", "enabling", "on", "stopped", "fault", "clearing"};

static int signs(void) {
    int bad = 0;
    for (int s = 0; s < 64; s++) for (int cut = 0; cut < 3; cut++) {
        boot(HOME, s);
        fw_power(&w.f, w.now, FW_POWER_ENABLE);
        if (cut == 1) { run(w.now + 0.9); fw_power(&w.f, w.now, FW_POWER_STOP); run(w.now + 0.3); fw_power(&w.f, w.now, FW_POWER_ENABLE); } /* resumed about 0.9 deg away: the target is not 0 there */
        if (cut == 2) b.d[s % 6].hang_on = 2;
        double at = travel(); max_step = 0;
        run_enabling(9);
        bool ok = w.f.state == FW_ON && max_step < 0.35 && err_q() < 0.02 && (cut == 1 ? fabs(travel() - at) < 0.05 && at > 0.5 : travel() < 0.02) && max_travel < 1.4;
        if (!ok && bad++ < 8) printf("signs %02x cut %d: %s step %.3f err %.3f at %.3f end %.3f most %.3f %s\n", s, cut, ST[w.f.state], max_step, err_q(), at, travel(), max_travel, w.f.fault);
        max_travel = 0;
    }
    printf("signs: %d bad of 192\n", bad);
    return bad;
}

/* what an operator does to be on again; the words of each refusal are counted */
static struct { char s[64]; int n; } why[64]; static int nwhy;
static void note(const char *s) { char k[64]; int j = 0; for (const char *p = s; *p && j < 63; p++) if (!(*p >= '0' && *p <= '9')) k[j++] = *p; k[j] = 0; for (int i = 0; i < nwhy; i++) if (!strcmp(why[i].s, k)) { why[i].n++; return; } if (nwhy < 64) { strcpy(why[nwhy].s, k); why[nwhy++].n = 1; } }
static bool operate(double cap, int *releases) {
    double t0 = w.now;
    while (w.now < t0 + cap) {
        run(w.now + 0.1);
        if (w.f.state == FW_ENABLING || w.f.state == FW_CLEARING || w.f.state == FW_BOOTING) continue;
        if (w.f.state == FW_ON) { run(w.now + 0.4); if (w.f.state == FW_ON) return true; continue; }
        bool trip = false; for (int i = 0; i < FW_N; i++) trip |= b.d[i].tripped;
        if (trip) { for (int i = 0; i < FW_N; i++) b.d[i].tripped = false; run(w.now + 0.1); }
        if (fw_power(&w.f, w.now, FW_POWER_ENABLE)) continue;
        note(w.f.err);
        if (strstr(w.f.err, "Clear first") && fw_power(&w.f, w.now, FW_POWER_CLEAR)) continue;
        if (strstr(w.f.err, "Release")) { if (fw_power(&w.f, w.now, FW_POWER_RELEASE)) (*releases)++; else note(w.f.err); }
    }
    return false;
}

static void heal(void) { for (int i = 0; i < FW_N; i++) { udrive *d = &b.d[i]; d->mute = d->frozen = d->hold31 = d->stuck_on = false; d->hang_on = d->skip_f3_on = 0; d->trail = 0; memset(d->deaf, 0, sizeof d->deaf); } w.refuse = false; }

static int fuzz(int a, int z) {
    int bad = 0, states[8] = {0}, dead_off = 0, on_n = 0, rel = 0; double worst_en = 0, worst_step = 0, worst_away = 0, worst_travel = 0; int provings = 0;
    for (int seed = a; seed <= z; seed++) {
        rng = (uint64_t)seed * 2654435761ULL + 1; for (int k = 0; k < 5; k++) rnd(2);
        double q[FW_N]; int kind = (int)rnd(4);
        for (int i = 0; i < FW_N; i++) { double lo = i % 2 ? -115.0 : -135.7, hi = i % 2 ? 135.7 : 115.0; q[i] = kind == 0 ? HOME[i] : kind == 1 ? (i % 2 ? 80 : -80) : kind == 2 ? HOME[i] + (rnd(2) ? 17.0 : 22.5) * (i == (int)rnd(6)) : lo + (hi - lo) * rnd(10001) / 10000.0; }
        boot(q, (int)rnd(64));
        for (int i = 0; i < FW_N; i++) b.d[i].hang_on = rnd(3) ? 0 : (int)rnd(5);
        double en0 = NAN, until = w.now + 8.0; double tag = 10; bool usb = rnd(2);
        fw_power(&w.f, w.now, FW_POWER_ENABLE);
        while (w.now < until) {
            uint32_t op = rnd(1000); int l = (int)rnd(FW_N);
            if (op < 3) fw_power(&w.f, w.now, FW_POWER_STOP);
            else if (op < 12) fw_power(&w.f, w.now, FW_POWER_ENABLE);
            else if (op < 14) fw_power(&w.f, w.now, FW_POWER_RELEASE);
            else if (op < 15) fw_power(&w.f, w.now, FW_POWER_CLEAR);
            else if (op < 18) b.d[l].hang_on = 1 + (int)rnd(4);
            else if (op < 21) b.d[l].mute ^= 1;
            else if (op < 25) b.d[l].hold31 ^= 1;
            else if (op < 26) b.d[l].stuck_on ^= 1;
            else if (op < 28) b.d[l].skip_f3_on = (int)rnd(4);
            else if (op < 30) w.refuse ^= 1;
            else if (op < 32) fw_bus_off(&w.f, w.now, (int)rnd(2));
            else if (op < 34) b.d[l].deaf[0x92] ^= 1;
            else if (op < 35) fw_fail(&w.f, "another fault", false);
            else if (op < 37) b.d[l].trail = rnd(2) ? 0 : 0.36 * CPD * rnd(100) / 100;
            else if (op < 45) { w.refuse = false; for (int i = 0; i < FW_N; i++) b.d[i].mute = b.d[i].hold31 = false; }
            else if (op < 47) usb = !usb;
            if (usb && w.f.state == FW_ON) { double h[FW_N]; for (int i = 0; i < FW_N; i++) h[i] = w.f.leg[i].q; fw_usb(&w.f, w.now, h, tag, true); }
            tag += 1.25e-3;
            if (rnd(200) == 0) w.now += 1e-3 * rnd(30); /* the main loop late */
            bool was = fw_proving(&w.f);
            run(w.now + 1e-3);
            provings += fw_proving(&w.f) && !was;
            states[w.f.state]++;
            if (w.f.state == FW_ENABLING) { if (isnan(en0)) en0 = w.now; worst_en = fmax(worst_en, w.now - en0); } else en0 = NAN;
            if (w.f.state == FW_ON) {
                on_n++;
                if (w.f.unproven || w.f.unzeroed || offs()) { if (bad++ < 12) printf("seed %d t %.3f: ON with unproven %x unzeroed %x, %d drives off\n", seed, w.now, w.f.unproven, w.f.unzeroed, offs()); break; }
                for (int i = 0; i < FW_N; i++) if (b.d[i].hung) { if (bad++ < 12) printf("seed %d t %.3f: ON with leg %d hung\n", seed, w.now, i); }
                if (err_q() > 0.6) { if (bad++ < 12) printf("seed %d t %.3f: ON with q %.2f deg off the shaft\n", seed, w.now, err_q()); break; }
            }
            if ((w.f.state == FW_FAULT || w.f.state == FW_STOPPED) && offs() == 1) dead_off++;
            if ((w.f.state == FW_FAULT || w.f.state == FW_STOPPED || w.f.state == FW_ON) && offs() > 1) { if (bad++ < 12) printf("seed %d t %.3f: %s with %d drives off\n", seed, w.now, ST[w.f.state], offs()); break; }
        }
        if (f5_braked) { if (bad++ < 12) printf("seed %d: %d F5 to a braked machine\n", seed, f5_braked); }
        if (f30_many) { if (bad++ < 12) printf("seed %d: an F3 0 with another drive off\n", seed); }
        worst_step = fmax(worst_step, max_step); worst_away = fmax(worst_away, max_away); worst_travel = fmax(worst_travel, travel());
        if (max_step > 0.6) { if (bad++ < 12) printf("seed %d: F5 step %.2f deg, away %.2f\n", seed, max_step, max_away); }
        heal();
        int r = 0;
        if (!operate(25, &r)) { if (bad++ < 12) printf("seed %d: not on again after all was well: %s unproven %x unzeroed %x follow %x err '%s' fault '%.90s'\n", seed, ST[w.f.state], w.f.unproven, w.f.unzeroed, w.f.follow_mask, w.f.err, w.f.has_fault ? w.f.fault : ""); }
        rel += r;
    }
    printf("fuzz %d-%d: bad %d; ms by state", a, z, bad);
    for (int s = 0; s < 7; s++) printf(" %s %d", ST[s], states[s]);
    printf("; strokes %d; ms in fault or stopped with one drive off %d; releases needed %d; longest enabling %.2f s; largest F5 step %.3f, target from shaft %.3f, travel %.3f deg\n", provings, dead_off, rel, worst_en, worst_step, worst_away, worst_travel);
    for (int i = 0; i < nwhy; i++) printf("   refused %5d  %s\n", why[i].n, why[i].s);
    return bad;
}

static int stopscan(int what) { /* what 0: a Stop; 1: leg 2 silent from then on; 2: another fault */
    int n[8][8] = {{0}}, rel = 0, never = 0, one_off = 0, tot = 0; double first = NAN, last = NAN;
    for (int ms = 0; ms < 3600; ms += 2) {
        boot(HOME, 0); b.d[4].hang_on = 1;
        fw_power(&w.f, w.now, FW_POWER_ENABLE);
        run(w.now + ms * 1e-3);
        if (w.f.state != FW_ENABLING) break;
        tot++;
        if (what == 0) fw_power(&w.f, w.now, FW_POWER_STOP); else if (what == 1) b.d[2].mute = true; else fw_fail(&w.f, "another fault", false);
        run(w.now + 1.0);
        int s1 = w.f.state, o = offs();
        n[s1][o]++;
        if (o == 1 && (s1 == FW_STOPPED || s1 == FW_FAULT)) { one_off++; if (isnan(first)) first = ms; last = ms; }
        heal();
        int r = 0; if (!operate(20, &r)) { never++; if (never < 5) printf("  %d ms: never on: %s %s %s\n", ms, ST[w.f.state], w.f.err, w.f.fault); }
        rel += r > 0;
    }
    printf("%s at each 2 ms of an Enable whose leg 4 comes up deaf once: %d moments; ", what == 0 ? "a Stop" : what == 1 ? "leg 2 silent" : "a fault", tot);
    for (int s = 0; s < 7; s++) for (int o = 0; o < 7; o++) if (n[s][o]) printf("%s with %d off: %d; ", ST[s], o, n[s][o]);
    printf("one drive left without torque: %d (from %.0f to %.0f ms); a Release was needed: %d; never on: %d\n", one_off, first, last, rel, never);
    for (int i = 0; i < nwhy; i++) printf("   refused %5d  %s\n", why[i].n, why[i].s);
    nwhy = 0;
    return never;
}
static int gapscan(void) {
    for (int g = 1; g <= 200; g = g < 10 ? g + 3 : g * 2) {
        double st = 0, aw = 0; int on = 0, n = 0;
        for (int at = 0; at < 1500; at += 37) {
            boot(HOME, 0); fw_power(&w.f, w.now, FW_POWER_ENABLE);
            while (!fw_proving(&w.f)) run(w.now + 1e-3);
            run(w.now + at * 1e-3); max_step = max_away = 0;
            w.now += g * 1e-3; run_enabling(5); on += w.f.state == FW_ON; n++; st = fmax(st, max_step); aw = fmax(aw, max_away);
        }
        printf("fw_run late by %3d ms: %d of %d on; largest F5 step %.3f deg, target from shaft %.3f deg\n", g, on, n, st, aw);
    }
    return 0;
}
int main(int c, char **v) {
    if (c < 2) return 2;
    if (!strcmp(v[1], "signs")) return signs() != 0;
    if (!strcmp(v[1], "stopscan")) return (stopscan(0) + stopscan(1) + stopscan(2)) != 0;
    if (!strcmp(v[1], "gapscan")) return gapscan();
    return fuzz(atoi(v[2]), atoi(v[3])) != 0;
}
