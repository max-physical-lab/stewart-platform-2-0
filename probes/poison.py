"""PROBE (review of law-held-b). What a rail, a hand, a swap, a gap and a leaning base teach the ball's filter, and what the plate then does with it.
The real Balance mode (host/session/modes.py), gate, filter and law on the quick ball (lab/ballsim.py) with a rail at 122 mm.
python probes/poison.py CASES TRUTHS LEANS SEEDS [-j N] -o FILE"""
import argparse, json, math, sys
from collections import deque
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lab"))
import numpy as np
from ballsim import G, params, start, step
from fast import B, HZ, M, SUB, draw, truth_of
from control.balancer import Balancer, ControlSpec
from control.estimator import KFSpec
from host.session.modes import Balance
from hw.camera import Frame

RAIL = 122.0
DEG = 180 / math.pi
NEW = not hasattr(Balance, "_learn")
SWAP = {"tennis": "golf", "golf": "tennis"}


class Cam:
    def backproject(self, px, R, x, radius): return np.array([px[0], px[1], 0.0])
    def resting_radius(self, *a): return None


class Host:
    ticks, rate, unposed, unposed_s = (), HZ, 0, None
    setpoint = np.zeros(6)
    def belief(self, t): return np.eye(3), np.zeros(3), 0.0


def ease(u): return u * u * (3 - 2 * u)


