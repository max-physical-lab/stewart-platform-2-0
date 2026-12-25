"""LAB. The ball tests on the quick ball (ballsim.py: plant/rolling.py's law), run as the served machine runs them: the real law, filter, player and judge
at 120 Hz, the engine's pose filter with its two caps at 800 Hz, the drives.  python lab/tilt.py LAWS TESTS SEEDS TRUTHS [-j N] [-o FILE]

LAWS   ;-separated: a name, then |k=v,… for ControlSpec, KFSpec and the lab's own: eng (rad/s of the daemon's filter), omega (rad/s of the law's shaper), rate (× the
       law's rate bound), lead (ms more that a way is led by), vlaw (deg/s of crank the law's bounds are cut for), veng (deg/s of crank the engine lets through), and a time of lateness from `lo` s after the start for `len` s: gap (ms between the
       host's ticks), jit (ms: the time from one of them to the next drawn from 5 to this), late (ms from an order to the engine), cam (ms more from a frame to the host)
TESTS  ,-separated: G1 … F17, L1.4 (a circle of 60 mm in 1.4 s), R (24 s at rest at the centre), N40 (there, knocked to 40 mm/s every 4 s), D1 (there, the base leans 1 deg more from 8 s on)
TRUTHS tennis (its felt drawn by the seed) | rand (any ball, drawn by the seed) | glued (it does not move: what the camera's noise alone does) | any spec"""
import argparse, json, math, os, sys
from collections import deque
from dataclasses import replace
from multiprocessing import get_context
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE)]
import numpy as np
from ballsim import G, params, start, step
from control import balltests
from control.balancer import Balancer, ControlSpec, overrides
from control.ctlkernel import tilt_poses
from control.estimator import BallKF, KFSpec
from control.reference import path
from host.base.balljudge import judge
from host.safety.accel import A_PLAN
from host.session.ballplay import Play, check
from hw.ball import BALLS
from hw.ballsample import resolve, sample_ball
from kin.crank import ZERO, CrankIK

DOC = json.load(open(HERE.parent / "rtcore/testdata/balance_stream.json"))  # the rig's legs, home and pivot, public
B, K = BALLS["tennis"], BALLS["tennis"].k
HOME, PIV, CONE = np.r_[DOC["home"], 0, 0, 0].astype(float), np.array(DOC["pivot"], float), float(os.environ.get("CONE", 19.511))
LAG, PX_MM = 0.005410793666727478, 3.084444267599281  # s, the lag the host leads by (ball_lag.json); px a mm (lab/machine.py)
HZ, LAW_HZ, SUB = 800.0, 120.0, 3
W_ENG, V_ENG, A_ENG = 135.0, 74.3, 2400.0  # the engine: its filter's rad/s; crank deg/s; deg/s² of tilt (4398 of crank, shared among the axes)
TTL = 0.050  # s an order is in force for: then the engine brakes to a stand and waits for the next (rtcore sp2-core engine/tick.rs)
WAIT, DRIVE = 1, 0.0066  # ticks and s from the engine's command to the plate (REAL 12-25: 7 to 8 ms in all)
D = G / (1 + K) * math.pi / 180  # mm/s² per deg of lean
LEVEL, LATENCY_MS = 0.6, (10.0, 40.0)  # as evals/balltests.py draws them
NOISE_PX = tuple(float(x) for x in os.environ.get("NOISE_PX", "0.2,1.0").split(","))  # (REAL: 0.3)
HOP = tuple(float(x) for x in os.environ.get("HOP", "0,0,0").split(","))  # a frame's chance to be found beside the ball, how far (mm), and the next one's to stay there
CROSS = getattr(BallKF, "lies", None) is not None  # law-held-b's filter: it forgets by itself
SPEED = ("G", "H", "F", "L")


