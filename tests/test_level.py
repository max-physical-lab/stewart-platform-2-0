"""host/rules/level.py: the trim ramp — RAMP fast, RAMP_ACC quick, by the time that passed; under the host's ticks, jittered as the real
machine's are, the commanded crank stays far under the acceleration cap (11-30: a trim stepped per tick read 8,015 deg/s² and the host
stopped)."""

import numpy as np
import pytest

from host.safety.accel import AccelGuard
from host.session.host import Hold, Host
from host.rules.level import RAMP, RAMP_ACC, ramp
from host.base.linkvocab import Status


def test_the_ramp_is_speed_and_acceleration_limited_and_stops_on_the_target():
    trim, v, t = None, None, 0.0
    want = np.r_[np.radians(-18.1), np.zeros(5)]
    vs = []
    while t < 10:
        trim, v = ramp(trim, want, 1 / 800, v)
        vs.append(float(np.asarray(v)[0]))
        t += 1 / 800
    vs = np.array(vs)
    assert trim is not None and v is not None and trim == pytest.approx(want) and v[0] == 0
    assert np.abs(vs).max() <= RAMP * (1 + 1e-9) and np.abs(np.diff(vs)).max() * 800 <= RAMP_ACC * (1 + 1e-6)
    assert ramp(np.full(6, 1e-6), None, 1 / 800)[0] is None and ramp(None, None, 1 / 800) == (None, None)


def test_a_trim_under_jittered_ticks_stays_under_the_acceleration_cap(rig_json):
    """The host's ticks at the real machine's jitter (0.3-1.9 ms apart), an 18° trim of leg 1 while it holds: the guard never trips."""
    h = Host(rig_json)
    h.mode = Hold(np.zeros(6))
    rng = np.random.default_rng(0)
    q = h.q.copy()
    t, guard = 0.0, AccelGuard()
    for k in range(int(9 * h.rate)):
        if k == 100:
            h.cal = np.r_[0.0, np.radians(-18.1), np.zeros(4)]
        t += rng.uniform(0.3e-3, 1.9e-3)
        sent = h.tick(t, Status(np.full(6, t), q, state="on"))
        q = sent.copy()
        guard.push(t, sent)  # (raises past the cap)
    assert h.trim is not None and h.trim[1] == pytest.approx(np.radians(-18.1))
