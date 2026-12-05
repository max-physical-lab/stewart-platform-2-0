"""host/session/scriptgen.py and its place in host/served/realscripts.py: generated motions (wave, brown, chirp) rest on home at both ends and peak at
`amp`; their numbers come from a command like Excite's; the one speed rule (`speed`: min(vmax, the host's ceiling)) slows a script that
turns a crank faster (the same path, in more time). On the served (emulated) machine: tests/test_real_scripts.py."""

import numpy as np
import pytest

from host.served import realscripts
from host.session import scriptgen
from host.rules import scriptmath
from host.cal.calibrate import HOME

AMP = np.array([5, 5, 10, 3, 3, 4.0])


def _closed(q):
    """The crank of a pose that closes (the poses here do): the guard reads it."""
    assert q is not None
    return q


def test_generated_motions_rest_on_home_at_both_ends_and_peak_at_amp():
    for s in (scriptgen.wave(AMP, 0.3, 10, mix=3, seed=1), scriptgen.brown(AMP, 0.5, 10, seed=2), scriptgen.chirp(AMP, 0.1, 2, 10)):
        x = np.array([s.trajectory(t) for t in np.arange(0, s.duration + 1e-9, 0.01)])
        assert np.abs(x[[0, -1]]).max() < 1e-9 and np.all(np.abs(x).max(0) <= AMP + 1e-6) and np.abs(x).max(0)[2] > 0.4 * AMP[2], s.label
    for bad in (lambda: scriptgen.wave(AMP, 0, 10), lambda: scriptgen.brown(-1, 0.5, 10), lambda: scriptgen.chirp(AMP, 0.1, 2, 10, ramp=6)):
        with pytest.raises(ValueError):
            bad()


def test_a_stretched_script_is_the_same_path_in_more_time():
    s = scriptgen.wave(AMP, 0.5, 8)
    k = scriptmath.stretched(s, 2.5)
    assert k.duration == pytest.approx(20) and np.allclose(k.trajectory(5.0), s.trajectory(2.0))
    assert scriptmath.stretched(s, 1.0) is s
    lin = scriptmath.crank_motion(scriptgen.chirp([0, 0, 1, 0, 0, 0], 1, 1, 4, ramp=1), np.zeros(6), 200, lambda p: np.radians(p[2]) * np.ones(6))[0]
    assert 0 < lin < 2 * np.pi * 1 * 1.05  # a 1 Hz, 1° sine: at most 2π deg/s


def test_a_stretched_script_keeps_its_push_in_the_same_window_scaled_by_k():
    from host.rules.scriptmath import Script

    push = ((10, 0, 0, 0, 0, 0), 0.1, 0.6)
    s = Script("push", lambda t: np.zeros(6), 1.0, push)
    k = scriptmath.stretched(s, 2.5)
    assert k.push == ((10, 0, 0, 0, 0, 0), pytest.approx(0.25), pytest.approx(1.5)) and k.duration == pytest.approx(2.5)


def test_a_scripts_numbers_come_from_its_command_with_defaults():
    assert set(realscripts.REGISTRY) == {"excite", "wave", "brown", "chirp"}
    pr = realscripts.params("wave", {"amp": [1, 2, 3, 4, 5, 6], "hz": 0.2})
    assert pr["amp"] == [1, 2, 3, 4, 5, 6] and pr["hz"] == 0.2 and pr["vmax"] == realscripts.VMAX == 250 and pr["mix"] == 3
    assert realscripts.params("excite", {})["vmax"] == 0  # Excite: the host's ceiling, as before
    for name, msg in (("wave", {"amp": "x"}), ("wave", {"amp": [1, 2]}), ("brown", {"seed": True}), ("nope", {})):
        with pytest.raises(ValueError):
            realscripts.params(name, msg)


def test_the_speed_rule_slows_a_fast_script_to_its_cap():
    fast = realscripts.build("wave", realscripts.params("wave", {"amp": [0, 0, 15, 8, 0, 0], "hz": 4, "secs": 3, "mix": 1, "ramp": 1}))
    got = scriptmath.speed(fast, HOME, 200, 250)
    assert got["cap"] == 250 and got["peak"] > 250 and got["k"] >= got["peak"] / 250 * (1 - 1e-12)  # (more where acceleration binds)
    slow = scriptmath.speed(scriptmath.stretched(fast, got["k"]), HOME, 200, 250)
    assert slow["peak"] <= 250 * 1.02 and slow["k"] == pytest.approx(1.0, abs=0.02)
    assert scriptmath.speed(fast, HOME, 200, 1e9)["cap"] < 1e9  # never above the host's ceiling