def rig():
    o, L = CrankIK.__new__(CrankIK), DOC["legs"]
    g = lambda k: np.array([q[k] for q in L], float)
    o.center = np.array(DOC["center"], float)
    o.w, o.pivot, o.e1, o.e2, o.c, o.rod, o.upper = (g(k) for k in ("w", "pivot", "e1", "e2", "c", "rod", "upper"))
    o.n = 6
    o._K = np.ascontiguousarray(np.column_stack([o.upper, o.pivot, o.e1, o.e2, o.c, o.rod]))
    o.branch = np.abs(o.candidates(ZERO)[0]).argmin(0)
    return o


IK = rig()


def cranks(a):
    """(n, 6) deg: the cranks at the tilts a (n, 2) mm/s²."""
    poses = np.empty((len(a), 6))
    tilt_poses(np.ascontiguousarray(a), K, 23.0, PIV, poses)
    return np.degrees(IK.reach_many(HOME + poses)[0])


def _worst_j():
    r, e, phi = np.linspace(0, 1, 13) * G / (1 + K) * math.sin(math.radians(21.0)), 5.0, np.linspace(0, 2 * np.pi, 48, endpoint=False)
    out = []
    for x in r:
        a = x * np.c_[np.cos(phi), np.sin(phi)]
        d = [(cranks(a + u) - cranks(a - u)) / (2 * e) for u in (np.array([e, 0]), np.array([0, e]))]
        out.append(np.hypot(*d).max())
    return r, np.array(out)


R_J, J_J = _worst_j()  # deg of crank per mm/s², the worst leg and direction at each lean


def truth_of(spec, seed):
    if spec == "rand":
        return sample_ball(seed)
    if spec == "glued":
        return B
    return replace(resolve(spec), relief_seed=float(seed))


def draw(seed):
    rng = np.random.default_rng([seed, 1, 0])
    level = rng.uniform(-LEVEL, LEVEL, 2).round(3)
    return level, float(rng.uniform(*LATENCY_MS)) / 1000, float(rng.uniform(*NOISE_PX))


def made(name):
    _, _, ov = name.partition("|")
    o = overrides(ov)
    law = Balancer(K, PIV, CONE, replace(ControlSpec(), **{k: v for k, v in o.items() if k in ControlSpec.__dataclass_fields__}), lag=LAG)
    law.bound(IK, HOME, A_PLAN, o.get("vlaw", V_ENG))
    if "omega" in o or "rate" in o:
        lim = replace(law.limits, omega=o.get("omega", law.limits.omega), rate=law.limits.rate * o.get("rate", 1.0))
        law.shape(lim.omega, lim.w_cap)
        law.limits = lim
    law.lag += o.get("lead", 0.0) / 1000  # ms more that a way's feedforward goes ahead by
    kf = replace(KFSpec(), **{k: v for k, v in o.items() if k in KFSpec.__dataclass_fields__})
    return law, lambda: BallKF(K, kf), o


def program(test, seed):
    if test[0] in "RND":
        return balltests.Program("G1", seed, 24.0, targets=((0.0, 0.0, 0.0),))
    if test[0] == "L":
        p = balltests.program("F7", seed)
        turn = float(np.random.default_rng([seed, 11]).uniform(0, 2 * math.pi))
        return replace(p, path=path("circle", 60.0, float(test[1:]), balltests.RAMP_S, balltests.SECS, 0, turn))
    return balltests.program(test, seed)


