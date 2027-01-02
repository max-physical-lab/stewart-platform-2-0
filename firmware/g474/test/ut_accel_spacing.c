/* What accel_check (fw_admit.c) reads of a pose stream whose tag spacing changes (max-physical-lab/stewart-platform-2-0#1309, the
 * tag grid): the board takes v = dq / dt per frame and reads |v2 - v1| / ((dt + dt_prev) / 2) against FW_ACCEL_LIM, whatever the spacings are
 * (the gap() floor, FW_PLAY_DT, only touches the playout's extrapolation). A stream whose velocity is stepped (semi-implicit Euler over the whole
 * span between two tags, acceleration +-A) reads A * 2 rho / (1 + rho) with rho = s2 / s1: a rise in spacing is dear (1.1 -> 3771, 1.25 -> 4000,
 * 1.667 -> 4500 at A = 3600), a fall is cheap. A cap a <= A_G (1 + rho) / (2 rho) makes any ratio read A_G.
 *
 * The cells are the verifier's U1/U7 probe, kept as a unit test: cases that must pass (the board admits them, with its peak under the
 * budget), controls that must fault (the board does fault a step the cap would have refused, so the passes mean something), and the joint
 * budget at the least spacing: the filter's cap A_G plus the trim ramp's acceleration plus the host's f32 rounding must stay under
 * FW_ACCEL_LIM. A_G is derived here from those three terms, as the host derives it (tag_grid.rs); a larger A_G (4500) faults. */
#include "fw_cfg.h"
#include "ut.h"
#if FW_N == 6
#include <math.h>
#include <string.h>
#include "fw_cfg.h"
#include "ut.h"
#include "ut_drive.h"

#define PI 3.14159265358979323846
#define DEG (180.0 / PI)

static uw w;
static ubus b;

typedef struct {
    int n;
    double s[6000]; /* the tag spacings, s */
    double a_deg;   /* the filter's acceleration, deg/s^2 (0: at rest) */
    int cap;        /* the filter's acceleration is limited by the spacing ratio: a <= a_deg (1 + rho) / (2 rho) */
    double ramp_deg; /* the trim ramp's acceleration added, same sign as the filter's, deg/s^2 */
    double q0;      /* the pose the stream rests at, rad */
    double err;     /* the host's f32 rounding at its worst: +-err added to q, alternating tick by tick, rad */
} stream;

typedef struct {
    int faulted;
    double peak; /* the board's own reading (what accel_check computes from the q it was sent), deg/s^2 */
} outcome;

static void on(void) {
    memset(&b, 0, sizeof b);
    uw_init(&w);
    uw_identity_cal(&w);
    b.done = 0;
    ud_run(&w, &b, 0.6);
    fw_power(&w.f, w.now, FW_POWER_ENABLE);
    ud_run(&w, &b, w.now + 0.3);
}

/* The board's time base is the wire's: an i64 of microseconds from the host's clock, which has run a day by the time it matters, converted as
 * fw_app.c does ((double)tag_us * 1e-6). The spacings are the rounded ones, and the filter and rho use them. */
#define EPOCH_US 86400000000LL

static outcome run(const stream *st) {
    on();
    outcome o = {0, 0.0};
    double q = st->q0, v = 0.0, t_tag = 0.0;
    long long tag_us = EPOCH_US;
    double t_arr0 = w.now + 0.01;
    double prev_q = NAN, prev_v = NAN, prev_s = NAN, s_last = NAN;
    for (int k = 0; k < st->n; k++) {
        long long s_us = llround(st->s[k] * 1e6);
        double s = (double)s_us * 1e-6;
        if (k > 0) {
            double ph = fmod(t_tag, 0.04);
            double sign = (ph >= 0.01 && ph < 0.03) ? -1.0 : 1.0; /* zero-mean: the stream stays inside the envelope */
            double a = st->a_deg;
            if (st->cap && k > 1) {
                double rho = s / s_last, ac = st->a_deg * (1.0 + rho) / (2.0 * rho);
                if (ac < a) a = ac;
            }
            double acc = (a + st->ramp_deg) / DEG;
            v += sign * acc * s;
            q += v * s;
            tag_us += s_us;
            t_tag += s;
        }
        double sent = q + ((k & 1) ? -st->err : st->err);
        double qv[FW_N] = {0};
        qv[0] = sent;
        double now = t_arr0 + (double)(tag_us - EPOCH_US) * 1e-6 + 0.002; /* a frame 2 ms old on arrival, always */
        bool ok = fw_usb(&w.f, now, qv, (double)tag_us * 1e-6, true);
        if (!ok || w.f.state == FW_FAULT) {
            o.faulted = 1;
            break;
        }
        if (k > 0) {
            double vv = (sent - prev_q) / s;
            if (k > 1) {
                double r = fabs(vv - prev_v) / (0.5 * (s + prev_s)) * DEG;
                if (k > 2 && r > o.peak) o.peak = r;
            }
            prev_v = vv;
        }
        prev_q = sent;
        prev_s = s;
        s_last = s;
    }
    return o;
}

