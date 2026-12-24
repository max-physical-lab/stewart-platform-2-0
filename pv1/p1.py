"""A told resistance that is wrong, every level of F: rms / most off the path, the most tilt, rail touches; none against told W with the ball's own R."""
from world import *
from control.balancer import ControlSpec, gains

LEV = list(range(1, 18))


def one(job):
    n, R, W = job
    w = ladder(n)
    r = sim(w.duration, w, Told(W), R=R)
    on = (r["t"] > 3) & (r["t"] < 21)
    return job, rms(r["off"][on]), r["off"].max(), r["far"].max(), int((r["hit"] > 20).sum()), r["tilt"].max(), rms(np.diff(r["a"][on], axis=0) / DT)


if __name__ == "__main__":
    K4 = gains(ControlSpec(), OMEGA)
    say("K", K4.round(4), "1+K2+K3", round(1 + K4[2] + K4[3], 3), "mm per mm/s2", round((1 + K4[2] + K4[3]) / K4[0], 4), "cap", round(Law(K, (0, 0, 60.0), CONE).a_cap))
    jobs = [(n, R, W) for n in LEV for R in (0.0, 113.0) for W in (0.0, 113.0, 400.0)]
    got = {}
    for job, *m in pool(one, jobs):
        got[job] = m
    for n in LEV:
        for R in (0.0, 113.0):
            say(f"F{n:<2d} R {R:3.0f} | " + " | ".join(f"told {W:3.0f}: rms {got[n, R, W][0]:5.1f} max {got[n, R, W][1]:5.1f} far {got[n, R, W][2]:5.1f} hits {got[n, R, W][3]} tilt {got[n, R, W][4]:4.0f} rate {got[n, R, W][5]:5.0f}" for W in (0.0, 113.0, 400.0)))