def test_a_nan_pose_is_refused_as_out_of_reach_not_slowed_by_one():
    """A NaN pose closes no leg, so crank_motion refuses it as out of reach: never a k = 1 (no slow-down)."""
    from host.rules.scriptmath import Script

    nanpose = Script("nan", lambda t: np.full(6, np.nan), 1.0)
    with pytest.raises(ValueError, match="out of reach"):
        scriptmath.speed(nanpose, HOME, 200, 250)


def test_a_non_finite_crank_motion_is_refused_not_slowed_by_one(monkeypatch):
    """A NaN peak would make max(1.0, peak/cap, …) read as k = 1 (no slow-down): the speed rule refuses it instead.
    A finite pose cannot yield a NaN peak through the kinematics, so crank_motion is stubbed to return one."""
    from host.rules.scriptmath import Script

    monkeypatch.setattr(scriptmath, "crank_motion", lambda *a, **k: (float("nan"), 1.0))
    ok = Script("finite", lambda t: np.zeros(6), 1.0)
    with pytest.raises(ValueError, match="non-finite"):
        scriptmath.speed(ok, HOME, 200, 250)


def test_a_negative_or_non_finite_vmax_is_refused_not_certified_with_no_limit():
    fast = realscripts.build("wave", realscripts.params("wave", {"amp": [0, 0, 15, 8, 0, 0], "hz": 4, "secs": 3, "mix": 1, "ramp": 1}))
    for bad in (-10, -1e-9, float("nan"), float("inf")):
        with pytest.raises(ValueError):
            scriptmath.speed(fast, HOME, 200, bad)
    with pytest.raises(ValueError):
        realscripts.params("wave", {"vmax": -10, "amp": [0, 0, 15, 8, 0, 0], "hz": 4, "secs": 3, "mix": 1, "ramp": 1})
    assert scriptmath.speed(fast, HOME, 200, 0.0)["cap"] == scriptmath.speed(fast, HOME, 200, None)["cap"]  # 0: the host's ceiling


def test_a_script_is_slowed_to_the_crank_acceleration_cap_and_the_guard_passes_it_at_the_tick():
    """2026-11-30: a script is certified at the acceleration cap too, on its continuous peak (scriptmath.FINE), so the runtime guard
    (AccelGuard, at the host's ticks, from rest and back to it) passes the slowed script whatever the ticks' phase."""
    from host.safety import accel
    from host.rules.dynamics import Dynamics
    from host.base.rate import HOST_HZ
    from core.rig import rig_of

    fast = realscripts.build("wave", realscripts.params("wave", {"amp": [0, 0, 15, 8, 0, 0], "hz": 4, "secs": 3, "mix": 1, "ramp": 1}))
    got = scriptmath.speed(fast, HOME, HOST_HZ, None)
    assert got["accel"] > accel.A_PLAN and got["k"] == pytest.approx(np.sqrt(got["accel"] / accel.A_PLAN))  # acceleration binds
    slow, crank_q = scriptmath.stretched(fast, got["k"]), Dynamics(rig_of()).crank_q
    for phase in (0.0, 0.37, 0.81):  # where the ticks fall on the script's clock
        g, t = accel.AccelGuard(), 0.0
        for _ in range(3):  # at rest at home before
            g.push(t, _closed(crank_q(np.asarray(HOME, float))))
            t += 1 / HOST_HZ
        for i in range(int(slow.duration * HOST_HZ) + 2):
            g.push(t, _closed(crank_q(HOME + slow.trajectory(min((i + phase) / HOST_HZ, slow.duration)))))
            t += 1 / HOST_HZ


def test_a_noise_scripts_acceleration_is_its_paths_not_its_sampling_kinks():
    """#383: brown's path between its NOISE_DT samples is smooth, so the speed rule's peak acceleration (FINE × the tick) is the path's
    own (the samples' second difference), not 64 × it from a velocity step at every sample (12-05: a 3× 2 Hz brown slowed 2.54×)."""
    from host.base.rate import HOST_HZ

    s = scriptgen.brown([36, 36, 22.5, 22.5, 22.5, 27], 2.0, 20, seed=7)
    dt = 1 / (HOST_HZ * scriptmath.FINE)
    fine = np.array([s.trajectory(t) for t in np.arange(0, s.duration, dt)])
    knots = np.array([s.trajectory(t) for t in np.linspace(0, s.duration, int(round(s.duration / scriptgen.NOISE_DT)) + 1)])
    a_fine = np.abs(np.diff(fine, 2, axis=0)).max(0) / dt**2
    a_knots = np.abs(np.diff(knots, 2, axis=0)).max(0) / scriptgen.NOISE_DT**2
    assert np.allclose(a_fine, a_knots, rtol=0.05), (a_fine, a_knots)
