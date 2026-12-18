"""The crank's acceleration against the cap, at the host tick: a certification refuses a path past it (host/served/realscripts.py, realtwin) and the
runtime guard (realrun's AccelGuard) stops a commanded crank past it. The rig is the assets' (plant/plant.py ASSETS)."""

import numpy as np
import pytest

from kin.crank import CrankIK
from host.routines.generators import excite
from host.rules.scriptmath import Script
from host.safety import accel
from host.safety.accel import A_LIM
from host.base.rate import HOST_HZ
from host.cal.calibrate import HOME
from tests.built import fresh_rig


def _ticks(script, home, rate: float) -> list:
    """Every host tick's pose of `script` about `home` (no dedup: an acceleration is a difference of neighbours)."""
    return [np.asarray(home, float) + script.trajectory(i / rate) for i in range(int(script.duration * rate) + 1)]


AMP = 0.25  # the dry-run multiplier the bring-up recorders run the excite multisine at (host/calrun/calrecord.py)


def _excite(amp: float) -> Script:
    s = excite.build({"secs": 6.0, "taper": 1.0, "scale": 1.0})
    return Script(s.label, lambda t: amp * s.trajectory(t), s.duration)


def _ik() -> CrankIK:
    return CrankIK(fresh_rig())


def test_excite_past_the_full_stream_is_refused_and_the_message_names_time_and_leg():
    # the full stream (scale 1) is inside the cap (#1293): 1.5 times it is past
    poses = _ticks(_excite(1.5), HOME, HOST_HZ)
    th = accel.crank_path(_ik(), poses, HOST_HZ)
    acc, k, leg = accel.peak_accel(th, 1 / HOST_HZ)
    assert not accel.plannable(acc)
    assert A_LIM == 5000.0
    with pytest.raises(
        ValueError, match=rf"{acc:,.0f} deg/s² at t = {k / HOST_HZ:.4f} s \(leg {leg}\) > {accel.A_PLAN:,.0f}"
    ) as e:
        accel.check_poses(fresh_rig(), poses, HOST_HZ, "excite")
    assert "refused, not smoothed" in str(e.value)


def test_excite_at_the_default_scale_is_inside_the_cap():
    poses = _ticks(_excite(AMP), HOME, HOST_HZ)
    th = accel.crank_path(_ik(), poses, HOST_HZ)
    acc, _, _ = accel.peak_accel(th, 1 / HOST_HZ)
    assert accel.plannable(acc), acc
    accel.check_poses(fresh_rig(), poses, HOST_HZ, "excite")  # no raise


def test_a_gentle_cosine_passes():
    t = np.arange(0.0, 2.0 + 0.5 / HOST_HZ, 1 / HOST_HZ)  # one period of a 0.5 Hz heave, 20 mm, from rest at both ends
    poses = [np.asarray(HOME, float) + np.array([0, 0, 10 * (1 - np.cos(2 * np.pi * 0.5 * x)), 0, 0, 0]) for x in t]
    accel.check_poses(fresh_rig(), poses, HOST_HZ, "cosine")  # no raise


def test_the_runtime_guard_passes_a_smooth_path_and_stops_a_velocity_step():
    g = accel.AccelGuard()
    for i in range(3000):  # a 2° sine at 1 Hz on every leg (about 80 deg/s²): no tick past the cap
        t = i / HOST_HZ
        g.push(t, np.radians(np.full(6, 2 * np.sin(2 * np.pi * t))))
    g.reset()
    q = 0.0
    with pytest.raises(
        RuntimeError, match=r"commanded crank accelerates .* deg/s² \(leg 0, t = 0\.0\d+ s\) > 5,000 deg/s²"
    ):
        for i in range(10):  # still for 5 ticks, then 10°/s: a velocity step of 8,000 deg/s² over one tick (1.25 ms)
            if i >= 5:
                q += np.radians(10.0) / HOST_HZ
            g.push(i / HOST_HZ, np.full(6, q))


def test_a_late_tick_is_not_read_as_acceleration():
    """11-30: 4,000 deg/s² sampled at the ticks with one tick a period late (dt 2/HOST_HZ then 1/HOST_HZ): the second divided difference reads
    4,000 (the time between the two velocities is (dt + dt_prev)/2); Δv/dt alone read it 1.5× (6,000: past the cap, the host stopped)."""
    g, acc = accel.AccelGuard(), 4000.0
    times = [i / HOST_HZ for i in range(10)] + [11 / HOST_HZ + i / HOST_HZ for i in range(10)]  # tick 10 never came
    for t in times:
        g.push(t, np.radians(np.full(6, 0.5 * acc * t * t)))


def test_the_guard_needs_two_ticks_for_a_reference_then_checks():
    g = accel.AccelGuard()
    g.push(0.0, np.zeros(6))
    g.push(1 / HOST_HZ, np.radians(np.full(6, 50.0)) / 1000)  # the reference is the first velocity: never a stop on it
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

    from host.served.realrun import RealRunner

    st = SimpleNamespace(state="on", q=np.zeros(6))
    m = SimpleNamespace(
        status=lambda: st, send=lambda q, t: None, link=None, msg=None, motion_hold=lambda: None
    )  # (no device: ServedMachine.link, .msg; no host-silence hold)
    r = RealRunner(host, m, SimpleNamespace(now=lambda: 0.0))  # pyright: ignore[reportArgumentType]  # SimpleNamespace stands in for the machine and the clock (a test double)
    for i in range(12):
        r.tick(i / HOST_HZ)


def test_a_host_that_lets_go_sends_the_reads_without_tripping_the_guard():
    with pytest.raises(
        RuntimeError, match="commanded crank accelerates"
    ):  # the step itself is 32,000 deg/s² at the tick
        _run(_Hold(rebase=False))
    _run(
        _Hold(rebase=True)
    )  # rebased: the guard's reference starts again from the reads (the jump check bounds the step)