def fly(name, test, seed, truth, keep=False):
    ball, glued = truth_of(truth, seed), truth == "glued"
    lev, latency, noise_px = draw(seed)
    P, waves = params(ball)
    law, new_kf, o = made(name)
    w_eng, v_eng, lo, span = o.get("eng", W_ENG), o.get("veng", V_ENG), o.get("lo", 8.0), o.get("len", 5.0)
    gap, late, cam, jit = (o.get(k, 0.0) / 1000 for k in ("gap", "late", "cam", "jit"))
    draws, due = np.random.default_rng([seed, 41]), 0.0
    orders, acted, came = deque(), -1.0, 0.0
    hops, now = np.random.default_rng([seed, 31]), None
    est, prog = new_kf(), program(test, seed)
    check(prog, law)
    rng = np.random.default_rng([seed, 5])
    s = start(0.0, 0.0, seed)
    n_lev = np.array([math.sin(math.radians(lev[1])), -math.sin(math.radians(lev[0]))])
    to_n = (1 + K) / G
    dr = ((1 + ball.k) * ball.radius - (1 + K) * B.radius) * 1e3 / (1 + ball.k)
    dt = 1 / HZ
    began, pushed = [None], []
    play = Play(prog, law, lambda t: began.__setitem__(0, t), lambda x, y: None, lambda t, v: pushed.append((t, *v)))
    a_exp, told, cmd, cv, plate, pw = (np.zeros(2) for _ in range(6))
    line = deque([np.zeros(2)] * WAIT)
    frames, seen, rows = deque(), [], []
    next_f, next_l, last_l = float(rng.uniform(0, 1 / 120)), float(rng.uniform(0, 1 / LAW_HZ)), None
    t, i, over, end, knocks = 0.0, 0, False, balltests.START_S, 0
    k_drive = 1 - math.exp(-dt / DRIVE)
    while t < end and not over:
        while orders and orders[0][0] <= t:
            told, came = orders.popleft()[1], t
        # the engine's tick: a critically damped follow within the speed and the acceleration the cranks have
        acc = w_eng * w_eng * (told - cmd) - 2 * w_eng * cv if t - came <= TTL else -cv / dt
        n = math.hypot(*acc)
        if n > A_ENG * D:
            acc *= A_ENG * D / n
        v1 = cv + acc * dt
        cap, n = v_eng / float(np.interp(math.hypot(*cmd), R_J, J_J)), math.hypot(*v1)
        if n > cap:
            v1 *= cap / n
        cmd = cmd + (cv + v1) / 2 * dt
        cv = v1
        line.append(cmd)
        new = plate + (line.popleft() - plate) * k_drive
        w = (new - plate) / dt
        nn, mid = -dr * (w - pw) / dt * to_n, (new + plate) / 2 * to_n + n_lev
        plate, pw = new, w
        if test[0] in "ND" and began[0] is not None:
            since = t - began[0]
            if test[0] == "N" and knocks < 4 and since >= 5 + 4 * knocks:
                b = float(np.random.default_rng([seed, 21, knocks]).uniform(0, 2 * math.pi))
                s[2] += float(test[1:]) * math.cos(b)
                s[3] += float(test[1:]) * math.sin(b)
                knocks += 1
            if test[0] == "D" and not knocks and since >= 8:
                b = float(np.random.default_rng([seed, 21, 0]).uniform(0, 2 * math.pi))
                n_lev = n_lev + math.sin(math.radians(float(test[1:]))) * np.array([math.cos(b), math.sin(b)])
                knocks = 1
        if not glued:
            step(s, P, waves, mid[0], mid[1], nn[0], nn[1], dt / SUB, SUB)
        i += 1
        t = i * dt
        hit = began[0] is not None and lo <= t - began[0] < lo + span
        while t >= next_f:
            hop = hops.random() < HOP[0] if now is None else hops.random() < HOP[2]  # (REAL 12-25: the outline is found beside itself in some frames)
            now = None if not hop else (now if now is not None else HOP[1] * np.array([math.cos(b := hops.uniform(0, 2 * math.pi)), math.sin(b)]))
            frames.append((t, t + latency + (cam if hit else 0.0), s[:2] + rng.normal(0, noise_px / PX_MM, 2) + (0.0 if now is None else now)))
            next_f += 1 / 120
        if t >= next_l or (hit and jit and t >= due):  # the host's tick (host/session/modes.py Balance.pose)
            next_l += 1 / LAW_HZ if t >= next_l else 0.0
            est.predict(t, a_exp)
            if last_l is not None:
                a_exp = a_exp + (cmd - a_exp) * (1 - math.exp(-(t - last_l) / LAG))
            last_l = t
            if not hit or (t >= due if jit else t - acted >= gap - 1e-9):  # (held up, it goes on later with what it then knows of the plate)
                acted, due = t, t + (draws.uniform(0.005, jit) if jit else 0.0)
                while frames and frames[0][1] <= t:
                    f = frames.popleft()
                    seen.append((f[0], *f[2]))
                    est.correct(f[0], f[2])
                if est.x is not None and t - est.seen > 0.5:
                    if CROSS:
                        est.restart()
                    else:
                        est = new_kf()
                        est.predict(t, a_exp)
                st = est.state()
                play.tick(t, st)
                if began[0] is not None and end == balltests.START_S:
                    end = began[0] + prog.secs
                law(t, st)
                orders.append((t + (late if hit else 0.0), law.a.copy()))
        over = math.hypot(s[0], s[1]) > 125.0
        rows.append((t, s[0], s[1], s[2], s[3], told[0], told[1], cmd[0], cmd[1]))
    rows = np.array(rows)
    t0 = began[0]
    base = 0.0 if t0 is None else t0
    sn = [(a - base, x, y) for a, x, y in seen]
    if over:  # (its last sightings, still on their way, say that it is at the rail)
        sn = [q for q in sn if q[0] < t - base] + [(t - base + 0.01 * j, s[0], s[1]) for j in range(6)]
    secs = prog.secs if t0 is not None else balltests.START_S
    v = judge(prog, sn, secs, started=t0 is not None, pushed=[(a - base, x, y) for a, x, y in pushed], cap_deg=CONE)
    out = {"law": name, "test": test, "seed": seed, "truth": truth, "ok": bool(v["ok"]), "void": v["void"], "rail": int((v.get("rail") or {}).get("contacts") or 0),
           "why": None if v["ok"] or v["void"] else (v["fail"] or {}).get("mark"), "path": v.get("path"),
           "pushes": [(q["mm_s"], q["out_mm"], q["back_s"]) for q in v.get("pushes") or []],
           "steps": [(e.get("reach_s"), e.get("settle_s")) for e in (v.get("steps") or {}).get("each", [])]}
    out |= moved(rows, base, test, t0 is not None)
    if t0 is not None:
        out["rests"] = rests(rows, base, prog, test)
        out["parts"] = {k: part(rows, base + a, base + b) for k, a, b in (("before", lo - 3, lo), ("in", lo, lo + span), ("after", lo + span + 1, lo + span + 6))}
        out["dips"] = [q for q in (float(np.hypot(*(rows[(rows[:, 0] >= base + a) & (rows[:, 0] < base + b), 1:3]).T).max(initial=0.0)) for a, b in ((lo - 3, lo), (lo, lo + span), (lo + span, 99.0)))]
    return (out, rows, base) if keep else out


