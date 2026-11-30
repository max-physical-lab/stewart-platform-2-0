"""The crank's acceleration against the cap (X68), at the host tick: a certification refuses a path past it (realscripts, realtwin) and the
runtime guard (realrun's AccelGuard) stops a commanded crank past it. The rig is the assets' (balance/plant.py ASSETS)."""

import json

import numpy as np
import pytest

from balance.kin import CrankIK
from balance.plant import ASSETS
from host import accel_check, realscripts
from host.accel_bound import A_LIM
from host.rate import RATE
from ident.calibrate import HOME


def _rig() -> dict:
    return json.loads((ASSETS / "rig.json").read_text())


def _ticks(script, home, rate: float) -> list:
    """Every host tick's pose of `script` about `home` (no dedup: an acceleration is a difference of neighbours)."""
    return [np.asarray(home, float) + script.trajectory(i / rate) for i in range(int(script.duration * rate) + 1)]


def _ik() -> CrankIK:
    return CrankIK(_rig())


def test_excite_at_scale_one_is_refused_past_the_cap_and_the_message_names_time_and_leg():
    poses = _ticks(realscripts.excite(1.0, 6.0, 1.0), HOME, RATE)
    th = accel_check.crank_path(_ik(), poses, RATE)
    acc, k, leg = accel_check.peak_accel(th, 1 / RATE)
    assert not accel_check.within(acc)
    assert A_LIM == 5000.0
    with pytest.raises(ValueError, match=rf"{acc:,.0f} deg/s² at t = {k / RATE:.4f} s \(leg {leg}\) > 5,000") as e:
        accel_check.check_poses(_rig(), poses, RATE, "excite")
    assert "refused, not smoothed (X68)" in str(e.value)


def test_excite_at_the_default_scale_is_inside_the_cap():
    poses = _ticks(realscripts.excite(**realscripts.DEFAULTS), HOME, RATE)
    th = accel_check.crank_path(_ik(), poses, RATE)
    acc, _, _ = accel_check.peak_accel(th, 1 / RATE)
    assert accel_check.within(acc), acc
    accel_check.check_poses(_rig(), poses, RATE, "excite")  # no raise


def test_a_gentle_cosine_passes():
    t = np.arange(0.0, 2.0 + 0.5 / RATE, 1 / RATE)  # one period of a 0.5 Hz heave, 20 mm, from rest at both ends
    poses = [np.asarray(HOME, float) + np.array([0, 0, 10 * (1 - np.cos(2 * np.pi * 0.5 * x)), 0, 0, 0]) for x in t]
    accel_check.check_poses(_rig(), poses, RATE, "cosine")  # no raise


def test_the_runtime_guard_passes_a_smooth_path_and_stops_a_velocity_step():
    g = accel_check.AccelGuard()
    for i in range(3000):  # a 2° sine at 1 Hz on every leg (about 80 deg/s²): no tick past the cap
        t = i / RATE
        g.push(t, np.radians(np.full(6, 2 * np.sin(2 * np.pi * t))))
    g.reset()
    q = 0.0
    with pytest.raises(RuntimeError, match=r"commanded crank accelerates .* deg/s² \(leg 0, t = 0\.0\d+ s\) > 5,000 deg/s²"):
        for i in range(10):  # still for 5 ticks, then 10°/s: a velocity step of 8,000 deg/s² over one tick (1.25 ms)
            if i >= 5:
                q += np.radians(10.0) / RATE
            g.push(i / RATE, np.full(6, q))


def test_a_late_tick_is_not_read_as_acceleration():
    """11-30: 4,000 deg/s² sampled at the ticks with one tick a period late (dt 2/RATE then 1/RATE): the second divided difference reads
    4,000 (the time between the two velocities is (dt + dt_prev)/2); Δv/dt alone read it 1.5× (6,000: past the cap, the host stopped)."""
    g, acc = accel_check.AccelGuard(), 4000.0
    times = [i / RATE for i in range(10)] + [11 / RATE + i / RATE for i in range(10)]  # tick 10 never came
    for t in times:
        g.push(t, np.radians(np.full(6, 0.5 * acc * t * t)))


def test_the_guard_needs_two_ticks_for_a_reference_then_checks():
    g = accel_check.AccelGuard()
    g.push(0.0, np.zeros(6))
    g.push(1 / RATE, np.radians(np.full(6, 50.0)) / 1000)  # the reference is the first velocity: never a stop on it
    assert g.n == 2


class _Hold:
    """A host that holds 0 rad, then lets go (a release or a stop) and sends the reads, 0.05° off: the bench's 2026-11-30 release."""

    def __init__(self, rebase: bool):
        self.rebase, self.rebased, self.n = rebase, 0, 0

    def tick(self, t, st):
        self.n += 1
        if self.n == 6:
            self.rebased += self.rebase
        return np.zeros(6) if self.n < 6 else np.radians(np.full(6, 0.05))


def _run(host) -> None:
    from types import SimpleNamespace

    from host.realrun import RealRunner

    st = SimpleNamespace(state="on", q=np.zeros(6))
    m = SimpleNamespace(status=lambda: st, send=lambda q, t: None)
    r = RealRunner(host, m, SimpleNamespace(now=lambda: 0.0))  # pyright: ignore[reportArgumentType]
    for i in range(12):
        r._tick(i / RATE)  # pyright: ignore[reportPrivateUsage]


def test_a_host_that_lets_go_sends_the_reads_without_tripping_the_guard():
    with pytest.raises(RuntimeError, match="commanded crank accelerates"):  # the step itself is 32,000 deg/s² at the tick
        _run(_Hold(rebase=False))
    _run(_Hold(rebase=True))  # rebased: the guard's reference starts again from the reads (the jump check bounds the step)
