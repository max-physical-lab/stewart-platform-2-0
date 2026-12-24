"""The estimate itself: does it drift, what else reads as resistance, how it forgets, what a restart leaves, gaps and no numbers."""
from world import *
from control.reference import path


def long(lean, lap, size, R, noise=0.1, err=0.0, gain=1.0, turn=0.0, T=60.0, seed=0, spec=KFSpec(), **kw):
    w = path("circle", size, lap, 3.0, T)
    r = sim(T, w, BallKF(K, spec), R=R, lean=lean, noise=noise, err=err, gain=gain, turn=turn, seed=seed, **kw)
    return w, r


def drift(job):
    lean, lap, size, R, noise = job
    w, r = long((lean, 0.0), lap, size, R, noise)
    at = [r["roll"][round(t / DT)] for t in (6, 10, 20, 40, 56)]
    on = (r["t"] > 10) & (r["t"] < 57)
    n = round(lap / DT)
    c = np.convolve(r["res"][on][:, 0], np.ones(n) / n, "valid")
    return f"drift lean {lean:3.0f} v {2 * math.pi * size / lap:3.0f} R {R:3.0f} noise {noise}: roll at 6,10,20,40,56 s {np.round(at)} | in 10-57 s {r['roll'][on].min():.0f}..{r['roll'][on].max():.0f} | the lean in b, a lap's mean {c.min():.0f}..{c.max():.0f} | rms {rms(r['off'][on]):.1f}"


def phantom(job):
    lap, size, R, gain, err, turn = job
    w, r = long((0.0, 0.0), lap, size, R, gain=gain, err=err, turn=turn, T=24.0)
    _, o = long((0.0, 0.0), lap, size, R, gain=gain, err=err, turn=turn, T=24.0, spec=OFF)
    on = (r["t"] > 8) & (r["t"] < 20)
    return f"reads-as v {2 * math.pi * size / lap:3.0f} a {4 * math.pi**2 * size / lap**2:4.0f} R {R:3.0f} gain {gain:.2f} err {1e3 * err:4.0f} ms turn {math.degrees(turn):4.1f}: learnt {np.median(r['roll'][on]):4.0f} | rms off {rms(o['off'][on]):5.1f} on {rms(r['off'][on]):5.1f} max off {o['off'][on].max():5.1f} on {r['off'][on].max():5.1f}"


def changed(job):
    R0, R1, lap, size = job
    out = []
    for spec in (OFF, KFSpec()):
        w = path("circle", size, lap, 3.0, 40.0)
        r = sim(34.0, w, BallKF(K, spec), R=lambda t, p, v: R0 if t < 14 else R1)
        out.append([rms(r["off"][(r["t"] >= a) & (r["t"] < a + 2)]) for a in (11, 14, 16, 18, 22, 28)] + [r["roll"][round(a / DT) - 1] for a in (14, 16, 18, 20, 24, 30)])
    return f"changed {R0:.0f}->{R1:.0f} at 14 s, v {2 * math.pi * size / lap:.0f}: rms in 2 s from 11,14,16,18,22,28 off {np.round(out[0][:6], 1)} on {np.round(out[1][:6], 1)} roll at 14,16,18,20,24,30 {np.round(out[1][6:])}"


def patchy(job):
    R0, R1, n = job
    out = []
    for spec in (OFF, KFSpec()):
        w = ladder(n)
        r = sim(w.duration, w, BallKF(K, spec), R=lambda t, p, v: R0 if p[0] < 0 else R1)
        on = (r["t"] > 3) & (r["t"] < 21)
        out.append((rms(r["off"][on]), r["off"].max(), np.median(r["roll"][on])))
    return f"patchy F{n} {R0:.0f}|{R1:.0f}: rms {out[0][0]:.1f} -> {out[1][0]:.1f} max {out[0][1]:.1f} -> {out[1][1]:.1f} roll {out[1][2]:.0f}"


def sticky(job):
    R, stick, n = job
    out = []
    for spec in (OFF, KFSpec()):
        w = ladder(n)
        r = sim(w.duration, w, BallKF(K, spec), R=R, stick=stick)
        on = (r["t"] > 3) & (r["t"] < 21)
        out.append((rms(r["off"][on]), r["off"].max(), r["tilt"].max(), rms(np.diff(r["a"][on], axis=0) / DT), np.median(r["roll"][on])))
    return f"sticky F{n} R {R:.0f} breakaway {stick:.0f}: rms {out[0][0]:.1f} -> {out[1][0]:.1f} max {out[0][1]:.1f} -> {out[1][1]:.1f} tilt {out[0][2]:.0f} -> {out[1][2]:.0f} rate {out[0][3]:.0f} -> {out[1][3]:.0f} roll {out[1][4]:.0f}"


