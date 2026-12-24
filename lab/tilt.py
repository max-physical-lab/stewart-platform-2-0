"""LAB. The ball tests on the quick ball (ballsim.py: plant/rolling.py's law), run as the served machine runs them: the real law, filter, player and judge
at 120 Hz, the engine's pose filter with its two caps at 800 Hz, the drives.  python lab/tilt.py LAWS TESTS SEEDS TRUTHS [-j N] [-o FILE]

LAWS   ;-separated: today | step1 | factor,v_max,share (control/feasible.py's three numbers), each with optional |k=v,… for ControlSpec and KFSpec
TESTS  ,-separated: G1 … F17, L1.4 (a circle of 60 mm in 1.4 s), R (24 s at rest at the centre)
TRUTHS tennis (its felt drawn by the seed) | rand (any ball, drawn by the seed) | glued (it does not move: what the camera's noise alone does) | any spec"""
import argparse, json, math, os, pickle, sys
from collections import deque
from dataclasses import replace
from multiprocessing import get_context
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE)]
import numpy as np
from ballsim import G, params, start, step
from control import balltests, feasible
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
WAIT, DRIVE = 1, 0.0066  # ticks and s from the engine's command to the plate (REAL 12-25: 7 to 8 ms in all)
D = G / (1 + K) * math.pi / 180  # mm/s² per deg of lean
LEVEL, LATENCY_MS, NOISE_PX = 0.6, (10.0, 40.0), (0.2, 1.0)  # as evals/balltests.py draws them
LAWS = {"today": "4,937.5,0.04", "step1": "2,74.3,0.2"}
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
    nums, _, ov = name.partition("|")
    feasible.LAB = tuple(float(x) for x in LAWS.get(nums, nums).split(","))
    o = overrides(ov)
    law = Balancer(K, PIV, CONE, replace(ControlSpec(), **{k: v for k, v in o.items() if k in ControlSpec.__dataclass_fields__}), lag=LAG)
    law.bound(IK, HOME, A_PLAN, 937.5)
    kf = replace(KFSpec(), **{k: v for k, v in o.items() if k in KFSpec.__dataclass_fields__})
    return law, lambda: BallKF(K, kf)


def program(test, seed):
    if test == "R":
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
    law, new_kf = made(name)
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
    t, i, over, end = 0.0, 0, False, balltests.START_S
    k_drive = 1 - math.exp(-dt / DRIVE)
    while t < end and not over:
        # the engine's tick: a critically damped follow within the speed and the acceleration the cranks have
        acc = W_ENG * W_ENG * (told - cmd) - 2 * W_ENG * cv
        n = math.hypot(*acc)
        if n > A_ENG * D:
            acc *= A_ENG * D / n
        v1 = cv + acc * dt
        cap, n = V_ENG / float(np.interp(math.hypot(*cmd), R_J, J_J)), math.hypot(*v1)
        if n > cap:
            v1 *= cap / n
        cmd = cmd + (cv + v1) / 2 * dt
        cv = v1
        line.append(cmd)
        new = plate + (line.popleft() - plate) * k_drive
        w = (new - plate) / dt
        nn, mid = -dr * (w - pw) / dt * to_n, (new + plate) / 2 * to_n + n_lev
        plate, pw = new, w
        if not glued:
            step(s, P, waves, mid[0], mid[1], nn[0], nn[1], dt / SUB, SUB)
        i += 1
        t = i * dt
        while t >= next_f:
            frames.append((t, t + latency, s[:2] + rng.normal(0, noise_px / PX_MM, 2)))
            next_f += 1 / 120
        if t >= next_l:  # the host's tick (host/session/modes.py Balance.pose)
            next_l += 1 / LAW_HZ
            est.predict(t, a_exp, law.path is not None)
            if last_l is not None:
                a_exp = a_exp + (cmd - a_exp) * (1 - math.exp(-(t - last_l) / LAG))
            last_l = t
            while frames and frames[0][1] <= t:
                f = frames.popleft()
                seen.append((f[0], *f[2]))
                est.correct(f[0], f[2])
            if est.x is not None and t - est.seen > 0.5:
                est = new_kf()
                est.predict(t, a_exp)
            st = est.state()
            play.tick(t, st)
            if began[0] is not None and end == balltests.START_S:
                end = began[0] + prog.secs
            law(t, st)
            told = law.a.copy()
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
    out = {"told_v": [float(np.percentile(vt, 99)), float(vt.max())], "tilt_v": [float(np.sqrt(np.mean(vc**2))), float(np.percentile(vc, 99)), float(vc.max())],
           "crank_v": [float(np.sqrt(np.mean(qd**2))), float(np.abs(qd).max())], "crank_a": float(np.abs(np.diff(qd, axis=0)).max() * HZ),
           "lean": float(np.hypot(*cmd.T).max())}
    if test == "R":
        d = np.hypot(r[:, 1], r[:, 2])
        still = np.hypot(r[1:, 3], r[1:, 4]) < 2.0  # mm/s
        out["rest"] = {"mm": [float(np.median(d)), float(d.max())], "crank_v": out["crank_v"][0], "still": float(still.mean()),
                       "crank_v_still": float(np.sqrt(np.mean(qd[still] ** 2))) if still.sum() > 50 else None,
                       "lean_rms": float(np.sqrt(((cmd - cmd.mean(0)) ** 2).sum(1).mean()))}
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
    fly("today", "G1", 0, "tennis")  # (compiled once, before the others start)
    out = open(a.o, "a") if a.o else sys.stdout
    with get_context("fork" if sys.platform == "linux" else "spawn").Pool(a.j) as ex:
        for v in ex.imap_unordered(job, jobs, chunksize=2):
            out.write(json.dumps(v) + "\n")
            out.flush()


if __name__ == "__main__":
    main()
