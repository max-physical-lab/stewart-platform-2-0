"""Events on the way of a ball whose resistance is learnt: a hand, a push, the rail, a camera gone, the path left; learning against not learning."""
from world import *

W = {"F4": 4, "F8": 8, "F14": 14, "F17": 17}
SPEC = {"off": OFF, "on": KFSpec()}


def after(r, t0, secs):
    w = (r["t"] >= t0) & (r["t"] < t0 + secs)
    return rms(r["off"][w])


def held(job):
    n, R, at, secs = job
    out = []
    for name, spec in SPEC.items():
        w = ladder(n)
        r = sim(16.0, w, BallKF(K, spec), R=R, hand=lambda t: "still" if at <= t < at + secs else None)
        h, a = (r["t"] >= at + 0.3) & (r["t"] < at + secs), (r["t"] >= at + secs) & (r["t"] < at + secs + 2)
        eff = np.hypot(*r["eff"].T)
        out.append((name, r["tilt"][h].max(), eff[h].max(), np.hypot(*r["v"][a].T).max(), r["far"][a].max(), int((r["hit"][a] > 20).sum()), after(r, at + secs, 4), r["roll"][h].max(), r["roll"][a].max()))
    return "held", job, out


def pushed(job):
    n, R, at, deg = job
    out = []
    for name, spec in SPEC.items():
        w = ladder(n)
        d = np.array([math.cos(math.radians(deg)), math.sin(math.radians(deg))])
        r = sim(16.0, w, BallKF(K, spec), R=R, load=lambda t: d * 3000.0 * (at <= t < at + 0.1))
        a = (r["t"] >= at) & (r["t"] < at + 3)
        eff = np.hypot(*r["eff"].T)
        out.append((name, r["tilt"][a].max(), eff[a].max(), np.hypot(*r["v"][a].T).max(), r["far"][a].max(), int((r["hit"][a] > 20).sum()), after(r, at + 1, 4), r["roll"][(r["t"] >= at - 0.5) & (r["t"] < at)].max(), r["roll"][a].max()))
    return "pushed", job, out


def railed(job):
    n, R, at, secs = job  # pressed against the rail from `at` on for `secs` s by a load that points outward from where the ball is
    out = []
    for name, spec in SPEC.items():
        w = ladder(n)
        r = sim(20.0, w, BallKF(K, spec), R=R, load=lambda t: 2500.0 * w.at(t)[0] / max(1.0, math.hypot(*w.at(t)[0])) * (at <= t < at + secs), mu=0.3)
        a = r["t"] >= at + secs
        eff = np.hypot(*r["eff"].T)
        out.append((name, r["tilt"][a].max(), eff[a].max(), np.hypot(*r["v"][a].T).max(), r["far"][a & (r["t"] > at + secs + 0.5)].max(), int((r["hit"][a] > 20).sum()), after(r, at + secs + 1, 4), r["roll"][(r["t"] >= at - 0.5) & (r["t"] < at)].max(), r["roll"][a].max()))
    return "railed", job, out


def carried(job):
    n, R, at, secs = job  # a hand takes the ball to and fro along the way it was, 60 mm each way, once a second
    out = []
    for name, spec in SPEC.items():
        w = ladder(n)
        p0 = w.at(at)[0]
        d = -p0 / max(1.0, math.hypot(*p0))
        r = sim(20.0, w, BallKF(K, spec), R=R, hand=lambda t: p0 + d * 60 * (1 - math.cos(2 * math.pi * (t - at))) if at <= t < at + secs else None)
        a = r["t"] >= at + secs
        eff = np.hypot(*r["eff"].T)
        out.append((name, r["tilt"][a].max(), eff[a].max(), np.hypot(*r["v"][a].T).max(), r["far"][a & (r["t"] < at + secs + 2)].max(), int((r["hit"][a] > 20).sum()), after(r, at + secs + 1, 4), r["roll"][(r["t"] >= at - 0.5) & (r["t"] < at)].max(), r["roll"][a].max()))
    return "carried", job, out


def blinded(job):
    n, R, at, secs = job
    out = []
    for name, spec in SPEC.items():
        w = ladder(n)
        r = sim(16.0, w, BallKF(K, spec), R=R, blind=lambda t: at <= t < at + secs)
        a = (r["t"] >= at) & (r["t"] < at + 3)
        eff = np.hypot(*r["eff"].T)
        out.append((name, r["tilt"][a].max(), eff[a].max(), np.hypot(*r["v"][a].T).max(), r["far"][a].max(), int((r["hit"][a] > 20).sum()), after(r, at, 2), r["roll"][(r["t"] >= at - 0.5) & (r["t"] < at)].max(), r["roll"][a].max()))
    return "blinded", job, out


def left(job):
    n, R, at, to = job
    out = []
    for name, spec in SPEC.items():
        w = ladder(n)
        r = sim(at + 3.0, w, BallKF(K, spec), R=R, orders=[(at, lambda law, kf, t: law.set_target(to))])
        i = round(at / DT)
        a = r["t"] >= at
        d = np.hypot(*(r["p"] - np.array(to)).T)
        du = np.hypot(*np.diff(r["u"], axis=0).T)
        db = np.hypot(*np.diff(r["bias"], axis=0).T)
        last = np.flatnonzero(a & (d > 10))
        out.append((name, r["tilt"][a].max(), du[i - 3 : i + 4].max(), db[i - 3 : i + 4].max(), r["far"][a].max(), int((r["hit"][a] > 20).sum()), d[a & (r["t"] > at + 0.6)].max(), (last[-1] * DT - at) if len(last) else 0.0, r["roll"][i - 5]))
    return "left", job, out


def call(job):
    return job[0](job[1])


HEAD = {"left": "tilt du db far hits d>0.6s settle10 roll", "": "tilt eff speed far hits rms roll_before roll_after"}

if __name__ == "__main__":
    kinds = sys.argv[1].split(",")
    jobs = []
    for n in (4, 8, 14):
        for R in (113.0, 300.0):
            for at in (8.0, 8.4, 8.9, 9.3):
                jobs += [(held, (n, R, at, 1.0)), (blinded, (n, R, at, 0.45))]
                jobs += [(pushed, (n, R, at, deg)) for deg in (0, 120, 240)]
                jobs += [(left, (n, R, at, to)) for to in ((0.0, 0.0),)]
            jobs += [(railed, (n, R, 8.0, s)) for s in (0.5, 2.0)] + [(carried, (n, R, 8.0, s)) for s in (1.0, 3.0)]
    jobs = sorted((j for j in jobs if j[0].__name__ in kinds), key=lambda j: kinds.index(j[0].__name__))
    last = None
    for kind, job, out in pool(call, jobs):
        if kind != last:
            say("##", kind, HEAD.get(kind, HEAD[""]))
            last = kind
        x, y = out[0][1:], out[1][1:]
        say(kind, job, "|", " ".join(f"{a:.0f}->{b:.0f}" for a, b in zip(x, y, strict=True)))