def leantime(job):
    n, step = job
    out = []
    for spec in (OFF, KFSpec()):
        w = ladder(n)
        r = sim(w.duration, w, BallKF(K, spec), R=113.0, lean=lambda t: np.array([step, 0.0]) * (t >= 10))
        a = (r["t"] >= 10) & (r["t"] < 14)
        out.append((rms(r["off"][a]), r["off"][a].max(), r["roll"][a].min(), r["roll"][a].max()))
    return f"lean steps by {step} at 10 s F{n}: rms {out[0][0]:.1f} -> {out[1][0]:.1f} max {out[0][1]:.1f} -> {out[1][1]:.1f} roll {out[1][2]:.0f}..{out[1][3]:.0f}"


def call(job):
    return job[0](job[1])


def alone():
    # what a restart leaves of the ball before
    for on in (False, True):
        kf = Told(400.0)
        p, v = np.zeros(2), np.array([400.0, 0.0])
        for i in range(round(0.4 / DT)):
            t = i * DT
            if i % FRAME == 0:
                kf.correct(t, p) if i else (kf.predict(t, np.zeros(2), on), kf.correct(t, p))
            kf.predict(t + DT, np.array([400.0, 0.0]) if on else np.zeros(2), on)
            p = p + v * DT
        t = kf.t
        kf.restart()
        say("restart, then told", kf.told, "roll", kf.roll, "| inputs kept", np.round(np.array([a for *_, a in kf.hist])[-3:, 0], 1), "(the plate's own:", 400.0 if on else 0.0, ")")
        kf.roll = 0.0
        kf.correct(t - 0.03, np.array([20.0, 0.0]))
        say("  the new ball, seen at rest 30 ms ago, has the speed", np.round(kf.x[:, 1], 1), "; by the plate's own tilt it would be", (400.0 if on else 0.0) * 0.03)
    # a gap and what is no number
    kf = BallKF(K)
    kf.predict(0.0, np.zeros(2), True)
    kf.correct(0.0, np.zeros(2))
    kf.predict(0.01, np.array([1e4, 0.0]), True)
    kf.predict(3.0, np.zeros(2), True)
    say("gap of 3 s: roll", kf.roll, "x", kf.x.tolist())
    kf = BallKF(K)
    kf.predict(0.0, np.zeros(2), True)
    kf.correct(0.0, np.zeros(2))
    kf.predict(0.1, np.array([5e3, 0.0]), True)
    kf.predict(0.11, np.array([math.nan, 0.0]), True)
    for i in range(3):
        kf.predict(0.12 + i / 100, np.zeros(2), True)
        kf.correct(0.12 + i / 100, np.zeros(2))
    say("an input that is no number: roll", kf.roll, "told", kf.told, "x", kf.x.tolist())


if __name__ == "__main__":
    alone()
    jobs = [(drift, j) for j in ((0.0, 4.0, 60.0, 113.0, 0.1), (200.0, 4.0, 60.0, 113.0, 0.1), (200.0, 4.0, 60.0, 0.0, 0.1), (200.0, 6.3, 60.0, 113.0, 0.1), (200.0, 6.3, 60.0, 113.0, 1.0), (200.0, 1.5, 100.0, 113.0, 0.1), (200.0, 1.5, 100.0, 300.0, 1.0), (0.0, 1.5, 100.0, 20.0, 2.0))]
    jobs += [(phantom, (lap, size, R, g, e, tu)) for lap, size in ((4.0, 60.0), (1.9, 90.0), (1.35, 100.0)) for R in (20.0, 113.0) for g, e, tu in ((1, 0, 0), (0.73, 0, 0), (1.107, 0, 0), (1, 0.015, 0), (1, -0.015, 0), (1, 0, 0.035), (1, 0, -0.035), (0.73, -0.012, 0.035))]
    jobs += [(changed, j) for j in ((300.0, 0.0, 2.5, 80.0), (0.0, 300.0, 2.5, 80.0), (400.0, 20.0, 1.7, 100.0), (400.0, 113.0, 4.0, 60.0))]
    jobs += [(patchy, j) for j in ((0.0, 300.0, 4), (0.0, 300.0, 8), (50.0, 200.0, 13))]
    jobs += [(sticky, j) for j in ((113.0, 430.0, 1), (113.0, 430.0, 10), (113.0, 430.0, 11), (260.0, 440.0, 10), (260.0, 440.0, 2), (440.0, 730.0, 4), (440.0, 730.0, 10))]
    jobs += [(leantime, j) for j in ((4, 200.0), (8, 200.0), (14, -200.0))]
    kinds = sys.argv[1].split(",") if len(sys.argv) > 1 else None
    for x in pool(call, [j for j in jobs if kinds is None or j[0].__name__ in kinds]):
        say(x)