static void fill(stream *st, int n, double s) {
    for (int k = 0; k < n; k++) st->s[st->n++] = s;
}

static void ramp_up(stream *st, double from, double to, double rho) {
    for (double s = from; s < to; s *= rho) st->s[st->n++] = s;
}

static stream fresh(double a_deg, int cap) {
    stream st;
    memset(&st, 0, sizeof st);
    st.a_deg = a_deg;
    st.cap = cap;
    return st;
}

#define A_F 3600.0 /* the stepped stream's acceleration, deg/s^2: a steady spacing reads it, a rise of 2.5 reads over the guard */
#define T_NOM (1.0 / 800)

static void passes(const stream *st, double under) {
    outcome o = run(st);
    CHECK(!o.faulted);
    CHECK(o.peak < under);
}

static void faults(const stream *st) {
    outcome o = run(st);
    CHECK(o.faulted);
}

/* The joint budget at the least spacing FW_PLAY_DT: the filter's cap, the trim ramp (two ramps, switch and trim, RAMP_ACC = 1 rad/s^2 each) and
 * the host's f32 rounding of a crank at 2.37 rad (the envelope's largest: ulp 2^-22; the second difference of an alternating error of
 * +-ulp/2 is 2 ulp per s^2, the most round-to-nearest allows).
 *
 * Why the point is the least spacing and rho = 1, and why the ramp is not under the cap: at a ratio rho the board reads
 * A_G + 115 * 2 rho / (1 + rho) + 437 / rho. The ramp rides on top of the filter (it is not limited by rho); for rho >= 1 the sum is largest at
 * rho = 1 (4950) and falls to 4627 as rho grows; for rho < 1 the f32 term is bounded by s >= FW_PLAY_DT. The sums are same-sign, the largest
 * |sum|. This holds while the filter is the crank angles' last stage with the ramp after it (tag_grid.rs): a filter in pose space would add the
 * IK's curvature term (Jdot qdot) as a fourth. */
static double budget_a_g(void) {
    double ramp = 2.0 * (1.0 / PI * 180.0);
    double f32 = 2.0 * ldexp(1.0, -22) / (FW_PLAY_DT * FW_PLAY_DT) * DEG;
    return FW_ACCEL_LIM - ramp - f32 - 50.0;
}

static stream joint(double a_g) {
    stream st = fresh(a_g, 1);
    st.q0 = -2.37 + 0.05; /* the envelope's far end for leg 0 is -2.370 rad: the stream wanders +-0.05 rad about -2.32, every sent pose has the same ulp */
    st.ramp_deg = 2.0 * (1.0 / PI * 180.0);
    st.err = ldexp(1.0, -22) / 2.0;
    fill(&st, 200, FW_PLAY_DT);
    ramp_up(&st, FW_PLAY_DT, T_NOM, 1.25);
    fill(&st, 200, T_NOM);
    return st;
}

/* at rest, then one frame `gap` s later moving at `v_deg`: taken or faulted */
static bool after_a_gap(double gap, double v_deg) {
    on();
    double q[FW_N] = {0}, tag = 100.0;
    for (int k = 0; k < 4; k++, tag += 0.01) CHECK(fw_usb(&w.f, w.now + 0.01 * k, q, tag, true));
    q[0] = v_deg / DEG * gap;
    return fw_usb(&w.f, w.now + 0.03 + gap, q, tag - 0.01 + gap, true) && w.f.state == FW_ON;
}

