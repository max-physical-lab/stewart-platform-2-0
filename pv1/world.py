"""Review probe (throwaway): a point ball under the shipped Balancer and BallKF, with what tests/ball_box.py leaves out: a rail, a hand, a resistance that
changes, a plate whose lateness or gain the filter has wrong, a blind camera, a frame turned against the plate."""

import math
import sys
from collections import deque

import numpy as np

from control.balancer import Balancer
from control.balltests import program
from control.estimator import BallKF, KFSpec, resistance

K = 0.55
DT, FRAME, SEEN = 1 / 800, 6, 0.02
OMEGA, RATE, CONE = 18.6, 6900.0, 21.0
RAIL, LAG = 120.0, 0.015
OFF = KFSpec(roll_max=0.0)


class Law(Balancer):
    u = np.zeros(2)

    def _want(self, t, est):
        self.u = super()._want(t, est)
        return self.u


class Told(BallKF):
    """Told a resistance it never learns."""

    def __init__(self, roll, spec=KFSpec()):
        super().__init__(K, spec)
        self.roll = float(roll)

    def _learn_roll(self, x, dt):
        pass


def sim(T, path, kf=None, R=113.0, stick=0.0, gain=1.0, late=LAG, err=0.0, lawlag=LAG, lean=(0.0, 0.0), load=None, hand=None, rail=RAIL, e=0.5, mu=0.3, noise=0.1,
        orders=(), blind=None, turn=0.0, seed=0, start=(0.0, 0.0), omega=OMEGA, rate=RATE):
    """`late` s the plate is behind the command; `err` s it is later than the filter reckons (<0: earlier); `gain`: its true acceleration over the model's; R: mm/s² or
    f(t, p, v); `stick`: mm/s² that holds a ball at rest beyond R; hand(t) -> None or the (x, y) it holds the ball at; `turn`: rad the plate's axes are turned against the camera's."""
    kf, law, rng = kf or BallKF(K), Law(K, (0.0, 0.0, 60.0), CONE, lag=lawlag), np.random.default_rng(seed)
    law.shape(omega, rate)
    if path is not None:
        law.set_path(path, 0.0)
    n_true, n_bel = round(late / DT), round((late - err) / DT)
    past = deque([np.zeros(2)] * (2 + max(n_true, n_bel)), maxlen=2 + max(n_true, n_bel))
    p, v, frames, due = np.array(start, float), np.zeros(2), deque(), deque(sorted(orders, key=lambda x: x[0]))
    c, s = math.cos(turn), math.sin(turn)
    lean = lean if callable(lean) else np.asarray(lean, float)
    out = {k: [] for k in ("p", "v", "a", "u", "told", "roll", "bias", "res", "eff", "hit", "vel")}
    for i in range(round(T / DT)):
        t = i * DT
        kf.predict(t, past[-1 - n_bel], law.path is not None)
        if i % FRAME == 0 and not (blind and blind(t)):
            frames.append((t, p + rng.normal(0, noise, 2)))
        while frames and frames[0][0] + SEEN <= t + 1e-9:
            kf.correct(*frames.popleft())
        while due and t >= due[0][0]:
            due.popleft()[1](law, kf, t)
        st = kf.state()
        law(t, st)
        past.append(law.a.copy())
        a = past[-1 - n_true] * gain
        a = np.array([c * a[0] - s * a[1], s * a[0] + c * a[1]]) + (lean if not callable(lean) else lean(t))
        if load is not None:
            a = a + load(t)
        r = R(t, p, v) if callable(R) else R
        at, hit = (hand(t) if hand else None), 0.0
        if at is not None:
            at = p if isinstance(at, str) else np.asarray(at, float)
            v, p = (at - p) / DT, np.array(at, float)
        else:
            speed = math.hypot(*v)
            if speed < 1.0 and math.hypot(*a) < max(r, stick):
                v = np.zeros(2)
            else:
                v = v + a * DT
                n = math.hypot(*v)
                v = v * max(0.0, 1 - r * DT / n) if n > 0 else v
            far = math.hypot(*p)
            if far >= rail:
                out_ = p / far
                vn, tan = float(v @ out_), v - (v @ out_) * out_
                if vn > 0:
                    hit = vn
                    back = e * vn if vn > 20 else 0.0
                    drag, tn = mu * (vn + back), math.hypot(*tan)
                    tan = tan * max(0.0, 1 - drag / tn) if tn > 0 else tan
                    v, p = tan - back * out_, out_ * rail
            p = p + v * DT
        rd = law.path.at(t - law.way_t0)[1] if law.path is not None else np.zeros(2)
        b = kf.x[:, 2].copy() if kf.x is not None else np.zeros(2)
        for k, x in (("p", p), ("v", v), ("a", law.a), ("u", law.u), ("told", kf.told), ("roll", kf.roll), ("bias", st.get("bias", np.zeros(2))), ("res", b),
                     ("eff", b + resistance(rd, kf.told)), ("hit", hit), ("vel", st.get("vel", np.zeros(2)))):
            out[k].append(np.array(x, float))
    r = {k: np.array(x) for k, x in out.items()}
    r["t"] = np.arange(len(r["p"])) * DT
    r["kf"], r["law"] = kf, law
    if path is not None:
        r["off"] = np.hypot(*(r["p"] - path.at(r["t"])[0]).T)
    r["far"], r["tilt"] = np.hypot(*r["p"].T), np.hypot(*r["a"].T)
    return r


def ladder(n, seed=0):
    return program(f"F{n}", seed).path


def rms(x):
    return float(np.sqrt(np.mean(np.square(x))))


def pool(f, jobs, n=4):
    from concurrent.futures import ProcessPoolExecutor

    with ProcessPoolExecutor(n) as ex:
        yield from ex.map(f, jobs)


def say(*a):
    print(*a, flush=True)
    sys.stdout.flush()
