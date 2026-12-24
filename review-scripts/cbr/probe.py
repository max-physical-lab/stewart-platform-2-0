"""What the rules of camera-beat (c0172b0c7) make of made-up streams and runs. PYTHONPATH=. python review-scripts/cbr/probe.py look|judge"""

import math
import sys
from types import SimpleNamespace

import numpy as np

from control.balltests import program
from host.base.balljudge import judge, said
from tests.test_balljudge import KICKED, along, ball, exposed, knocked, thrown
from vision import uvc


class Src:
    def __init__(self, t):
        self.t = iter(t)

    def read(self, _want):
        return SimpleNamespace(t_recv=float(next(self.t)))


def look() -> None:
    rng = np.random.default_rng(1)

    def share(make, n=4000):
        return sum(uvc.in_bunches(Src(make()), 120.0) for _ in range(n)) / n

    print("even streams, frame times 1 ms rms late on arrival: share called bunched")
    for hz in (120, 110, 100, 96, 90, 80, 60, 50, 45, 42, 40, 38, 30, 25):
        print(f"  {hz:>4} fps {share(lambda hz=hz: np.arange(60) / hz + np.abs(rng.normal(0, 1e-3, 60)), 500):.3f}")

    def beat(period, hole, late=0.0):
        def make():
            grid = np.arange(0, 1.2, 1 / 120)
            start = rng.uniform(0, period)
            into = (grid + start) % period
            t = np.where(into < hole, grid + hole - into + 6e-4 * (into * 120).round(), grid)  # what a hole held back comes at its end
            t = np.sort(t + np.abs(rng.normal(0, late, len(t))) if late else t)
            return t[rng.integers(0, 8):]
        return make

    print("beats, phase at random: share called bunched")
    for period, hole in ((0.064, 0.045), (0.064, 0.040), (0.064, 0.036), (0.064, 0.030), (0.072, 0.045), (0.080, 0.045), (0.096, 0.045), (0.128, 0.045)):
        print(f"  {hole * 1e3:.0f} ms every {period * 1e3:.0f} ms: {share(beat(period, hole)):.4f}, arrivals 3 ms rms late {share(beat(period, hole, 3e-3)):.4f}")
    print("a rest of 25 fps frames at the start (n gaps of 40 ms, then 120 fps): called bunched")
    for n in range(5):
        print(f"  {n}: {uvc.in_bunches(Src(np.concatenate([np.arange(n) * 0.04, n * 0.04 + np.arange(80) / 120])), 120.0)}")
    print("late frames at random (each hides the ones beside it: a hole of 30 to 60 ms), so many a second: share called bunched")
    for rate in (0.2, 0.5, 1, 2, 4, 8):
        def make(rate=rate):
            t = np.arange(0, 1.2, 1 / 120)
            for at in np.cumsum(rng.exponential(1 / rate, 40)):
                w = rng.uniform(0.03, 0.06)
                t = t[(t <= at) | (t >= at + w)]
            return t
        print(f"  {rate:>4}: {share(make):.4f}")


def verdict(name, v) -> None:
    print(f"  {name:<74} {'void' if v['void'] else 'FAIL' if 'fail' in v else 'pass'}: {said(v)[:150]}")


