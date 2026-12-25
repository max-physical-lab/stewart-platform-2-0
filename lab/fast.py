"""One run of a ball test on the quick ball, with the real law, filter, player and judge. python lab/fast.py LAW TESTS SEEDS TRUTH [-j N] -> jsonl"""
import argparse, json, math, pickle, sys, os
from collections import deque
from dataclasses import replace
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import numpy as np
from control import balltests
from control.balancer import Balancer, ControlSpec
from control.estimator import BallKF, KFSpec
from host.base.balljudge import judge
from host.session.ballplay import Play, check
from hw.ball import BALLS, Ball
from hw.ballsample import resolve, sample_ball
from ballsim import G, params, relief, start, step
from chain import TICK, Chain

M = pickle.load(open(Path(__file__).parent / "machine.pkl", "rb"))
HZ = 800.0
SUB = 3
B = BALLS["tennis"]
LEVEL, LATENCY_MS, NOISE_PX, STAMP = 0.6, (10.0, 40.0), (0.2, 1.0), 0.010  # deg, ms, px, s (± how wrong a run's stamps are)


try:
    from evals.balltests import MACHINE  # (what was measured of REAL, once the simulator has it)
    from hw.ballsample import of_run
except ImportError:
    MACHINE = None


def truth_of(spec: str, seed: int) -> tuple[Ball, float]:
    """tennis | rand | hold (a tennis ball whose felt is drawn: from none to the most) | old (main's tennis: sticks at once, no give) | any spec"""
    if MACHINE and not os.environ.get("OLD_BALL"):
        ball = resolve(of_run(spec, seed))
        return (ball if spec in ("rand", "tennis") else replace(ball, relief_seed=float(seed))), 3e-4
    if spec == "rand":
        return sample_ball(seed), 3e-4
    if spec == "old":
        return replace(B, give=0.0, relief=0.0, prompt=1.0, roll_s=2.3e-3), 1e-7  # (its age at a turn is ONCE_S's now)
    if spec == "free":
        return replace(B, give=0.0, relief=0.0, prompt=0.0, roll=2e-5, roll_s=0.0), 3e-4
    if spec == "hold":
        r = np.random.default_rng([seed, 99])
        deg, roll = r.uniform(0.0, 7.5), r.uniform(0.2e-3, 1.0e-3)
        return replace(B, roll=roll, roll_s=max(roll, B.radius * math.tan(math.radians(deg))), prompt=min(1.0, max(0.0, r.uniform(-0.5, 1.5))),
                       give=max(0.0, r.uniform(-0.5, 2.0)) * 1e-3, relief=math.tan(math.radians(max(0.0, r.uniform(-0.5, 2.2)))), relief_seed=float(seed)), 3e-4
    return replace(resolve(spec), relief_seed=float(seed)), 3e-4


def draw(seed: int):
    rng = np.random.default_rng([seed, 1, 0])  # evals/balltests.py draw's
    if MACHINE and not os.environ.get("OLD_MACHINE"):
        m = {name: r.draw(rng) for name, r in MACHINE.items()}
        return np.round([m["roll_deg"], m["pitch_deg"]], 3), m["latency_ms"] / 1000, m["noise_px"], float(rng.uniform(-STAMP, STAMP))
    level = rng.uniform(-LEVEL, LEVEL, 2).round(3)
    return level, float(rng.uniform(*LATENCY_MS)) / 1000, float(rng.uniform(*NOISE_PX)), float(rng.uniform(-STAMP, STAMP))


def make_law(name: str):
    """(law, filter) of a law's name: `main`, or module:factory options"""
    if name == "main" or name.startswith("main:"):
        from control.balancer import overrides
        o = overrides(name[5:]) if ":" in name else {}
        kf = {k: v for k, v in o.items() if k in KFSpec.__dataclass_fields__}
        ct = {k: v for k, v in o.items() if k in ControlSpec.__dataclass_fields__}
        law = Balancer(B.k, M["c"], M["cone"], replace(ControlSpec(), **ct), lag=M["lag"])
        return law, lambda: BallKF(B.k, replace(KFSpec(), **kf))
    import protos
    return protos.make(name, B.k, M)