void ut_accel_spacing(void) {
    stream st;
    double T = T_NOM;

    /* regular tags: the plan's own reading */
    st = fresh(A_F, 0);
    fill(&st, 600, T);
    passes(&st, 3700.0);
    /* a fall in spacing is cheap, however large: the board reads the filter's own A */
    st = fresh(A_F, 0);
    fill(&st, 200, 0.005);
    fill(&st, 600, 0.005 / 16);
    passes(&st, 3700.0);
    st = fresh(A_F, 0);
    fill(&st, 200, 0.005);
    fill(&st, 600, 0.005 / 4);
    passes(&st, 3700.0);
    /* a rise of 1.1, 1.25, 1.667 per tick from the least spacing to 5 ms reads 3771, 4000, 4500 */
    st = fresh(A_F, 0);
    fill(&st, 100, 0.005 / 16);
    ramp_up(&st, 0.005 / 16, 0.005, 1.1);
    fill(&st, 300, 0.005);
    passes(&st, 3800.0);
    st = fresh(A_F, 0);
    fill(&st, 100, 0.005 / 16);
    ramp_up(&st, 0.005 / 16, 0.005, 1.25);
    fill(&st, 300, 0.005);
    passes(&st, 4050.0);
    st = fresh(A_F, 0);
    fill(&st, 100, 0.005 / 16);
    ramp_up(&st, 0.005 / 16, 0.005, 1.6667);
    fill(&st, 300, 0.005);
    passes(&st, 4550.0);
    /* a dip to a quarter for one tick, then back up by 1.1 per tick */
    st = fresh(A_F, 0);
    fill(&st, 100, T);
    fill(&st, 1, T / 4);
    ramp_up(&st, T / 4, T, 1.1);
    fill(&st, 300, T);
    passes(&st, 3800.0);

    /* controls: one step up the cap would have refused is a board fault, 2.5 reads 5143 and 16 reads 6776 */
    st = fresh(A_F, 0);
    fill(&st, 100, 0.0003125);
    fill(&st, 400, 0.0003125 * 2.5);
    faults(&st);
    st = fresh(A_F, 0);
    fill(&st, 100, 0.0003125);
    fill(&st, 400, 0.005);
    faults(&st);
    st = fresh(A_F, 0);
    fill(&st, 100, T);
    fill(&st, 1, T / 4);
    fill(&st, 300, T);
    faults(&st);

    /* with the filter's cap a <= A_G (1 + rho) / (2 rho) every ratio reads at most A_G = 4500 here, a rise of 16, of 2.5, a dip and back at
     * once, a wait of three nominal spacings, and 5 ms -> 0.3125 ms -> 5 ms */
    st = fresh(A_F, 0);
    st.a_deg = 4500.0;
    st.cap = 1;
    fill(&st, 100, 0.005 / 16);
    fill(&st, 300, 0.005);
    passes(&st, 4550.0);
    st = fresh(4500.0, 1);
    fill(&st, 100, 0.0003125);
    fill(&st, 300, 0.0003125 * 2.5);
    passes(&st, 4550.0);
    st = fresh(4500.0, 1);
    fill(&st, 100, T);
    fill(&st, 1, T / 4);
    fill(&st, 300, T);
    passes(&st, 4550.0);
    st = fresh(4500.0, 1);
    fill(&st, 100, T);
    fill(&st, 1, 3 * T);
    fill(&st, 300, T);
    passes(&st, 4550.0);
    st = fresh(4500.0, 1);
    fill(&st, 100, 0.005);
    fill(&st, 1, 0.0003125);
    fill(&st, 300, 0.005);
    passes(&st, 4550.0);

    /* the joint budget: A_G derived from the ramp and the f32 rounding passes under FW_ACCEL_LIM and reads close to it (the cell is not
     * vacuous); the 4500 of the filter's budget alone does not fit (4500 + 115 + 437 = 5052) */
    double a_g = budget_a_g();
    CHECK(a_g > 4390.0 && a_g < 4400.0);
    st = joint(a_g);
    {
        outcome o = run(&st);
        CHECK(!o.faulted);
        CHECK(o.peak < FW_ACCEL_LIM);
        CHECK(o.peak > a_g + 400.0);
    }
    st = joint(4500.0);
    faults(&st);

    /* a gap earns no more than FW_ACCEL_DT_MAX: 100 deg/s of change at 5000 deg/s^2, not the 275 of a 100 ms gap; one lost frame at
     * 100 Hz (20 ms) still fits */
    CHECK(after_a_gap(0.02, 70.0));
    CHECK(after_a_gap(0.1, 90.0));
    CHECK(!after_a_gap(0.1, 150.0));
}
#else
UT_NOT_RUN(ut_accel_spacing, "six legs (the Stewart's numbers)")
#endif