def judged() -> None:
    print("two failures, the camera gone in the first only (the second is the law's)")
    p = program("G2", 0)
    s = ball(p)
    for a in (7.9, 16.9):
        s[(s[:, 0] > a) & (s[:, 0] < a + 0.1), 1] += 12.0
    verdict("G2: points 3 and 6 not kept, no hole", judge(p, s, p.secs, camera=exposed()))
    verdict("G2: the same, a hole of 0.25 s at 6.1", judge(p, s, p.secs, camera=exposed((6.1, 6.35))))
    verdict("G2: only point 6 not kept, that hole", judge(p, np.where((s[:, :1] > 7.8) & (s[:, :1] < 8.1), ball(p), s), p.secs, camera=exposed((6.1, 6.35))))
    p = program("H4", 1)
    s, made = thrown(p, back=1.7)
    at = made[0][0]
    verdict("H4: no push came back in time, a hole after push 1", judge(p, s, p.secs, pushed=made, camera=exposed((at + 0.2, at + 0.45))))
    p = program(KICKED, 1)
    k = p.path.kicks[0]
    verdict(f"{KICKED}: no push came back in time, a hole after push 1", judge(p, knocked(p, back=1.8), p.secs, camera=exposed((k.at + 1.0, k.at + 1.3))))
    p = program("F4", 0)
    s = along(p, 0.0, 25.0)
    v = judge(p, s, p.secs, camera=exposed())
    far = v["path"]["at_s"]
    verdict("F4: 25 mm beside its path the whole run", v)
    verdict("F4: the same, a hole of 0.25 s before the farthest moment", judge(p, s, p.secs, camera=exposed((far - 0.4, far - 0.15))))
    print("two contacts, the camera gone before the first only")
    p = program("G3", 0)
    s = ball(p)
    for a in (5.0, 9.0, 17.0):
        s[(s[:, 0] > a) & (s[:, 0] < a + 0.5), 1:] = [125.0, 0.0]
    v = judge(p, s, p.secs, camera=exposed((4.6, 4.85)))
    verdict(f"G3: {v['rail']['contacts']} contacts, at 5, 9 and 17 s, a hole at 4.6", v)

    print("even streams slower than asked: the verdict on a failed run")
    p = program("G3", 0)
    s = ball(p)
    s[(s[:, 0] > 9.0) & (s[:, 0] < 9.5), 1:] = [125.0, 0.0]
    q = program("H4", 1)
    h, made = thrown(q, back=1.7)
    f = program("F4", 0)
    fs = along(f)
    fs[(fs[:, 0] > 12.0) & (fs[:, 0] < 12.2), 1:] *= 1 - 50 / 60.0
    for hz in (120, 110, 105, 100, 98, 97, 96, 95, 93, 90, 80):
        vs = [judge(p, s, 24.0, camera=exposed(hz=hz)), judge(q, h, 24.0, pushed=made, camera=exposed(hz=hz)), judge(f, fs, 24.0, camera=exposed(hz=hz))]
        print(f"  {hz:>4} fps: G {bool(vs[0]['void'])!s:<5} H {bool(vs[1]['void'])!s:<5} F {bool(vs[2]['void'])!s:<5} void")

    print("the last frames of a program, not yet there when its meter closes: frames lost at 24 s, and how many more a healthy half second may miss")
    s, made = thrown(q, back=1.0)
    last = made[-1][0]
    s[(s[:, 0] > 23.9), 1:] = [25.0, 0.0]  # (the last push alone is not kept to the end)
    t, fps = exposed()
    for lost in (0, 4, 6, 8, 10, 12, 14):
        v = judge(q, s, 24.0, pushed=made, camera=(t[t < 24.0 - lost / 120], fps))
        verdict(f"H4: {lost} frames lost", v)

    print("a hole of 0.15 s about an order whose point is then not kept (G2, the order at 6 s)")
    p = program("G2", 0)
    s = ball(p)
    s[(s[:, 0] > 7.9) & (s[:, 0] < 8.0), 1] += 12.0
    for a in (5.80, 5.86, 5.9, 5.94, 5.98, 6.0, 6.02):
        verdict(f"G2: hole {a:g} to {a + 0.15:g}", judge(p, s, p.secs, camera=exposed((a, a + 0.15))))
    print("one hole before a contact at 9 s: how long, how far before")
    p = program("G3", 0)
    s = ball(p)
    s[(s[:, 0] > 9.0) & (s[:, 0] < 9.5), 1:] = [125.0, 0.0]
    for w in (0.09, 0.1, 0.105, 0.11, 0.12, 0.15):
        print(f"  {w * 1e3:.0f} ms:", " ".join(f"{b:g}s{'V' if judge(p, s, p.secs, camera=exposed((9.0 - b - w, 9.0 - b)))['void'] else 'F'}" for b in (0.05, 0.3, 0.6, 1.0, 1.3, 1.45)))


if __name__ == "__main__":
    {"look": look, "judge": judged}[sys.argv[1]]()
    assert math.pi