def fly(name: str, test: str, seed: int, truth: str, delay: float = 0.0066, keep: bool = False, level=None, tape=None, real=False, fps=120.0, salt=0):
    """`real`: the plate follows as REAL's (lab/chain.py; `delay` is then what comes on top of it) and the host ticks as there; `fps`: the camera's; `salt`: another draw of the camera's noise."""
    ball, way = truth_of(truth, seed)
    lev, latency, noise_px, stamp = draw(seed)
    if level is not None:
        lev = np.asarray(level, float)
    P, waves = params(ball, way)
    know, _, plain = name.rpartition("|")  # "pv,b,k,tau=0.1|LAW": what the law is told as it is: p v; the pull there, without and with the drag; ahead by tau s
    know = {q.partition("=")[0]: float(q.partition("=")[2] or 1) for q in know.split(",") if q}
    law, new_kf = make_law(plain)
    law.shape(M["limits"].omega, M["limits"].w_cap)
    law.limits = M["limits"]
    est = new_kf()
    test, gap = test.removesuffix("gap"), test.endswith("gap")
    prog = balltests.program(test, seed)
    check(prog, law)
    rng = np.random.default_rng([seed, 5] + [salt] * (salt > 0))
    s = start(0.0, 0.0, seed)
    n_lev = np.array([math.sin(math.radians(lev[1])), -math.sin(math.radians(lev[0]))])
    to_n = (1 + B.k) / G
    dr = ((1 + ball.k) * ball.radius - (1 + B.k) * B.radius) * 1e3 / (1 + ball.k)  # mm: the pivot is not where this ball wants it
    dt = 1 / HZ
    a_exp = np.zeros(2)
    a_plate, w_plate = np.zeros(2), np.zeros(2)
    chain, every, last = Chain(2, HZ, M["lag"], delay + 0.003 * real, real), TICK if real else 1, 0.0
    lag = M["lag"]
    began, pushed = [None], []
    play = Play(prog, law, lambda t: began.__setitem__(0, t), lambda x, y: None, lambda t, v: pushed.append((t, *v)))
    frames, seen, rows = deque(), [], []
    next_f = float(rng.uniform(0, 1 / fps))
    t, i, over, lain = 0.0, 0, False, 0.0
    a_cmd = np.zeros(2)
    end = balltests.START_S
    while t < end and not over:
        # the plate and the ball over the last tick
        a_new = chain(a_cmd)
        w_new = (a_new - a_plate) / dt
        nn = -dr * (w_new - w_plate) / dt * to_n
        a_mid = (a_new + a_plate) / 2
        a_plate, w_plate = a_new, w_new
        n = a_mid * to_n + n_lev
        step(s, P, waves, n[0], n[1], nn[0], nn[1], dt / SUB, SUB)
        t = (i + 1) * dt
        i += 1
        lain = lain + dt if math.hypot(s[2], s[3]) < 1.0 else 0.0
        while t >= next_f:
            if not (gap and began[0] is not None and (t - began[0] - 1.1) % 5.0 < 0.2):  # 0.2 s without a picture every 5 s
                frames.append((t, t + latency, s[:2] + rng.normal(0, noise_px / M["px_mm"], 2)))
            next_f += 1 / fps
        # the host's tick (host/session/modes.py Balance.pose)
        if tape is not None:
            tape.append([t, a_exp.copy(), [], s[:4].copy(), np.array(relief(s, P, waves, 0.0, 0.0)) + G / (1 + B.k) * n_lev])
        if i % every:
            continue
        est.predict(t, a_exp)
        a_exp = a_exp + (chain.told - a_exp) * (1 - math.exp((last - t) / lag))
        last = t
        while frames and frames[0][1] <= t:
            f = frames.popleft()
            seen.append((f[0], *f[2]))
            est.correct(min(f[0] + stamp, t), f[2])
            if tape is not None:
                tape[-1][2].append((min(f[0] + stamp, t), f[2]))
        if est.x is not None and t - est.seen > 0.5:
            if hasattr(est, "_level"):
                est.restart()
            else:
                est = new_kf()
                est.predict(t, a_exp)
        st = est.state()
        if know and st["ok"]:
            tau, v = know.get("tau", 0.0), s[2:4].copy()
            if "pv" in know:
                st = {**st, "pos": s[:2].copy(), "vel": v}
            if "b" in know:
                f = np.array(relief(s, P, waves, *(v * tau))) + G / (1 + B.k) * n_lev
                sp = math.hypot(*v)
                if "k" in know:
                    f = f - G / (1 + B.k) * P[3] * v / max(sp, 10.0)
                st = {**st, "bias": f}
        play.tick(t, st)
        if began[0] is not None and end == balltests.START_S:
            end = began[0] + prog.secs
        law(t, st)
        a_cmd = law.a
        r = math.hypot(s[0], s[1])
        over = r > 125.0
        if real or i % 4 == 0:
            rows.append((t, s[0], s[1], s[2], s[3], a_cmd[0], a_cmd[1], *(law.goal(t)), *(st["pos"] if st["ok"] else (np.nan,) * 2), *(st["vel"] if st["ok"] else (np.nan,) * 2), *(st["bias"] if st["ok"] else (np.nan,) * 2), st.get("held", np.nan)))
    rows = np.array(rows)
    t0 = began[0]
    base = 0.0 if t0 is None else t0
    sn = [(a - base, x, y) for a, x, y in seen]
    if over:  # (went over the rail: its last sightings say so)
        sn += [(t - base + 0.01 * j, s[0], s[1]) for j in range(1, 6)]
    secs = prog.secs if t0 is not None else balltests.START_S
    tilt = np.degrees(np.arcsin(np.clip(np.hypot(rows[:, 5], rows[:, 6]) * to_n, 0, 1)))
    played = rows[:, 0] >= base
    plate = np.column_stack([rows[played, 0] - base, tilt[played], 0 * tilt[played]])
    v = judge(prog, sn, secs, started=t0 is not None, pushed=[(a - base, x, y) for a, x, y in pushed], plate=plate, cap_deg=M["cone"])
    v["truth"] = truth
    v["law"] = name
    v["test"] = test + ("gap" if gap else "")
    v["points"] = points(prog, rows, base) if t0 is not None and test in ("G1", "G2") else []
    v["rest"] = rests(prog, rows, base) if t0 is not None else []
    return (v, rows, base) if keep else v


