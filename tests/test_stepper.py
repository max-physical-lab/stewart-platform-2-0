"""balance/stepper.py (the plant step in numba) against Plant.step (Python):
the same commands, bit for bit — qpos, qvel, α, the load — through moves,
a released drive (passive torque), a platform wrench, a ball with drag and a
push, on lumped and clocked drives."""

import numpy as np
import pytest

from balance import plant as P
from balance.bank import DriveBank
from balance.plant import Plant
from balance.stepper import Stepper


def _pair(clocks):
    ref, fast = Plant("golf", clocks=clocks), Plant("golf", clocks=clocks)
    for p in (ref, fast):
        if p.riders:  # posed from Python each step: not the kernel's (they go with the native gimbals)
            p.riders.n = 0
        p.place_ball((12.0, -7.0), 0.5, (40.0, 0.0, 0.0))
    bank = DriveBank(fast.servo_p, None, np.zeros(fast.n), clocks, n=fast.n)
    for v in bank.views:
        v.enabled = True
    fast.drives = bank.views
    return ref, fast, Stepper(fast, bank, (P.DETENT, P.DETENTS, P.FRICTION, P.OMEGA_C))


def _bits(a, b) -> bool:
    return np.array_equal(np.asarray(a).view(np.int64), np.asarray(b).view(np.int64))


@pytest.mark.parametrize("clocked", [False, True])
def test_stepper_matches_plant_step(clocked, monkeypatch):
    monkeypatch.setattr(P, "FRICTION", 2e-3)  # a placeholder 0: nonzero, so the passive torque counts
    monkeypatch.setattr(P, "DETENT", 1e-3)
    clocks = [(0.995e-3 * (1 + 0.003 * i), 0.15e-3 * i) for i in range(6)] if clocked else None
    ref, fast, st = _pair(clocks)
    rng = np.random.default_rng(4)
    s, chunks = 0, 0
    while s < 6000:
        if s % 13 == 0:  # an F5 to every drive (lumped: at once; clocked: as if off a bus)
            x = rng.normal(0, 0.4, 6)
            ref.f5(x, 3000, 0)
            fast.f5(x, 3000, 0)
        if s >= 2000 and ref.drives[2].enabled:  # leg 2 released: back-driven against its detent and friction
            for p in (ref, fast):
                p.drives[2].enabled = False
        if s >= 3000 and not ref.wrench.any():
            for p in (ref, fast):
                p.wrench[:] = [0.0, 1.5, -3.0, 0.05, 0.0, 0.02]
                p.push[:] = [0.01, 0.0, 0.0]
        n = int(rng.integers(1, 9))  # steps at once, up to the next command
        n = min(n, 13 - s % 13)
        for _ in range(n):
            ref.step()
        fast.s = st.run(fast.s, fast.s + n)
        s += n
        chunks += 1
        for name in ("qpos", "qvel", "ctrl", "qfrc_applied", "xfrc_applied"):
            assert _bits(getattr(ref.d, name), getattr(fast.d, name)), (s, name)
        assert _bits(ref.alpha, fast.alpha) and _bits(ref.load, fast.load), s
        assert ref.s == fast.s
    assert not ref.drives[2].enabled and abs(ref.d.qvel[ref.a_dof[2]]) > 0  # released and moving
