/* The scripted power-up of the six drives, shared by the power-up tests (ut_powerup.c, ut_powerup_legs.c). The tests set when each drive answers,
 * says enabled, ends its power-up, stops answering or is mute (pu_ans, pu_en, pu_rdy, pu_gone, pu_hush); pu_run steps the core and answers
 * its frames. Its one check is of the setup itself: with no drive powered the core is in fault and none is booted. */
#include "fw_cfg.h"
#include "ut.h"
#if FW_N == 6
#include <math.h>
#include <string.h>

#include "ut.h"
#include "ut_powerup_fix.h"

uw pu_w;
ubus pu_b;
double pu_t_on;              /* when the switch went on */
double pu_ans[FW_N];         /* s after pu_t_on drive i first answers (< 0: never) */
double pu_en[FW_N];          /* s after pu_t_on drive i says enabled (< 0: it powers up disabled) */
double pu_rdy[FW_N];         /* s after pu_t_on drive i's power-up ends: it loads its power-up state (count 0 where it stands; enabled when en >= 0) */
double pu_gone[FW_N];        /* s after pu_t_on drive i stops answering (0: never) */
int pu_hush_leg = -1;        /* a drive whose answers are lost from pu_hush[0] to pu_hush[1] s after pu_t_on (-1: none) */
double pu_hush[2];
bool pu_said_en[FW_N], pu_up_done[FW_N];
bool pu_powering[FW_N];      /* drive i is between its supply's on and its power-up's end */
int pu_wrote_enabled;        /* settings, zeroes or F5s that reached a drive while it was enabled */
int pu_wrote_early;          /* settings, zeroes, F5s or F3s that reached a drive before its power-up ended (each is undone or not taken) */

static bool acts(uint8_t c) { /* a frame that writes a setting, zeroes or moves */
    return c == 0x92 || c == 0xF5 || c == 0x8C || c == 0x82 || c == 0x83 || c == 0x96 || c == 0x95 || c == 0x9D || c == 0x4A || c == 0x01;
}

static void script(void) { /* the drives at pu_w.now, by their power-up times */
    for (int i = 0; i < FW_N; i++) {
        pu_b.d[i].mute = pu_ans[i] < 0 || pu_w.now < pu_t_on + pu_ans[i] || (pu_gone[i] > 0 && pu_w.now >= pu_t_on + pu_gone[i]) ||
                         (i == pu_hush_leg && pu_w.now >= pu_t_on + pu_hush[0] && pu_w.now < pu_t_on + pu_hush[1]);
        if (!pu_said_en[i] && pu_en[i] >= 0 && pu_w.now >= pu_t_on + pu_en[i]) {
            pu_said_en[i] = true;
            pu_b.d[i].enabled = true;
            pu_b.d[i].tgt = pu_b.d[i].pos;
        }
        if (pu_powering[i] && !pu_up_done[i] && pu_w.now >= pu_t_on + pu_rdy[i]) { /* its power-up state, over whatever it was sent before */
            pu_up_done[i] = true;
            pu_powering[i] = false;
            pu_b.d[i].enabled = pu_en[i] >= 0;
            pu_b.d[i].pos = pu_b.d[i].tgt = 0;
        }
    }
}

void pu_run(double until) {
    for (; pu_w.now < until; pu_w.now += 1e-4) {
        script();
        fw_run(&pu_w.f, pu_w.now);
        while (pu_b.done < pu_w.n) {
            const fw_frame *fr = &pu_w.fr[pu_b.done++];
            udrive *d = &pu_b.d[fr->id - 1];
            int k = fr->id - 1;
            if (d->enabled && acts(fr->d[0])) pu_wrote_enabled++;
            if (pu_powering[k] && !d->mute && (acts(fr->d[0]) || fr->d[0] == 0xF3)) pu_wrote_early++;
            if (fr->d[0] == 0x92 && !d->mute && !pu_powering[k]) d->pos = d->tgt = 0; /* its counter is zero where the shaft stands (the shared script leaves it); not taken by a drive still powering up */
            ud_serve(&pu_w, &pu_b, fr);
        }
    }
}

int pu_sent(int leg, int code) { return pu_b.d[leg].sent[code]; }

/* a G474 that reset: its supply's switch is off (the gate's pull-down), no drive answers, the boot fails (the bench before `power motor on`) */
void pu_unpowered(void) {
    memset(&pu_b, 0, sizeof pu_b);
    memset(pu_up_done, 0, sizeof pu_up_done);
    memset(pu_said_en, 0, sizeof pu_said_en);
    memset(pu_powering, 0, sizeof pu_powering);
    memset(pu_gone, 0, sizeof pu_gone);
    pu_hush_leg = -1;
    pu_wrote_enabled = pu_wrote_early = 0;
    for (int i = 0; i < FW_N; i++) {
        pu_b.d[i].pos = 12345 + 100 * i;
        pu_b.d[i].abs = 1000 + 50 * i;
        pu_ans[i] = pu_en[i] = pu_rdy[i] = -1;
    }
    pu_t_on = INFINITY;
    uw_init(&pu_w);
    uw_identity_cal(&pu_w);
    pu_b.done = 0;
    pu_run(1.0);
    CHECK(pu_w.f.state == FW_FAULT && pu_w.f.booted_mask == 0 && pu_w.f.qok_mask == 0);
}

void pu_switch_on(void) {
    pu_t_on = pu_w.now;
    for (int i = 0; i < FW_N; i++) { /* a drive that had no power: nothing of its volatile state is left, and its count is its raw angle until its power-up ends */
        pu_b.d[i].enabled = pu_b.d[i].tripped = false;
        pu_b.d[i].pos = pu_b.d[i].tgt = 4000 + 700 * i;
        pu_up_done[i] = pu_said_en[i] = false;
        pu_powering[i] = true;
        if (pu_rdy[i] < 0) pu_rdy[i] = pu_en[i] >= 0 ? pu_en[i] + UP_END : pu_ans[i] + UP_END_0;
    }
    fw_supply(&pu_w.f, pu_w.now, true);
}

double pu_last_en(void) { /* s after the switch the last drive said enabled */
    double m = 0;
    for (int i = 0; i < FW_N; i++) m = fmax(m, pu_en[i]);
    return m;
}

void pu_staggered(void) { /* six drives, each at its own time: the order the bench showed is none in particular */
    static const double A[FW_N] = {0.60, 0.95, 0.70, 0.62, 0.90, 0.80}, E[FW_N] = {0.10, 0.20, 0.05, 0.30, 0.15, 0.25};
    for (int i = 0; i < FW_N; i++) pu_ans[i] = A[i], pu_en[i] = A[i] + E[i], pu_rdy[i] = -1;
}
#else
typedef int ut_powerup_fix_is_for_another_machine;
#endif