def points(prog, rows, base):
    """Why each point of G1, G2 was missed, by where the ball was: [kind, mm]. ok; stuck: at its end still farther than 10 mm (how far); late: outside at 1.5 s, in at the end (s it took);
    rocked: inside at 1.5 s and out again (how far)."""
    t, out = rows[:, 0] - base, []
    for (a, x, y), b in zip(prog.targets, [q[0] for q in prog.targets[1:]] + [prog.secs]):
        w = (t >= a) & (t < b)
        if t[-1] < b - 0.1:
            break
        r, q = np.hypot(rows[w, 1] - x, rows[w, 2] - y), t[w] - a
        if r[q >= 1.5].max() <= 10:
            out.append(["ok", round(float(np.median(r[q >= 1.5])), 1)])
        elif np.median(r[q > q[-1] - 0.2]) > 10:
            out.append(["stuck", round(float(np.median(r[q > q[-1] - 0.2])), 1)])
        elif r[np.searchsorted(q, 1.5)] > 10:
            out.append(["late", round(float(q[np.flatnonzero(r > 10)[-1]]), 2)])
        else:
            out.append(["rocked", round(float(r[q >= 1.5].max()), 1)])
    return out


def rests(prog, rows, base):
    """[(largest and median mm off, deg the plate moves: rms about its mean and the most)] of the still stretches: G1, G2 from 1.5 s after an order, H from 3 s after a push."""
    t = rows[:, 0] - base
    if prog.test in ("G1", "G2"):
        marks = [(a + 1.5, (x, y)) for a, x, y in prog.targets]
        ends = [a for a, _, _ in prog.targets[1:]] + [prog.secs]
    elif prog.pushes:
        marks = [(a + 2.0, (0.0, 0.0)) for a, _, _ in prog.pushes]
        ends = [a for a, _, _ in prog.targets[1:]] + [prog.secs]
    else:
        return []
    out = []
    for (a, xy), b in zip(marks, ends):
        w = (t >= a) & (t < b)
        if w.sum() < 50:
            continue
        r = np.hypot(rows[w, 1] - xy[0], rows[w, 2] - xy[1])
        q = rows[w, 5:7] * (1 + B.k) / G / math.pi * 180
        d = q - q.mean(0)
        out.append([round(float(x), 3) for x in (r.max(), np.median(r), math.sqrt((d**2).sum(1).mean()), np.hypot(*d.T).max())])
    return out


