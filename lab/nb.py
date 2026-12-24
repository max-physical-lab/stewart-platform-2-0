"""lab/fast.py's run with the filter (roll.py) and the law compiled too: the same draws, player, judge. Laws: options of RollSpec, LawSpec and plan, plan_jerk.
lab/nb.py LAWS TESTS SEEDS TRUTHS [-j N] [-o OUT]"""
import argparse, json, math, sys
from dataclasses import astuple, dataclass, fields, replace
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent)); sys.path.insert(0, str(Path(__file__).resolve().parent))
import numba
import numpy as np
import fast, pf, roll
from ballsim import G as GRAV, params, relief, start, step
from control import balltests
from control.balancer import Balancer, ControlSpec
from control.reference import Path as RefPath
from host.base.balljudge import judge
from host.session.ballplay import check
HZ, SUB, B, M = 800.0, 3, fast.B, fast.M
RING = 256
FINE = 2  # way samples a tick


@dataclass(frozen=True)
class LawSpec:
    kd: float = 1.0  # share of the drag leant against
    vd: float = 10.0  # mm/s: from this speed on all of it
    near: float = 9.5  # mm: a ball that lies this near its target is left there, the plate where nothing pulls it
    ramp: float = 1000.0  # mm/s³: farther off the push on it grows like this
    p0: float = 1.0  # from this share of the feedback's own
    e0: float = 15.0  # mm: this far behind, the way stands (0: it never waits)
    e1: float = 5.0
    oracle: float = 0.0  # 1: the law is told the true pull; 2: p and v too
    hop: float = 0.0
    vc: float = 50.0  # mm/s: a ball slower than this that its drag will stop within `nc` of its target is left to it (0: no)
    nc: float = 5.0  # mm
    tc: float = 0.05  # s: and goes on so long before
    ah: float = 0.0  # s: leans against the pull of where the ball will be this long from now
    rampw: float = 4000.0  # mm/s³: a ball held on its way is pushed harder by this
    one: float = 0.0  # mm/s³: the same for one held off its target (0: ramp and p0)
    fmin: float = 40.0  # mm/s²: the least drag a ball is trusted to stop by
    fs: float = 0.0  # a ball is left to its drag only when it is this share of what is not known of the pull
    wait: float = 1.0  # 0: the way's clock never waits
    cdiv: float = 0.0  # 1: the tilt that holds a pull is less by the gain found


@numba.njit(cache=True)
def interp(x, xs, ys):
    if x <= xs[0]:
        return ys[0]
    for i in range(1, len(xs)):
        if x <= xs[i]:
            return ys[i - 1] + (ys[i] - ys[i - 1]) * (x - xs[i - 1]) / (xs[i] - xs[i - 1])
    return ys[-1]


@numba.njit(cache=True)
def clip(x, y, cap):
    n = math.hypot(x, y)
    return (x, y) if n <= cap else (x * cap / n, y * cap / n)


@numba.njit(cache=True)
def way_at(W, tau, res):
    """r ṙ r̈ at tau: W rows each 1/(HZ·FINE) s."""
    q = min(max(tau, 0.0) * HZ * FINE, len(W) - 1.0)
    i = min(int(q), len(W) - 2)
    w = q - i
    for k in range(6):
        res[k] = W[i, k] * (1 - w) + W[i + 1, k] * w