def moved(rows, base, test, began):
    """How the plate and the cranks moved from the program's start on: deg/s of tilt told and commanded, deg/s and deg/s² of crank; R: from 3 s on, at rest."""
    r = rows[rows[:, 0] >= base + (3.0 if test == "R" else 0.0)]
    if len(r) < 100:
        return {}
    tilt = lambda a: np.degrees(np.arcsin(np.clip(a / G * (1 + K), -1, 1)))
    told, cmd = tilt(r[:, 5:7]), tilt(r[:, 7:9])
    at = np.flatnonzero(np.any(np.diff(r[:, 5:7], axis=0), axis=1))  # the ticks at which the law spoke
    vt = np.hypot(*(np.diff(told[at + 1], axis=0) / np.diff(r[at, 0])[:, None]).T) if len(at) > 9 else np.zeros(1)
    vc = np.hypot(*(np.diff(cmd, axis=0) * HZ).T)
    q = cranks(r[:, 7:9])
    qd = np.diff(q, axis=0) * HZ
    qa = np.diff(qd, axis=0) * HZ
    asked = np.hypot(*(np.diff(told[at + 1], 2, axis=0) * LAW_HZ**2).T) if len(at) > 9 else np.zeros(1)
    out = {"legs": {"rms": float(np.sqrt(np.mean(qa**2, axis=0)).max()), "p999": float(np.percentile(np.abs(qa).max(1), 99.9)), "max": float(np.abs(qa).max()), "over2000": float((np.abs(qa).max(1) > 2000).mean()),
                    "travel": float(np.abs(qd).mean(0).max()), "v_max": float(np.abs(qd).max()), "asked_over": float((asked > A_ENG).mean())},
           "told_v": [float(np.percentile(vt, 99)), float(vt.max())], "tilt_v": [float(np.sqrt(np.mean(vc**2))), float(np.percentile(vc, 99)), float(vc.max())],
           "crank_v": [float(np.sqrt(np.mean(qd**2))), float(np.abs(qd).max())], "crank_a": float(np.abs(np.diff(qd, axis=0)).max() * HZ),
           "lean": float(np.hypot(*cmd.T).max()), "drive": drive(cmd)}
    if test == "R":
        d = np.hypot(r[:, 1], r[:, 2])
        still = np.hypot(r[1:, 3], r[1:, 4]) < 2.0  # mm/s
        out["rest"] = {"mm": [float(np.median(d)), float(d.max())], "crank_v": out["crank_v"][0], "still": float(still.mean()),
                       "crank_v_still": float(np.sqrt(np.mean(qd[still] ** 2))) if still.sum() > 50 else None,
                       "lean_rms": float(np.sqrt(((cmd - cmd.mean(0)) ** 2).sum(1).mean()))}
    return out