def job(a):
    return fly(*a)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("laws"); ap.add_argument("tests"); ap.add_argument("seeds"); ap.add_argument("truths")
    ap.add_argument("-j", type=int, default=1); ap.add_argument("-o", default=None)
    ap.add_argument("--short", action="store_true"); ap.add_argument("--delay", type=float, default=0.0066)
    a = ap.parse_args()
    plan = Path(__file__).parent / "plan.json"  # a queued command's experiment as it is now, by its first words
    if plan.exists():
        for k, v in json.loads(plan.read_text()).get(a.laws, {}).items():
            setattr(a, k, v)
    lo, _, hi = a.seeds.partition("-")
    tests = [t for x in a.tests.split(",") for t in ([f"{x}{i}" for i in range(1, 7)] if len(x) == 1 else [x])]
    jobs = [(l, t, s, tr, a.delay) for l in a.laws.split(";") for tr in a.truths.split(",") for t in tests for s in range(int(lo), int(hi or lo) + 1)]
    out = open(a.o, "w") if a.o else None
    from multiprocessing import get_context
    res = []
    with get_context("spawn").Pool(a.j) as ex:
        for v in ex.imap(job, jobs, chunksize=4):
            v.pop("checks", None)
            v = {k: x for k, x in v.items() if k in ("test", "seed", "ok", "void", "fail", "truth", "law", "rest", "out_mm", "rail", "path", "pushes", "points")} | {
                "settle": [e.get("settle_s") for e in v.get("steps", {}).get("each", [])] if v["test"] in ("G1", "G2") else None}
            res.append(v)
            if out:
                out.write(json.dumps(v, default=float) + "\n"); out.flush()
    print(short(res) if a.short else table(res))


def missed(some):
    p = [q for v in some for q in v["points"]]
    if not p:
        return "-"
    of = lambda k: [x for n, x in p if n == k]
    return (f"points {len(of('ok'))}/{len(p)} ok; stuck {len(of('stuck'))} ({np.median(of('stuck') or [0]):.0f} to {max(of('stuck') or [0]):.0f} mm), late {len(of('late'))} ({np.median(of('late') or [0]):.1f} s), "
            f"rocked {len(of('rocked'))} ({np.median(of('rocked') or [0]):.0f} mm)")


