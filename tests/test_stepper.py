"""balance/stepper.py (the plant step in numba) against Plant.step (Python):
the same commands, bit for bit — qpos, qvel, α, the load — through moves,
a released drive (passive torque), a platform wrench, a ball with drag and a
push, on lumped and clocked drives; the drives' ceiling the dq motor's at
the machine's 24 V (its tables) and the bench's fitted P/|ω| (vdc=None)."""

import numpy as np
import pytest

from balance import plant as P
from balance.plant import Plant

pytestmark = pytest.mark.usefixtures("single_rate")  # the Python plant's bits (tests/conftest.py)


def _pair(clocks, vdc=P.MACHINE_VDC):
    ref, fast = Plant("golf", clocks=clocks, fast=False, vdc=vdc), Plant("golf", clocks=clocks, vdc=vdc)
    for p in (ref, fast):
        p.place_ball((12.0, -7.0), 0.5, (40.0, 0.0, 0.0))
    return ref, fast


def _bits(a, b) -> bool:
    return np.array_equal(np.asarray(a).view(np.int64), np.asarray(b).view(np.int64))


@pytest.mark.parametrize("clocked,vdc", [(False, P.MACHINE_VDC), (True, P.MACHINE_VDC), (False, None)])
def test_stepper_matches_plant_step(clocked, vdc, monkeypatch):
    monkeypatch.setattr(P, "FRICTION", 2e-3)  # placeholders 0: nonzero, so the passive torque counts (read at Plant())
    monkeypatch.setattr(P, "DETENT", 1e-3)
    clocks = [(0.995e-3 * (1 + 0.003 * i), 0.15e-3 * i) for i in range(6)] if clocked else None
    ref, fast = _pair(clocks, vdc)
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
        fast.run(fast.s + n)
        s += n
        chunks += 1
        for name in ("qpos", "qvel", "ctrl", "qfrc_applied", "xfrc_applied"):
            assert _bits(getattr(ref.d, name), getattr(fast.d, name)), (s, name)
        assert _bits(ref.alpha, fast.alpha) and _bits(ref.load, fast.load), s
        assert ref.s == fast.s
    assert not ref.drives[2].enabled and abs(ref.d.qvel[ref.a_dof[2]]) > 0  # released and moving


@pytest.mark.parametrize("clocked", [False, True])
def test_stepper_matches_plant_step_through_every_frame_and_callback(clocked):
    """Frames of every kind between batches of steps: the kernel hands their callbacks back
    mid-batch (the plant's clock then that step's), resumes, and stays bit for bit."""
    clocks = [(0.995e-3 * (1 + 0.003 * i), 0.15e-3 * i) for i in range(6)] if clocked else None
    ref, fast = Plant("golf", clocks=clocks, fast=False), Plant("golf", clocks=clocks)
    logs, rngs = ([], []), (np.random.default_rng(7), np.random.default_rng(7))
    tripped = False  # some drive's stall protection ran (the 24 V drives follow closer: a 0.1 rad window)
    while ref.s < 4000:
        for p, log, g in zip((ref, fast), logs, rngs):
            if g.random() < 0.5:
                p.f5(g.normal(0, 0.5, 6), 3000, int(g.choice([0, 100])))
            dv, kind, t = p.drives[int(g.integers(6))], int(g.integers(7)), p.t
            if kind == 0:
                dv.f3(t, bool(g.integers(2)))
            elif kind == 1:
                dv.f7(t)
            elif kind == 2:
                dv.zero(t)
            elif kind == 3:
                dv.request(t, lambda ts, dv=dv, log=log, p=p: log.append((ts, p.t, dv.read_pos(), dv.read_err())))
            elif kind == 4:
                dv.set_stall(t, 0.1, 0.005, lambda tr, log=log, p=p: log.append(("stall", tr, p.t)))
            elif kind == 5:
                dv.set_silence(t, 5e-3, lambda tr, log=log, p=p: log.append(("silence", tr, p.t)))
            else:
                dv.clear(t)
        n = int(rngs[0].integers(1, 30))
        rngs[1].integers(1, 30)
        for _ in range(n):
            ref.step()
        while fast.s < ref.s:
            fast.run(ref.s)
        for name in ("qpos", "qvel", "ctrl", "qfrc_applied", "xfrc_applied"):
            assert _bits(getattr(ref.d, name), getattr(fast.d, name)), (ref.s, name)
        assert _bits(ref.alpha, fast.alpha) and _bits(ref.load, fast.load) and logs[0] == logs[1], ref.s
        tripped = tripped or any(dv.tripped for dv in ref.drives)
    assert tripped and len(logs[0]) >= 50
