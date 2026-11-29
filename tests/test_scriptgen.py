"""host/scriptgen.py and its place in host/realscripts.py: generated motions (wave, brown, chirp) rest on home at both ends and peak at
`amp`; their numbers come from a command like Excite's; the one speed rule (`speed`: min(vmax, the host's ceiling)) slows a script that
turns a crank faster (the same path, in more time). On the served (emulated) machine: tests/test_real_scripts.py."""

import numpy as np
import pytest

from host import realscripts, scriptgen
from ident.calibrate import HOME

AMP = np.array([5, 5, 10, 3, 3, 4.0])


def test_generated_motions_rest_on_home_at_both_ends_and_peak_at_amp():
    for s in (scriptgen.wave(AMP, 0.3, 10, mix=3, seed=1), scriptgen.brown(AMP, 0.5, 10, seed=2), scriptgen.chirp(AMP, 0.1, 2, 10)):
        x = np.array([s.trajectory(t) for t in np.arange(0, s.duration + 1e-9, 0.01)])
        assert np.abs(x[[0, -1]]).max() < 1e-9 and np.all(np.abs(x).max(0) <= AMP + 1e-6) and np.abs(x).max(0)[2] > 0.4 * AMP[2], s.label
    for bad in (lambda: scriptgen.wave(AMP, 0, 10), lambda: scriptgen.brown(-1, 0.5, 10), lambda: scriptgen.chirp(AMP, 0.1, 2, 10, ramp=6)):
        with pytest.raises(ValueError):
            bad()


def test_a_stretched_script_is_the_same_path_in_more_time():
    s = scriptgen.wave(AMP, 0.5, 8)
    k = scriptgen.stretched(s, 2.5)
    assert k.duration == pytest.approx(20) and np.allclose(k.trajectory(5.0), s.trajectory(2.0))
    assert scriptgen.stretched(s, 1.0) is s
    lin = scriptgen.crank_peak(scriptgen.chirp([0, 0, 1, 0, 0, 0], 1, 1, 4, ramp=1), np.zeros(6), 200, lambda p: np.radians(p[2]) * np.ones(6))
    assert 0 < lin < 2 * np.pi * 1 * 1.05  # a 1 Hz, 1° sine: at most 2π deg/s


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
    got = scriptgen.speed(fast, HOME, 200, 250)
    assert got["cap"] == 250 and got["peak"] > 250 and got["k"] >= got["peak"] / 250 * (1 - 1e-12)  # (more where acceleration binds)
    slow = scriptgen.speed(scriptgen.stretched(fast, got["k"]), HOME, 200, 250)
    assert slow["peak"] <= 250 * 1.02 and slow["k"] == pytest.approx(1.0, abs=0.02)
    assert scriptgen.speed(fast, HOME, 200, 1e9)["cap"] < 1e9  # never above the host's ceiling


def test_a_script_is_slowed_to_the_crank_acceleration_cap_at_the_tick():
    """11-30: Excite ×0.25, 1.5 s, certified by speed alone, commanded 5,840 deg/s² and the runtime guard stopped the host (X68). The
    k a start uses holds the cap where the guard measures it: the commanded cranks at the host's rate, from rest and back to it."""
    from host import accel_bound
    from host.dynamics import Dynamics
    from host.rate import RATE
    from host.realtwin import rig_of

    exc = realscripts.build("excite", realscripts.params("excite", {"scale": 0.25, "secs": 1.5, "taper": 0.5}))
    got = scriptgen.speed(exc, HOME, RATE, None)
    _, acc = scriptgen.crank_motion(scriptgen.stretched(exc, got["k"]), HOME, RATE, Dynamics(rig_of()).crank_q)
    assert accel_bound.within(acc), (acc, got)
    assert got["accel"] > accel_bound.A_LIM and got["k"] > 1  # this one needed slowing (the case that stopped the host)