@numba.njit(cache=True)
def run(i, i_end, cond, cx, cy, rm, rs, rv, s, PB, waves, plate, cr, aexp, L, x, X, PP, H, BF, AH, F, FT, FZ, noise, S, G, K, C, lims, rates, tgt, W, wayon, ispath, dur, rows, began, gap, XA, XN, XY):
    """Ticks i… until i_end, or cond (1: estimated within rm of (cx, cy) for rs s; 2: and slower than rv, at once). -> (i, met, over)"""
    dt = 1.0 / HZ
    lag, omega, a_cap, w_level, to_n, n0, n1, dr, lat, stamp, way_len = C[0], C[1], C[2], C[3], C[4], C[5], C[6], C[7], C[8], C[9], C[10]
    decay = 1 - math.exp(-dt / lag)
    nd = len(cr)
    r0 = np.empty(6); r1 = np.empty(6); r2 = np.empty(6); r3 = np.empty(6)
    since = -1.0
    part = S[26] > 0
    bb = np.zeros(2)
    # F: [frames exposed, frames read, have, ta (the state's instant), seen, tau]
    while i < i_end:
        # the plate and the ball over the last tick
        k = i % nd
        ux, uy = cr[k, 0], cr[k, 1]
        cr[k, 0], cr[k, 1] = L[2], L[3]
        ax0, ay0, wx0, wy0 = plate[0], plate[1], plate[2], plate[3]
        ax, ay = ax0 + (ux - ax0) * decay, ay0 + (uy - ay0) * decay
        wx, wy = (ax - ax0) / dt, (ay - ay0) / dt
        nn0, nn1 = -dr * (wx - wx0) / dt * to_n, -dr * (wy - wy0) / dt * to_n
        plate[0], plate[1], plate[2], plate[3] = ax, ay, wx, wy
        step(s, PB, waves, (ax + ax0) / 2 * to_n + n0, (ay + ay0) / 2 * to_n + n1, nn0, nn1, dt / SUB, SUB)
        t = (i + 1) * dt
        i += 1
        nf = int(F[0])
        while nf < len(FT) and t >= FT[nf]:
            if gap > 0 and began >= 0 and (t - began - 1.1) % 5.0 < 0.2:
                FZ[nf, 0] = np.nan
            else:
                FZ[nf, 0], FZ[nf, 1] = s[0] + noise[nf, 0], s[1] + noise[nf, 1]
            nf += 1
        F[0] = nf
        # the filter
        AH[i % RING, 0], AH[i % RING, 1] = aexp[0], aexp[1]
        have = F[2] > 0
        if have and part:
            pf.prop(XN, aexp[0], aexp[1], dt, S)
        elif have:
            if H[0] > 0:
                roll.lying(x, aexp[0], aexp[1], S)
            else:
                roll.prop(x, PP, aexp[0], aexp[1], dt, S, False)
        aexp[0] += (L[2] - aexp[0]) * decay
        aexp[1] += (L[3] - aexp[1]) * decay
        new = False
        jr = int(F[1])
        while jr < nf and FT[jr] + 1e-9 + lat <= t:
            z0, z1 = FZ[jr, 0], FZ[jr, 1]
            tz = min(FT[jr] + dt * 0.5 + stamp, t)
            jr += 1
            if not math.isfinite(z0):
                continue
            if not have:
                roll.begin(X, PP, H, z0, z1, S)
                if part:
                    pf.begin(XA, z0, z1, S)
                BF[0, 0], BF[0, 1], BF[0, 2] = tz, z0, z1
                H[4] = 1
                have = True
                F[2], F[3], F[4] = 1, tz, tz
                new = True
            elif tz > F[3]:
                ta = F[3]
                j = int(math.floor(ta * HZ + 1e-6)) + 1  # the step under way ends at tick j
                a0 = a1 = 0.0
                while ta < tz - 1e-12:
                    e = min(j * dt, tz)
                    a0, a1 = AH[j % RING, 0], AH[j % RING, 1]
                    if e > ta:
                        if part:
                            pf.prop(XA, a0, a1, e - ta, S)
                        elif H[0] > 0:
                            roll.lying(X, a0, a1, S)
                        else:
                            roll.prop(X, PP, a0, a1, e - ta, S, True)
                        ta = e
                    j += 1
                if part:
                    pf.noise(XA, tz - F[3], S)
                    X[0], X[1] = z0, z1
                    pf.weigh(XA, XY, z0, z1, max(S[27] ** 2, S[19] ** 2 * H[3]))
                    roll.scatter(H, BF, tz, z0, z1, S)
                else:
                    roll.frame(X, PP, H, BF, tz, z0, z1, a0, a1, S)
                F[3], F[4] = tz, tz
                new = True
        F[1] = jr
        if new:
            if part:
                XN[:] = XA
            else:
                x[:] = X
            tt = F[3]
            for j in range(int(math.floor(tt * HZ + 1e-6)) + 1, i + 1):
                if part:
                    pf.prop(XN, AH[j % RING, 0], AH[j % RING, 1], j * dt - tt, S)
                elif H[0] > 0:
                    roll.lying(x, AH[j % RING, 0], AH[j % RING, 1], S)
                else:
                    roll.prop(x, PP, AH[j % RING, 0], AH[j % RING, 1], j * dt - tt, S, False)
                tt = j * dt
        if have and t - F[4] > 0.5:
            have = False
            F[2] = 0
        if have and part:
            H[0] = 1.0 if pf.mean(XN, x, bb) > (0.3 if H[0] > 0 else 0.7) else 0.0
        # the law
        h = min(dt, 1 / omega)
        an = math.hypot(L[2], L[3])
        r = interp(an + rates[0] * h, lims[:-1], rates[1:])
        rate = r
        if have:
            px, py, vx, vy, gx, gy, f = x[0], x[1], x[2], x[3], x[4], x[5], x[8]
            lies = H[0] > 0
            if G[7] > 0:
                q0, q1 = relief(s, PB, waves, s[2] * G[12], s[3] * G[12])
                gx, gy = q0 + n0 / to_n, q1 + n1 / to_n
                if G[7] > 1:
                    px, py, vx, vy = s[0], s[1], s[2], s[3]
            elif G[12] > 0 and not lies:
                q0, q1 = vx * G[12], vy * G[12]
                gx, gy = gx + x[10] * q0 + x[11] * q1, gy + x[11] * q0 + x[12] * q1
            rx, ry, rdx, rdy, f0x, f0y, f1x, f1y, f2x, f2y = tgt[0], tgt[1], 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0
            share = 1.0
            if wayon[0] > 0:
                if F[5] > dur:
                    wayon[0] = 0
                else:
                    way_at(W, F[5], r0)
                    if not ispath and G[17] > 0:
                        sp = math.hypot(r0[2], r0[3])
                        behind = ((r0[0] - px) * r0[2] + (r0[1] - py) * r0[3]) / sp if sp > 1.0 else 0.0
                        share = min(max((G[5] - behind) / (G[5] - G[6]), 0.0), 1.0)
                    F[5] -= dt * (1 - share)
                    way_at(W, F[5], r0); way_at(W, F[5] + lag, r1); way_at(W, F[5] + lag + 1 / omega, r2); way_at(W, F[5] + lag + 2 / omega, r3)
                    q = share * share
                    rx, ry, rdx, rdy, f0x, f0y, f1x, f1y, f2x, f2y = r0[0], r0[1], r0[2] * share, r0[3] * share, r1[4] * q, r1[5] * q, r2[4] * q, r2[5] * q, r3[4] * q, r3[5] * q
                    F[5] += dt
            elif F[5] >= 0:
                F[5] += dt
            ex, ey = px - rx, py - ry
            if G[18] > 0:
                gx, gy, f = gx / (1 + x[9]), gy / (1 + x[9]), f / (1 + x[9])
            sp = math.hypot(vx, vy)
            reach = G[11] + sp / (2 * max(f, G[15]))
            if wayon[0] == 0 and not lies and sp < G[9] and f >= G[16] * math.sqrt((PP[4, 4] + PP[5, 5]) / 2) and math.hypot(ex + vx * reach, ey + vy * reach) <= G[10]:
                L[5] = -1.0
                u0, u1 = -gx, -gy
            elif lies and wayon[0] == 0:
                d = math.hypot(ex, ey)
                if d <= G[2]:
                    L[5] = -1.0
                    u0, u1 = -gx, -gy
                elif G[14] > 0:  # the law's own, and a push that grows
                    L[5] = 0.0 if L[5] < 0 else L[5] + G[14] * min(1.0, (d - G[6]) / (G[5] - G[6])) * dt
                    u0 = -gx - (K[0] * ex + K[2] * (L[0] + gx) + K[3] * (L[2] + gx)) - L[5] * ex / d
                    u1 = -gy - (K[0] * ey + K[2] * (L[1] + gy) + K[3] * (L[3] + gy)) - L[5] * ey / d
                else:
                    L[5] = G[4] * K[0] * d if L[5] < 0 else L[5] + G[3] * dt
                    u0, u1 = -gx - L[5] * ex / d, -gy - L[5] * ey / d
            else:
                L[5] = -1.0
                share = share if wayon[0] > 0 else 1.0
                q = G[0] * f / (max(math.hypot(vx, vy), G[1]) if G[1] > 0 else math.sqrt(vx * vx + vy * vy + S[9] * S[9]))
                b0, b1 = gx - q * vx, gy - q * vy
                if part and G[7] == 0:
                    b0, b1 = gx - G[0] * (gx - bb[0]), gy - G[0] * (gy - bb[1])
                u0 = f2x - b0 - (K[0] * ex + K[1] * (vx - rdx) + K[2] * (L[0] + b0 - f1x) + K[3] * (L[2] + b0 - f0x))
                u1 = f2y - b1 - (K[0] * ey + K[1] * (vy - rdy) + K[2] * (L[1] + b1 - f1y) + K[3] * (L[3] + b1 - f0y))
                if lies:  # held on its way: a push that grows
                    d = max(math.hypot(ex, ey), 1e-9)
                    L[6] += G[13] * (min(1.0, max(0.0, d - G[6]) / (G[5] - G[6])) if G[14] > 0 else (1 - share) if not ispath else min(1.0, d / 5)) * dt
                    u0, u1 = u0 - L[6] * ex / d, u1 - L[6] * ey / d
                else:
                    L[6] = 0.0
            u0, u1 = clip(u0, u1, a_cap)
        else:
            u0 = u1 = 0.0
            rate = min(w_level, r)
        q0, q1 = clip(omega * h * (u0 - L[0]), omega * h * (u1 - L[1]), rate * min(h, L[4]))
        L[0] += q0; L[1] += q1
        q0, q1 = clip(L[0] - L[2], L[1] - L[3], r / omega)
        L[0], L[1] = L[2] + q0, L[3] + q1
        L[2] += omega * h * q0
        L[3] += omega * h * q1
        L[4] = h
        if i % 4 == 0:
            o = rows[i // 4]
            o[0], o[1], o[2], o[3], o[4], o[5], o[6] = t, s[0], s[1], s[2], s[3], L[2], L[3]
            for k in range(7):
                o[7 + k] = x[k] if k < 6 else x[8]
            o[14] = H[0]
            q0, q1 = relief(s, PB, waves, 0.0, 0.0)
            o[15], o[16] = q0 + n0 / to_n, q1 + n1 / to_n
            o[17], o[18] = x[6], x[7]
        if s[0] * s[0] + s[1] * s[1] > 125.0**2:
            return i, False, True
        if cond > 0:
            ok = have and math.hypot(x[0] - cx, x[1] - cy) <= rm
            if cond == 1:
                if not ok:
                    since = -1.0
                elif since < 0:
                    since = t
                if ok and t - since >= rs:
                    return i, True, False
            elif ok and math.hypot(x[2], x[3]) <= rv:
                return i, True, False
    return i, False, False


def options(name):
    o = {q.split("=")[0]: float(q.split("=")[1]) for q in name.split(",") if q}
    pick = lambda c: {n: o.pop(n) for n in [f.name for f in fields(c)] if n in o}
    law, ctl = LawSpec(**pick(LawSpec)), replace(ControlSpec(rest=0.0), **pick(ControlSpec))
    S = roll.spec(**pick(roll.RollSpec))
    assert not o, o
    return law, ctl, S


def fly(name, test, seed, truth, delay=0.0066, keep=False):
    ball, wayl = fast.truth_of(truth, seed)
    lev, latency, noise_px, stamp = fast.draw(seed)
    PB, waves = params(ball, wayl)
    g, ctl, S = options(name)
    law = Balancer(B.k, M["c"], M["cone"], ctl, lag=M["lag"])
    law.shape(M["limits"].omega, M["limits"].w_cap)
    law.limits = M["limits"]
    test, gap = test.removesuffix("gap"), test.endswith("gap")
    prog = balltests.program(test, seed)
    check(prog, law)
    rng = np.random.default_rng([seed, 5])
    s = start(0.0, 0.0, seed)
    n_lev = np.array([math.sin(math.radians(lev[1])), -math.sin(math.radians(lev[0]))])
    dr = ((1 + ball.k) * ball.radius - (1 + B.k) * B.radius) * 1e3 / (1 + ball.k)
    nd = max(1, round(delay * HZ))
    total = balltests.START_S + prog.secs + 1
    nf = int(total * 120)
    FT = float(rng.uniform(0, 1 / 120)) + np.arange(nf) / 120
    noise = rng.normal(0, noise_px / M["px_mm"], (nf, 2))
    FZ = np.full((nf, 2), np.nan)
    lim = M["limits"]
    C = np.array([M["lag"], law.omega, law.a_cap, law.w_level, (1 + B.k) / GRAV, *n_lev, dr, latency, stamp, 0.0])
    plate, cr, aexp, L = np.zeros(4), np.zeros((nd, 2)), np.zeros(2), np.array([0.0, 0, 0, 0, 0, -1.0, 0])
    x, X, PP, H, BF, AH, F = np.zeros(roll.N), np.zeros(roll.N), np.zeros((roll.N, roll.N)), np.zeros(6), np.zeros((roll.M, 3)), np.zeros((RING, 2)), np.zeros(6)
    npart = int(S[26])
    XA, XN, XY = (np.zeros((npart, pf.NP)) for _ in range(3))
    pf.seed(seed)
    H[3] = 0.04
    F[5] = -1.0
    rows = np.zeros((int(total * HZ / 4) + 2, 19))
    W, wayon, ispath, dur = np.zeros((2, 6)), np.zeros(1), False, 0.0
    tgt = np.zeros(2)
    Ga = np.array(astuple(g), float)
    began = -1.0

    def go(i, until, cond=0, c=(0, 0, 0, 0, 0)):
        return run(i, int(round(until * HZ)), cond, *map(float, c), s, PB, waves, plate, cr, aexp, L, x, X, PP, H, BF, AH, F, FT, FZ, noise, S, Ga, law.K, C, lim.rho, lim.rate, tgt, W, wayon, ispath, dur, rows, began, float(gap), XA, XN, XY)

    def newway(t):
        """The law's way as it is now, sampled."""
        nonlocal W, ispath, dur
        w = law.way
        if w is None:
            wayon[0] = 0
            return
        ispath, dur = isinstance(w, RefPath), float(w.duration)
        q = np.arange(int(dur * HZ * FINE) + 2) / (HZ * FINE)
        W = np.column_stack(w.at(q)) if ispath else np.array([np.concatenate(w.at(z)) for z in q])
        if ispath or not w.thrown:
            W[-1, 2:] = 0
        wayon[0], F[5] = 1, 0.0

    def order(t, xy, throw=None):
        if law.way is not None or law.walked is not None:  # as far as it was walked
            law.way_t0 = t - F[5]
            if wayon[0] == 0 and law.way is not None:
                law.way, law.walked = None, None if law.way.thrown else law.way
        law.set_target(xy) if throw is None else law.throw(xy, throw)
        tgt[:] = xy
        law._way(t, {"pos": x[:2].copy(), "vel": x[2:4].copy()})
        newway(t)

    i, met, over = go(0, balltests.START_S, 1, (0, 0, balltests.REST_MM, balltests.REST_S, 0))
    pushed = []
    if met:
        began = i / HZ
        if prog.path is not None:
            law.set_path(prog.path, began)
            tgt[:] = law.r
            newway(began)
        ev = sorted([(a, 0, xy) for a, *xy in prog.targets] + [(a, 1, v) for a, *v in prog.pushes])
        at = (0.0, 0.0)
        for a, kind, z in ev:
            i, _, over = go(i, began + a) if i < round((began + a) * HZ) else (i, False, over)
            if over:
                break
            if kind == 0:
                at = tuple(z)
                order(i / HZ, z)
            else:
                i, met2, over = go(i, i / HZ + balltests.PUSH_WAIT_S if False else began + a + 0.6, 2, (*at, balltests.REST_MM, 0, balltests.REST_V))
                if over:
                    break
                if met2:
                    order(i / HZ, (0.0, 0.0), tuple(z))
                    at = (0.0, 0.0)
                    pushed.append((i / HZ, *z))
        if not over:
            i, _, over = go(i, began + prog.secs)
    rows = rows[1 : i // 4]
    base = max(began, 0.0)
    ok = np.isfinite(FZ[: int(F[1]), 0])
    sn = [(a - base, *z) for a, z in zip(FT[: int(F[1])][ok], FZ[: int(F[1])][ok])]
    t = i / HZ
    if over:
        sn += [(t - base + 0.01 * j, s[0], s[1]) for j in range(1, 6)]
    secs = prog.secs if began >= 0 else balltests.START_S
    tilt = np.degrees(np.arcsin(np.clip(np.hypot(rows[:, 5], rows[:, 6]) * C[4], 0, 1)))
    w = rows[:, 0] >= base
    pl = np.column_stack([rows[w, 0] - base, tilt[w], 0 * tilt[w]])
    v = judge(prog, sn, secs, started=began >= 0, pushed=[(a - base, *z) for a, *z in pushed], plate=pl, cap_deg=M["cone"])
    v["truth"], v["law"], v["test"] = truth, name, test + ("gap" if gap else "")
    v["points"] = fast.points(prog, rows, base) if began >= 0 and test in ("G1", "G2") else []
    v["rest"] = fast.rests(prog, rows, base) if began >= 0 else []
    return (v, rows, base) if keep else v


def job(a):
    return fly(*a)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("laws"); ap.add_argument("tests"); ap.add_argument("seeds"); ap.add_argument("truths")
    ap.add_argument("-j", type=int, default=1); ap.add_argument("-o"); ap.add_argument("--full", action="store_true")
    a = ap.parse_args(argv)
    lo, _, hi = a.seeds.partition("-")
    tests = [t for x in a.tests.split(",") for t in ([f"{x}{i}" for i in range(1, 7)] if len(x) == 1 else [x])]
    jobs = [("" if l == "-" else l, t, s, tr) for l in a.laws.split(";") for tr in a.truths.split(",") for t in tests for s in range(int(lo), int(hi or lo) + 1)]
    if a.j > 1:
        from multiprocessing import get_context
        with get_context("spawn").Pool(a.j) as ex:
            res = list(ex.imap(job, jobs, chunksize=8))
    else:
        res = [fly(*q) for q in jobs]
    for v in res:
        v["settle"] = [e.get("settle_s") for e in v.get("steps", {}).get("each", [])] if v["test"] in ("G1", "G2") else None
        v.pop("checks", None)
    if a.o:
        with open(a.o, "w") as f:
            f.writelines(json.dumps(v, default=float) + "\n" for v in res)
    print(fast.table(res) if a.full else fast.short(res), flush=True)
    return res


if __name__ == "__main__":
    main()
