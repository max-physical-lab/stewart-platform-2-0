"""balance/bank.py (the drives in numba) against balance/drive.py (the Python
reference): the same frames at the same times, step by step, bit for bit —
α_cmd, every piece of state, every reply. Random frames of every kind on
clocked and lumped drives, with trips, clears (deaf windows), brakes,
silences and full RX FIFOs; and tests/test_drive.py's bench cases on a bank."""

import inspect
import math

import numpy as np
import pytest

from balance.bank import DriveBank
from balance.drive import Drive
from balance.servo import load
from tests import test_drive

P, _ = load()
DT = P["dt"]
STATE = ("enabled", "tripped", "stopped", "braking", "theta", "omega", "zero_at", "delta", "heard", "frozen",
         "over_since", "reenable_at", "deaf", "dropped", "refused", "n", "served", "busy", "stall_err",
         "stall_time", "silence")
SERVO = ("target", "v", "slew", "r", "rd")


def _same(a, b) -> bool:
    if isinstance(a, tuple):
        return all(_same(x, y) for x, y in zip(a, b))
    if isinstance(a, float) and isinstance(b, float):
        return (math.isnan(a) and math.isnan(b)) or (a == b and math.copysign(1, a) == math.copysign(1, b))
    return a == b


def _state(dv) -> dict:
    s = {k: getattr(dv, k) for k in STATE}
    s.update({"servo." + k: float(getattr(dv.servo, k)) for k in SERVO})
    return s


def _frame(rng, dv, t, log, tag):
    """One random frame to drive dv at t (the same draw for both sides: `rng` is replayed)."""
    k = rng.integers(10)
    if k < 4:
        dv.f5(t, float(rng.normal(0, 3)), float(rng.choice([300, 1500, 3000])), int(rng.choice([0, 0, 50, 200])))
    elif k == 4:
        dv.f3(t, bool(rng.integers(2)))
    elif k == 5:
        dv.f7(t)
    elif k == 6:
        dv.zero(t) if rng.integers(2) else dv.clear(t)
    elif k == 7:
        if rng.integers(2):
            dv.set_stall(t, float(rng.choice([0.0, 0.05, 0.4])), float(rng.choice([0.0, 0.01])),
                         lambda tr: log.append((tag, "stall", tr)))
        else:
            dv.set_silence(t, float(rng.choice([0.0, 3e-3, 0.02])), lambda tr: log.append((tag, "silence", tr)))
    elif k == 8:
        dv.request(t, lambda ts: log.append((tag, "req", ts, dv.read_pos(), dv.read_err(), dv.read_abs(),
                                             dv.enabled, dv.tripped, dv.stall_config())))
    else:
        dv.poll(t)


def _run(clocks, seed, steps, rate):
    n = len(clocks)
    td = [None, 2.5e-3, 1.9e-3][:n]
    abs0 = np.linspace(0.3, 5.0, n)
    ref = [Drive(P, td[i], abs0[i], clocks[i]) for i in range(n)]
    bank = DriveBank(P, td, abs0, clocks, n=n)
    for i in range(n):
        ref[i].enabled = bank[i].enabled = i != 1
    log_r, log_b = [], []
    shafts = np.zeros((n, 2))
    rng_r, rng_b = np.random.default_rng(seed), np.random.default_rng(seed)
    for s in range(steps):
        t = s * DT
        for rng, dvs, log in ((rng_r, ref, log_r), (rng_b, bank.views, log_b)):
            while rng.random() < rate:
                i = int(rng.integers(n))
                _frame(rng, dvs[i], t, log, i)
        a_r = [dv.step(t, *shafts[i]) for i, dv in enumerate(ref)]
        a_b = bank.step(t, shafts[:, 0].copy(), shafts[:, 1].copy()).copy()
        assert all(_same(float(x), float(y)) for x, y in zip(a_r, a_b)), (s, a_r, a_b)
        for i in range(n):
            sr, sb = _state(ref[i]), _state(bank[i])
            bad = [k for k in sr if not _same(sr[k], sb[k])]
            assert not bad, (s, i, {k: (sr[k], sb[k]) for k in bad})
        assert len(log_r) == len(log_b) and all(_same(x, y) for x, y in zip(log_r, log_b)), s
        jam = s % 4000 > 3000  # now and then a jammed shaft: stall trips
        shafts[:, 1] = 0.0 if jam else shafts[:, 1] + (np.array(a_r) - 20 * shafts[:, 1]) * DT
        shafts[:, 0] += shafts[:, 1] * DT
    return log_r, ref


@pytest.mark.parametrize("seed", [1, 2])
def test_bank_matches_drive_clocked(seed):
    clocks = [(0.995e-3 * (1 + 0.004 * k), 0.3e-3 * k) for k in range(3)]
    log, ref = _run(clocks, seed, 30000, 0.12)
    kinds = {e[1] for e in log}
    assert {"req", "stall", "silence"} <= kinds and any(dv.dropped for dv in ref)  # every path taken
    assert any(dv.tripped or dv.reenable_at for dv in ref) or any(dv.refused for dv in ref)


def test_bank_matches_drive_lumped_and_mixed():
    _run([None, None, (0.995e-3, 0.5e-3)], 3, 20000, 0.05)


def _bank_drive(p, td=None, abs0=0.0, clock=None):
    return DriveBank(p, [td], [abs0], [clock], n=1)[0]


def _bench():
    """test_drive's cases on a bare shaft (not the ones on a Plant), every parameter set."""
    out = []
    for name, f in inspect.getmembers(test_drive, inspect.isfunction):
        if not name.startswith("test_") or "Plant" in inspect.getsource(f):
            continue
        marks = [m for m in getattr(f, "pytestmark", []) if m.name == "parametrize"]
        sets = [{}]
        for m in marks:
            sets = [{**a, m.args[0]: v} for a in sets for v in m.args[1]]
        out += [pytest.param(f, a, id=f"{name}{list(a.values()) or ''}") for a in sets]
    return out


@pytest.mark.parametrize("case,args", _bench())
def test_drive_bench_cases_on_a_bank(case, args, monkeypatch):
    monkeypatch.setattr(test_drive, "Drive", _bank_drive)
    case(**args)