def part(rows, a, b):
    """The commanded tilt between a and b: rate deg/s rms, and the main frequency (Hz) of the rate between 1 and 5 Hz."""
    r = rows[(rows[:, 0] >= a) & (rows[:, 0] < b)][::4]
    if len(r) < 200:
        return None
    v = np.diff(np.degrees(np.arcsin(r[:, 7:9] / G * (1 + K))), axis=0) * HZ / 4
    F, f = (abs(np.fft.rfft((v - v.mean(0)) * np.hanning(len(v))[:, None], 4096, axis=0)) ** 2).sum(1), np.fft.rfftfreq(4096, 4 / HZ)
    k = (f > 1) & (f < 5)
    return [float(np.sqrt((v**2).sum(1).mean())), float(f[k][F[k].argmax()])]


def drive(cmd):
    """How hard the plate is driven, as read off the recordings (200 Hz): the tilt's rate rms, 99 % and most (deg/s), its acceleration rms and 99 % (deg/s²), the
    share of the time (and the longest, s) in which the rate over 0.5 s is over 30 deg/s rms, the acceleration's rms in 0-5, 5-15, 5-8, 8-15 and 15-40 Hz."""
    v = np.diff(cmd[::4], axis=0) * HZ / 4
    a, r = np.hypot(*(np.diff(v, axis=0) * HZ / 4).T), np.hypot(*v.T)
    s = np.array([math.sqrt((r[i : i + 100] ** 2).mean()) for i in range(0, len(r) - 100, 20)] or [0.0])
    f, F = np.fft.rfftfreq(len(v), 4 / HZ), (abs(np.fft.rfft(v, axis=0)) ** 2).sum(1)
    band = lambda lo, hi: math.sqrt(2 * (F * (2 * np.pi * f) ** 2)[(f >= lo) & (f < hi)].sum()) / len(v)
    run = best = 0
    for x in s > 30:
        run = run + 1 if x else 0
        best = max(best, run)
    return [float(x) for x in (math.sqrt((r**2).mean()), np.percentile(r, 99), r.max(), math.sqrt((a**2).mean()), np.percentile(a, 99), (s > 30).mean(), best * 0.1 + 0.4 * (best > 0), band(0, 5), band(5, 15), band(5, 8), band(8, 15), band(15, 40))]


