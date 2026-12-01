"""host/session/host.py Reading.update (per drive, in floats) against the numpy it replaced: the same bits on reads
new, stale, repeated and missing (NaN: a drive not read yet), each way round. Exact on any platform: one
subtraction and one division each, the same either way."""

from types import SimpleNamespace

import numpy as np

from host.session.host import Reading


def _numpy(r: Reading, st) -> np.ndarray:
    new = np.isfinite(st.t) & ~(st.t <= r.t)
    rate = new & np.isfinite(r.t)
    with np.errstate(invalid="ignore"):
        return np.where(rate, (st.q - r.q) / np.where(rate, st.t - r.t, 1.0), np.where(new, 0.0, r.qd))


def test_update_is_its_numpy():
    rng = np.random.default_rng(5)
    for _ in range(20000):
        t0 = rng.uniform(0, 1, 6)
        t0[rng.random(6) < 0.2] = np.nan
        t1 = t0 + rng.choice([-1e-3, 0.0, 1e-3, 2.5e-4], 6)
        t1[rng.random(6) < 0.1] = np.nan
        r, st = Reading(t0, rng.normal(size=6), rng.normal(size=6)), SimpleNamespace(t=t1, q=rng.normal(size=6))
        assert r.update(st).qd.tobytes() == _numpy(r, st).tobytes()  # pyright: ignore[reportArgumentType]  # a Status stand-in