def short(res):
    """One line a (truth, law)."""
    out = []
    for tr, law in dict.fromkeys((v["truth"], v["law"]) for v in res):
        some = [v for v in res if (v["truth"], v["law"]) == (tr, law)]
        good = [v for v in some if v["void"] is None]
        by = {}
        for v in good:
            by.setdefault(v["test"][0], []).append(v["ok"])
        R = np.array([r for v in some for r in v["rest"]] or [[np.nan] * 4])
        st = [x for v in some for x in (v["settle"] or [])]
        F = [v["path"]["rms_mm"] for v in some if v.get("path") and v["path"]["rms_mm"] is not None] or [np.nan]
        P = [q["back_s"] for v in some for q in v.get("pushes") or []]
        out.append((sum(v["ok"] for v in some), f"{tr:6} ok {sum(v['ok'] for v in some):3}/{len(good)} v{len(some) - len(good)} " + " ".join(f"{k}{sum(x)}/{len(x)}" for k, x in by.items())
            + f" rail {sum(bool(v.get('rail', {}).get('contacts')) for v in some):2} | rest {np.median(R[:, 1]):.1f}/{np.percentile(R[:, 1], 90):.1f}/{R[:, 1].max():.0f} >5 {100 * np.mean(R[:, 1] > 5):2.0f}% >10 {100 * np.mean(R[:, 1] > 10):2.0f}% plate {np.median(R[:, 2]):.2f}/{np.percentile(R[:, 2], 90):.2f}"
            + " | " + missed(some) + f" | F {np.median(F):.1f}/{max(F):.0f} | H away {sum(x is None for x in P)}/{len(P)} | {law}"))
    return "\n".join(x for _, x in out)


def table(res):
    """passed of runs a level, rails; then rest numbers"""
    lines = []
    keys = list(dict.fromkeys((v["truth"], v["law"]) for v in res))
    for tr, law in keys:
        some = [v for v in res if (v["truth"], v["law"]) == (tr, law)]
        cells, rails = [], 0
        for test in dict.fromkeys(v["test"] for v in some):
            x = [v for v in some if v["test"] == test]
            good = [v for v in x if v["void"] is None]
            rail = sum(bool(v.get("rail", {}).get("contacts")) for v in x)
            rails += rail
            cells.append(f"{test} {sum(v['ok'] for v in x)}/{len(good)}" + (f"v{len(x) - len(good)}" if len(good) < len(x) else "") + (f"r{rail}" if rail else ""))
        R = np.array([r for v in some for r in v["rest"]])
        st = [s for v in some for s in (v["settle"] or [])]
        ok = sorted(s for s in st if s is not None)
        F = [v["path"]["rms_mm"] for v in some if v.get("path") and v["path"]["rms_mm"] is not None]
        P = [q["back_s"] for v in some for q in v.get("pushes") or []]
        lines.append(f"{tr:7} {law}\n    " + "  ".join(cells) + f"  | rails {rails}")
        if any(v["points"] for v in some):
            lines.append("    " + missed(some))
        if len(R):
            q = lambda i: "/".join(f"{np.percentile(R[:, i], p):.2f}" for p in (50, 90, 100))
            lines.append(f"    rest mm (median of each: p50/p90/max) {q(1)}; worst of each {q(0)}; >5 mm {100 * np.mean(R[:, 1] > 5):.0f}% >10 mm {100 * np.mean(R[:, 1] > 10):.0f}%; plate rms deg {q(2)}, most {q(3)}")
        if st:
            lines.append(f"    G1/G2 settle s p50/p90 {np.median(ok) if ok else float('nan'):.2f}/{np.percentile(ok, 90) if ok else float('nan'):.2f}, never {sum(s is None for s in st)}/{len(st)}, later than 1.5: {sum(s is None or s > 1.5 for s in st)}")
        if F:
            lines.append(f"    F rms mm p50/max {np.median(F):.1f}/{max(F):.1f}")
        if P:
            b = [x for x in P if x is not None]
            lines.append(f"    H back s p50/p90 {np.median(b) if b else float('nan'):.2f}/{np.percentile(b, 90) if b else float('nan'):.2f}, never {sum(x is None for x in P)}/{len(P)}")
    return "\n".join(lines)


if __name__ == "__main__":
    main()
