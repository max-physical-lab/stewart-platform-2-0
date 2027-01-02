"""host/session/host.py Reading.update (per drive, in floats) against the numpy it replaced: the same bits on reads
new, stale, repeated and missing (NaN: a drive not read yet, whose first read has no rate), each way round. Exact on any platform: one
subtraction and one division each, the same either way."""

from copy import replace
from types import SimpleNamespace
from typing import Any, cast

import numpy as np

from hwc.motor.linkvocab import Status
from hwc.motor.protocol import FLAG_LINK_UP, telemetry_bytes, decode_telemetry
from hwc.serve.machine.reading import Reading
from tests.livestub import host_stub, resting_machine, rt_runner_stub
from host.base.machines import STEWART


def _numpy(r: Reading, st) -> np.ndarray:
    new = np.isfinite(st.t) & ~(st.t <= r.t)
    rate = new & np.isfinite(r.t)
    with np.errstate(invalid="ignore"):
        return np.where(rate, (st.q - r.q) / np.where(rate, st.t - r.t, 1.0), np.where(new, np.nan, r.qd))


def test_update_is_its_numpy():
    rng = np.random.default_rng(5)
    for _ in range(20000):
        t0 = rng.uniform(0, 1, 6)
        t0[rng.random(6) < 0.2] = np.nan
        t1 = np.where(np.isfinite(t0), t0, rng.uniform(0, 1, 6)) + rng.choice([-1e-3, 0.0, 1e-3, 2.5e-4], 6)
        t1[rng.random(6) < 0.1] = np.nan
        r, st = Reading(t0, rng.normal(size=6), rng.normal(size=6)), SimpleNamespace(t=t1, q=rng.normal(size=6))
        assert r.update(st).qd.tobytes() == _numpy(r, st).tobytes()  # pyright: ignore[reportArgumentType]  # a Status stand-in


def test_a_drive_read_once_has_no_rate_and_stays_at_its_angle_until_its_second_read():
    """#1924: the rate filled in was zero, which every at-rest rule took for a measured one."""
    t, q = np.full(6, 5.0), np.arange(6.0)
    r = Reading.first(t, q)
    assert np.isnan(r.qd).all() and (r.at(5.05) == q).all()
    assert np.isnan(r.update(cast(Any, SimpleNamespace(t=t, q=q))).qd).all()  # (the same read told again)
    r = r.update(cast(Any, SimpleNamespace(t=t + 0.01, q=q + 0.001)))
    assert np.allclose(r.qd, 0.1)


def test_a_drive_that_comes_back_after_no_read_has_no_rate_until_it_is_read_twice():
    q = np.zeros(6)
    r = Reading.first(np.full(6, 1.0), q).update(cast(Any, SimpleNamespace(t=np.full(6, 1.01), q=q)))
    gone, back = np.full(6, 1.02), np.full(6, 1.03)
    gone[2] = np.nan
    r = r.update(cast(Any, SimpleNamespace(t=gone, q=q))).update(cast(Any, SimpleNamespace(t=back, q=q)))
    assert np.flatnonzero(np.isnan(r.qd)).tolist() == [2] and (r.at(1.05) == q).all()


def test_the_runners_first_reading_of_the_daemons_telemetry_has_no_rate():
    runner, t = rt_runner_stub(), [1.0]
    runner.host = host_stub()
    runner.machine = resting_machine(
        to_status=lambda snap: Status(np.full(6, t[0]), np.zeros(6)),
        host_time=lambda link_s: link_s,
        theta=lambda snap: 0.0,
    )
    snap = decode_telemetry(bytes(telemetry_bytes(STEWART.n)), STEWART.n)
    for n in (1, 2):
        t[0] += 0.01
        runner.on_telemetry(replace(snap, ticks=n, flags=snap.flags | FLAG_LINK_UP))
        runner.mirror_host()
        assert runner.host.enc is not None and np.isnan(runner.host.enc.qd).all() == (n == 1)