def fly(case, truth, lean, seed, keep=False):
    """`case`: its name, and after @ what is wrong with what the host reads: shift (mm a reading is off a degree of tilt), late (ms more until the plate follows),
    fuzz (px of noise more at 600 mm/s), odd (share of frames that are 4 to 25 mm off); dwell: s the hand holds the ball at its place (3). more: s it is watched beyond 7. brought: the ball comes onto the plate in the hand, which trembles;
    again: the hand takes it off three times, 0.5 s to carry, 0.4 s held, 1.1 s let go."""
    named, (case, _, wrong) = case, case.partition("@")
    wrong = {k: float(v) for k, _, v in (q.partition("=") for q in wrong.split("+") if q)}
    dwell = wrong.get("dwell", 3.0) + 0.5
    ball, way = truth_of(truth.replace(";", ","), seed)
    P, waves = params(ball, way)
    rng = np.random.default_rng([seed, 77])
    _, latency, noise_px, stamp = draw(seed)
    th = rng.uniform(0, 2 * math.pi)
    n_lev = math.sin(math.radians(lean)) * np.array([math.cos(th), math.sin(th)])
    a_lev = G / (1 + B.k) * n_lev
    phi = rng.uniform(0, 2 * math.pi)
    u = np.array([math.cos(phi), math.sin(phi)])
    law = Balancer(B.k, M["c"], M["cone"], ControlSpec(), lag=M["lag"])
    law.shape(M["limits"].omega, M["limits"].w_cap)
    law.limits = M["limits"]
    mode, host = Balance(law, B.k, B.radius_mm, Cam(), KFSpec(), M["lag"], log=False), Host()
    s = start(*(RAIL * u if case == "railrest" else 100 * u if case == "brought" else (0.0, 0.0)), seed)
    T0 = 0.0 if case in ("railrest", "brought") else 5.0
    t1 = {"railrest": 0.0, "calm": T0, "outward": T0 + dwell, "rail": T0 + 0.05, "hold": T0 + dwell, "wiggle": T0 + 5.0, "taken": T0 + 7.0, "swap": T0 + 0.4, "swap1": T0 + 1.0, "gap": T0 + 0.05, "gapm": T0,
          "endheld": T0 + 99, "handend": T0 + dwell, "brought": 0.3 + dwell, "again": T0 + 4.9, "step": T0, "kick": T0}[case]
    end = t1 + 7.0 + wrong.get("more", 0.0)
    to_n = (1 + B.k) / G
    dr = ((1 + ball.k) * ball.radius - (1 + B.k) * B.radius) * 1e3 / (1 + ball.k)
    dt, lag = 1 / HZ, M["lag"]
    a_plate, w_plate = np.zeros(2), np.zeros(2)
    cmds = deque([np.zeros(2)] * max(1, round((0.0066 + wrong.get("late", 0.0) / 1000) * HZ)))
    frames = deque()
    next_f, t, i = float(rng.uniform(0, 1 / 120)), 0.0, 0
    rows, seen_out, note = [], True, {}
    todo = [(1.0, lambda: law.set_target(45 * u)), (2.8, lambda: law.set_target((0.0, 0.0)))] if case not in ("railrest", "brought") else []
    if case == "outward":  # (the target 85 mm out, the hand holds the ball 60 mm nearer to the middle: let go, it goes toward the rail)
        far, near = wrong.get("to", 85.0) * u, wrong.get("at", 25.0) * u  # (`laid`: let go at rest on its target, and that s later told of the farther one)
        todo = [(1.0, lambda: law.set_target(near)), (T0 + dwell + wrong["laid"], lambda: law.set_target(far))] if "laid" in wrong else [(1.0, lambda: law.set_target(far))]
        t1 += wrong.get("laid", 0.0)
        end = t1 + 7.0
    grabbed, freed, h0, turn = False, False, None, -1
    while t < end:
        cmds.append(law.a.copy())
        c = cmds.popleft()
        a_new = a_plate + (c - a_plate) * (1 - math.exp(-dt / lag))
        w_new = (a_new - a_plate) / dt
        nn = -dr * (w_new - w_plate) / dt * to_n
        n = (a_new + a_plate) / 2 * to_n + n_lev
        a_plate, w_plate = a_new, w_new
        step(s, P, waves, n[0], n[1], nn[0], nn[1], dt / SUB, SUB)
        t = (i + 1) * dt
        i += 1
        while todo and t >= todo[0][0]:
            todo.pop(0)[1]()
        # the hand
        hand = None
        if case in ("hold", "taken", "handend") and T0 <= t < T0 + dwell:
            hand = lambda h, q: h + (60 * u - h) * ease(min((q - T0) / 0.5, 1.0))
        elif case == "outward" and T0 <= t < T0 + dwell:
            hand = lambda h, q: h + (near - h) * ease(min((q - T0) / 0.5, 1.0))
        elif case == "wiggle" and T0 <= t < T0 + 5.0:
            hand = lambda h, q: h * (1 - ease(min((q - T0) / 0.3, 1.0))) + 40 * u * math.sin(2 * math.pi * 0.65 * (q - T0))
        elif case == "brought" and t < t1:
            hand = lambda h, q: h + (np.array([25 * u[0] - 15 * u[1], 25 * u[1] + 15 * u[0]]) - h) * ease(min(max(q, 0.0) / 0.8, 1.0)) + 0.7 * math.sin(2 * math.pi * 4 * max(q, 0.0)) * np.array([-u[1], u[0]])
        elif case == "again" and T0 <= t < t1 and (t - T0) % 2.0 < 0.9:
            if int((t - T0) // 2) != turn:
                turn, h0, freed = int((t - T0) // 2), None, False
            g0, gu = T0 + 2 * turn, np.array([math.cos(phi + 2.1 * turn), math.sin(phi + 2.1 * turn)])
            hand = lambda h, q: h + (50 * gu - h) * ease(min((q - g0) / 0.5, 1.0))
        elif case == "endheld" and t >= T0 and not freed:
            hand = lambda h, q: h + (15 * u - h) * ease(min((q - T0) / 0.3, 1.0))
        if hand is not None:
            if h0 is None:
                h0 = s[:2].copy()
            p, q = hand(h0, t), hand(h0, t - dt)
            s[:2], s[2:4] = p, (p - q) / dt
        elif h0 is not None and not freed:
            freed = True
            s[2:4] = 0.0
        if case == "endheld":
            if t >= T0 + 2.0 and not mode.ending:
                mode.end()
            if mode.levelled and "level_t" not in note:
                note["level_t"] = t
                note["let_go_tilt"] = float(np.hypot(*(law.a + a_lev)) * to_n * DEG)
            if not freed and (t > T0 + 12 or ("level_t" in note and t >= note["level_t"] + 1.0)):
                freed, t1, end = True, t, t + 7.0
                s[2:4] = 0.0
        if case == "handend" and t >= t1 and not mode.ending:
            mode.end()
        # events
        blind = False
        if case == "taken":
            blind = T0 + 3.5 <= t < T0 + 7.0
            if t >= T0 + 7.0 and "placed" not in note:
                note["placed"] = 1
                note["plate_off"] = float(np.hypot(*(law.a + a_lev)) * to_n * DEG)
                s = start(0.0, 0.0, seed + 1)
        if case in ("swap", "swap1"):
            blind = T0 <= t < t1
            if t >= t1 and "placed" not in note:
                note["placed"] = 1
                ball, way = truth_of(SWAP.get(truth, "tennis"), seed + 1)  # (golf rolls all but freely)
                P, waves = params(ball, way)
                dr = ((1 + ball.k) * ball.radius - (1 + B.k) * B.radius) * 1e3 / (1 + ball.k)
                s = start(30 * u[0], 30 * u[1], seed + 1)
        if case in ("rail", "gap", "kick") and t >= T0 and "kick" not in note:
            note["kick"] = 1
            s[2:4] += (800 if case == "rail" else 300) * u
        if case == "gap":
            blind = T0 + 0.05 <= t < T0 + 0.35
        if case in ("gapm", "step"):
            blind = case == "gapm" and T0 + 0.1 <= t < T0 + 0.5
            if t >= T0 and "kick" not in note:
                note["kick"] = 1
                law.set_target(70 * u)
        # the rail
        r = math.hypot(s[0], s[1])
        if r > RAIL:
            e = s[:2] / r
            s[:2] = e * RAIL
            vn = float(s[2:4] @ e)
            if vn > 0:
                s[2:4] -= e * vn * (1.4 if vn > 30 else 1.0)
        while t >= next_f:
            if not blind:
                z = s[:2] + rng.normal(0, (noise_px + wrong.get("fuzz", 0.0) * min(math.hypot(s[2], s[3]) / 600, 1.0)) / M["px_mm"], 2)
                z = z + wrong.get("shift", 0.0) * a_plate * to_n * DEG
                if "odd" in wrong and rng.random() < wrong["odd"]:
                    b = rng.uniform(0, 2 * math.pi)
                    z = z + rng.uniform(4, 25) * np.array([math.cos(b), math.sin(b)])
                frames.append((t, t + latency, z))
            next_f += 1 / 120
        while frames and frames[0][1] <= t:
            f = frames.popleft()
            mode.frame(Frame(min(f[0] + stamp, t), t, f[2], None, d_px=None), host)
        host.setpoint = np.asarray(mode.pose(t, host), float)
        if i % 8 == 0:
            st = mode.est.state()
            lv = st["level"] if NEW else mode.lean
            nan = (np.nan, np.nan)
            goal = law.goal(t)
            rows.append((t, s[0], s[1], s[2], s[3], *law.a, *lv, *(st["pull"] if NEW and st["ok"] else nan), *(st["bias"] if st["ok"] else nan), st.get("drag", np.nan) if NEW else np.nan,
                         float(st["lies"]) if NEW and st["ok"] else np.nan, mode.est.x[9] if NEW and mode.est.x is not None else np.nan, goal[0], goal[1]))
    z = np.array(rows)
    tt = z[:, 0]
    after = tt >= t1
    r = np.hypot(z[:, 1], z[:, 2])
    off = np.hypot(z[:, 1] - z[:, -2], z[:, 2] - z[:, -1])
    k = int(np.searchsorted(tt, t1))
    k = min(k, len(tt) - 1)
    if case in ("railrest", "rail"):  # (from the rail: contacts after it first left it)
        w = np.flatnonzero(after & (r < 110)) if case == "railrest" else np.flatnonzero(after & (r > 119))
        k0 = w[0] if len(w) else len(r) - 1
        if case == "rail":
            w = np.flatnonzero((np.arange(len(r)) > k0) & (r < 110))
            k0 = w[0] if len(w) else len(r) - 1
    else:
        k0 = k
    hits, at = 0, r[k0] >= 120
    for q in r[k0:]:
        if q >= 120 and not at:
            hits, at = hits + 1, True
        elif q < 115:
            at = False
    bad = np.flatnonzero(after & (off > 10))
    j3 = min(int(np.searchsorted(tt, t1 + 0.3)), len(tt) - 1)
    v = np.hypot(z[:, 3], z[:, 4])
    last = tt >= end - 2
    ld = lambda j: float(np.hypot(*(z[j, 7:9] - a_lev)) * to_n * DEG)
    tilt = z[last, 5:7] * to_n * DEG
    along = (z[after][:, 1:3] @ u)[: 200]
    out = dict(case=named, past=float(-along.min()), beyond=float(along.max()), rest1=float(np.median(off[(tt >= t1 + 2.0) & (tt < t1 + 3.0)])), truth=truth, lean=lean, seed=seed, arm="new" if NEW else "main", hits=hits, rmax=float(r[k0:][: 200].max()), back=(None if len(bad) and bad[-1] >= len(tt) - 3 else round(float(tt[bad[-1]] - t1), 2) if len(bad) else 0.0),
               rest=float(np.median(off[last])), out=bool(r[-1] > 100), v03=float(v[j3]), vmax1=float(v[after & (tt <= t1 + 1.0)].max()), far1=float(np.hypot(z[after][:, 1] - z[k, 1], z[after][:, 2] - z[k, 2])[tt[after] <= t1 + 1.0].max()), swing=float(np.percentile(np.hypot(*(tilt - tilt.mean(0)).T), 99)), lev0=ld(max(k - 1, 0)), levmax=float(np.hypot(*(z[after][:, 7:9] - a_lev).T).max() * to_n * DEG), lev1=ld(-1),
               tilt0=float(np.hypot(*(z[k, 5:7] + a_lev)) * to_n * DEG), tiltmax=float(np.hypot(*z[after][:, 5:7].T).max() * to_n * DEG), drag0=float(z[k, 13]), drag1=float(z[-1, 13]), gain0=float(z[k, 15]), gain1=float(z[-1, 15]),
               pullmax=float(np.nanmax(np.hypot(z[:, 9], z[:, 10]))) if NEW else float(np.nanmax(np.hypot(z[:, 11], z[:, 12]))), level_before=ld(int(np.searchsorted(tt, max(T0 - 0.05, 0.1)))), **{a: b for a, b in note.items() if a not in ("kick", "placed")})
    return (out, z) if keep else out


def job(a): return fly(*a)


def table(res):
    keys = list(dict.fromkeys((v["case"], v["truth"], v["lean"]) for v in res))
    q = lambda some, k, p: np.percentile([v[k] for v in some if v.get(k) is not None] or [np.nan], p)
    for c in keys:
        some = [v for v in res if (v["case"], v["truth"], v["lean"]) == c]
        n = len(some)
        extra = ""
        for k in ("plate_off", "let_go_tilt"):
            if any(k in v for v in some):
                extra += f" {k} {q(some, k, 50):.1f}/{q(some, k, 100):.1f}"
        print(f"{c[0]:14} {c[1][:30]:7} {c[2]:3.1f} {some[0]['arm']:4} n{n:3} runs with a hit {sum(v['hits'] > 0 for v in some):2} ({sum(v['hits'] for v in some)}) out {sum(v['out'] for v in some):2} never back {sum(v['back'] is None for v in some):2} back {q(some, 'back', 50):.1f}/{q(some, 'back', 90):.1f}"
              f" rmax {q(some, 'rmax', 50):.0f}/{q(some, 'rmax', 100):.0f} rest {q(some, 'rest', 50):.1f}/{q(some, 'rest', 90):.1f}/{q(some, 'rest', 100):.0f} swing {q(some, 'swing', 50):.2f}/{q(some, 'swing', 90):.1f}"
              f" | level off: before {q(some, 'level_before', 50):.2f}/{q(some, 'level_before', 100):.1f}, at {q(some, 'lev0', 50):.2f}/{q(some, 'lev0', 100):.1f}, most {q(some, 'levmax', 50):.2f}/{q(some, 'levmax', 100):.1f}, end {q(some, 'lev1', 50):.2f}/{q(some, 'lev1', 100):.1f}"
              f" | tilt at {q(some, 'tilt0', 50):.1f}/{q(some, 'tilt0', 100):.1f} | pull most {q(some, 'pullmax', 50):.0f}/{q(some, 'pullmax', 100):.0f} drag {q(some, 'drag0', 50):.0f}>{q(some, 'drag1', 50):.0f} gain {q(some, 'gain0', 50):.2f}>{q(some, 'gain1', 50):.2f}{extra}")


def main():
    ap = argparse.ArgumentParser()
    for x in ("cases", "truths", "leans", "seeds"):
        ap.add_argument(x)
    ap.add_argument("-j", type=int, default=4); ap.add_argument("-o", required=True)
    a = ap.parse_args()
    lo, _, hi = a.seeds.partition("-")
    jobs = [(c, tr, float(l), s) for c in a.cases.split(",") for tr in a.truths.split(",") for l in a.leans.split(",") for s in range(int(lo), int(hi or lo) + 1)]
    from multiprocessing import get_context
    res = []
    with get_context("spawn").Pool(a.j) as ex, open(a.o, "w") as f:
        for v in ex.imap(job, jobs, chunksize=2):
            res.append(v); f.write(json.dumps(v) + "\n"); f.flush()
    table(res)


if __name__ == "__main__":
    main()