def rests(rows, base, prog, test):
    """Each time the ball has one place to be at (lab/realread.py's window and numbers, of the commanded tilt): sway deg rms and rate deg/s rms from 1.5 s after the
    order (the drift taken out), the share of 1 s pieces over 1 deg rms, the ball's wobble 0.15 to 0.65 s after it is first within 10 mm, its farthest from the
    point after 1.5 s; after a knock or a step of the base: how far it went and when it was back within 10 mm for good (s)."""
    t, end = rows[:, 0] - base, rows[-1, 0] - base
    if test[0] in "RND":
        at = [(0.0, 0.0, 0.0)] if test == "R" else [(q, 0.0, 0.0) for q in ([5, 9, 13, 17] if test[0] == "N" else [8])]
    elif test[0] == "G":
        at = [tuple(q) for q in prog.targets]
    else:
        return []
    out = []
    for i, (a, x, y) in enumerate(at):
        b = at[i + 1][0] if i + 1 < len(at) else end
        k = (t >= a) & (t < b)
        d, tt = np.hypot(rows[k, 1] - x, rows[k, 2] - y), t[k] - a
        w = np.arange(a + (3.0 if test == "R" else 1.5), b, 0.005)
        if len(w) < 180 or not len(d):
            continue
        X = np.degrees(np.arcsin(np.column_stack([np.interp(w, t, rows[:, j]) for j in (7, 8)]) / G * (1 + K)))
        X = X - np.column_stack([np.polyval(np.polyfit(w - w[0], X[:, j], 1), w - w[0]) for j in (0, 1)])
        v = np.diff(X, axis=0) / 0.005
        pieces = [np.sqrt(((p - p.mean(0)) ** 2).sum(1).mean()) > 1.0 for p in (X[j : j + 200] for j in range(0, len(X) - 150, 200))]
        near = np.flatnonzero(d < 10)
        q = (t >= a + tt[near[0]] + 0.15) & (t < a + tt[near[0]] + 0.65) if len(near) else np.zeros(len(t), bool)
        away = np.flatnonzero(d > 10)
        out.append({"sway": float(np.sqrt((X**2).sum(1).mean())), "rate": float(np.sqrt((v**2).sum(1).mean())), "swing": float(np.mean(pieces)),
                    "wobble": float(np.sqrt(((rows[q, 1:3] - rows[q, 1:3].mean(0)) ** 2).sum(1).mean())) if q.sum() > 50 else None,
                    "late_mm": float(d[tt > 1.5].max()) if (tt > 1.5).any() else None, "far": float(d.max()), "back": float(tt[away[-1]]) if len(away) else 0.0})
    return out


def job(a):
    try:
        return fly(*a)
    except Exception as e:  # noqa: BLE001 (one run of many: said, not lost)
        return {"law": a[0], "test": a[1], "seed": a[2], "truth": a[3], "error": f"{type(e).__name__}: {e}"}


def main():
    ap = argparse.ArgumentParser()
    for x in ("laws", "tests", "seeds", "truths"):
        ap.add_argument(x)
    ap.add_argument("-j", type=int, default=4)
    ap.add_argument("-o")
    a = ap.parse_args()
    lo, _, hi = a.seeds.partition("-")
    jobs = [(l, t, s, tr) for tr in a.truths.split(",") for t in a.tests.split(",") for s in range(int(lo), int(hi or lo) + 1) for l in a.laws.split(";")]
    fly("main", "G1", 0, "tennis")  # (compiled once, before the others start)
    out = open(a.o, "a") if a.o else sys.stdout
    with get_context("fork" if sys.platform == "linux" else "spawn").Pool(a.j) as ex:
        for v in ex.imap_unordered(job, jobs, chunksize=2):
            out.write(json.dumps(v) + "\n")
            out.flush()


if __name__ == "__main__":
    main()
