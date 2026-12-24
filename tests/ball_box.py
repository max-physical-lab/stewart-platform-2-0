"""A ball on a plate under the law and its filter, with nothing else in between: the ball accelerates by the law's tilt, late by LATE as REAL's plate is,
by what is not told (a push, a lean, a hand), and against its motion by its rolling resistance. Used by tests/test_ball_push.py and
tests/test_ball_roll.py."""

import math
from collections import deque

import numpy as np

from control.balancer import Balancer
from control.estimator import BallKF
from core.angle import DEG

K = 0.55  # I/(m r²) of the bench's tennis ball
DT, FRAME, SEEN = 1 / 800, 6, 0.02  # s a host tick, ticks a frame, s until a frame arrives
LATE = 0.04  # s
OMEGA, RATE = 18.6, 6900.0  # rad/s, mm/s³: the shaper as REAL's crank bounds it near level (Balancer.bound)
ROLL = 113.0  # mm/s², the ball's rolling resistance (REAL, median of 7 tapes)


def _slowed(v, dv):
    n = math.hypot(*v)
    return v * (1 - dv / n) if n > dv else v * 0.0


def run(
    duration,
    load=lambda t: np.zeros(2),
    held=lambda t: False,
    hand=lambda t: None,
    start=(0.0, 0.0),
    targets=(),
    late=LATE,
    path=None,
    begins=0.0,
    roll=ROLL,
    answer=1.0,
    kf=None,
    noise=0.1,
):
    """The ball's path (n, 2), its bias (n, 2) and the tilt (n, 2) a tick, the ball at rest at `start`, told each target (s, (x, y)) in turn: the centre
    until the first; or told to follow `path` from `begins` s on. `held` at t: it stays where it is; `hand` at t: it goes at that velocity (mm/s) whatever
    the plate does. `answer`: how strongly it answers the tilt. `noise`: mm a frame is off, per axis. `kf`: the filter, to look into after."""
    kf, law = kf or BallKF(K), Balancer(K, (0.0, 0.0, 60.0), 19.5)
    law.shape(OMEGA, RATE)
    p, v, rng = np.array(start, float), np.zeros(2), np.random.default_rng(0)
    plate = deque([np.zeros(2)] * (1 + round(late / DT)), maxlen=1 + round(late / DT))
    frames, told, rows = deque(), deque(targets), []
    for i in range(round(duration / DT)):
        t = i * DT
        if path is not None and t >= begins:
            law.set_path(path, t)
            path = None
        kf.predict(t, plate[0], law.path is not None)  # (the host knows the plate's pose, late as it is)
        if i % FRAME == 0:
            frames.append((t, p + rng.normal(0, noise, 2)))
        while frames and frames[0][0] + SEEN <= t + 1e-9:
            kf.correct(*frames.popleft())
        if told and t >= told[0][0]:
            law.set_target(told.popleft()[1])
        law(t, kf.state())
        plate.append(law.a.copy())
        moved = np.zeros(2) if held(t) else hand(t)
        v = moved if moved is not None else _slowed(v + (plate[0] * answer + load(t)) * DT, roll * DT)
        p = p + v * DT
        rows.append((p, kf.state().get("bias", np.zeros(2)), law.a))
    return (np.array(c) for c in zip(*rows, strict=True))


def toward(deg):
    return np.array([math.cos(deg * DEG), math.sin(deg * DEG)])
