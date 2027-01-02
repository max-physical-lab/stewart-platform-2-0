"""plant/bank.py (the drives in numba) against hwc/motor/emu/drive.py (the Python
reference): the same frames at the same times, step by step, bit for bit —
α_cmd, every piece of state, every reply. Random frames of every kind on
clocked and lumped drives, with trips, clears (deaf windows), brakes,
silences and full RX FIFOs; and tests/test_drive.py's bench cases on a bank."""

import inspect
import math

import numpy as np
import pytest

from plant import kernel as K
from plant.bank import DriveBank
from hwc.motor.emu import servo as servo_ref
from hwc.motor.emu.drive import Drive
from tests import test_drive
from hw.supply import MACHINE_VDC
from tests.built import servo

STATE = (
    "enabled",
    "tripped",
    "stopped",
    "braking",
    "theta",
    "omega",
    "zero_at",
    "delta",
    "heard",
    "frozen",
    "over_since",
    "reenable_at",
    "phase_off",
    "deaf",
    "dropped",
    "refused",
    "n",
    "served",
    "busy",
    "stall_err",
    "stall_time",
    "silence",
)
SERVO = ("target", "v", "slew", "r", "rd")


def _same(a, b) -> bool:
    if isinstance(a, tuple):
        return all(_same(x, y) for x, y in zip(a, b, strict=True))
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
            dv.set_stall(
                t,
                float(rng.choice([0.0, 0.05, 0.4])),
                float(rng.choice([0.0, 0.01])),
                lambda tr: log.append((tag, "stall", tr)),
            )
        else:
            dv.set_silence(t, float(rng.choice([0.0, 3e-3, 0.02])), lambda tr: log.append((tag, "silence", tr)))
    elif k == 8:
        dv.request(
            t,
            lambda ts: log.append(
                (tag, "req", ts, dv.read_pos(), dv.read_err(), dv.read_abs(), dv.enabled, dv.tripped, dv.stall_config())
            ),
        )
    else:
        dv.poll(t)


def _seen(dv, t) -> set:
    """What state the drive is in, by name."""
    s = {k for k in ("tripped", "braking", "stopped", "refused", "dropped") if getattr(dv, k)}
    s |= {"deaf"} if dv.deaf[0] <= t < dv.deaf[1] else set()
    s |= {"queued"} if len(dv.queue) > 32 else set()
    return s | ({"one phase"} if dv.phase_off is not None else set())


def _run(clocks, seed, steps, rate):
    P, _ = servo()
    DT = P["dt"]
    n = len(clocks)
    td = [None, 2.5e-3, 1.9e-3][:n]
    abs0 = np.linspace(0.3, 5.0, n)
    ref = [Drive(P, td[i], abs0[i], clocks[i]) for i in range(n)]
    bank = DriveBank(P, td, abs0, clocks, n=n)
    for i in range(n):
        ref[i].enabled = bank[i].enabled = i != 1
    log_r, log_b = [], []
    shafts, seen = np.zeros((n, 2)), set()
    rng_r, rng_b, arm = np.random.default_rng(seed), np.random.default_rng(seed), np.random.default_rng((seed, 1))
    for s in range(steps):
        t = s * DT
        if arm.random() < 0.01:  # a drive's next Enable leaves it one phase only
            i, at = int(arm.integers(n)), float(arm.uniform(-3, 3))
            ref[i].phase_next = bank[i].phase_next = at
        for rng, dvs, log in ((rng_r, ref, log_r), (rng_b, bank.views, log_b)):
            while rng.random() < rate:
                i = int(rng.integers(n))
                _frame(rng, dvs[i], t, log, i)
        a_r = [dv.step(t, *shafts[i]) for i, dv in enumerate(ref)]
        a_b = bank.step(t, shafts[:, 0].copy(), shafts[:, 1].copy()).copy()
        assert all(_same(float(x), float(y)) for x, y in zip(a_r, a_b, strict=True)), (s, a_r, a_b)
        for i in range(n):
            sr, sb = _state(ref[i]), _state(bank[i])
            bad = [k for k in sr if not _same(sr[k], sb[k])]
            assert not bad, (s, i, {k: (sr[k], sb[k]) for k in bad})
        assert len(log_r) == len(log_b) and all(_same(x, y) for x, y in zip(log_r, log_b, strict=True)), s
        for dv in ref:
            seen |= _seen(dv, t)
        jam = s % 4000 > 3000  # now and then a jammed shaft: stall trips
        shafts[:, 1] = 0.0 if jam else shafts[:, 1] + (np.array(a_r) - 20 * shafts[:, 1]) * DT
        shafts[:, 0] += shafts[:, 1] * DT
    return log_r, seen


@pytest.mark.parametrize("seed", [1, 2])
def test_bank_matches_drive_clocked(seed):
    clocks = [(0.995e-3 * (1 + 0.004 * k), 0.3e-3 * k) for k in range(3)]
    log, seen = _run(clocks, seed, 30000, 0.12)
    assert {"req", "stall", "silence"} <= {e[1] for e in log}  # every path taken
    assert {"tripped", "braking", "stopped", "refused", "dropped", "deaf", "one phase"} <= seen, seen


@pytest.mark.parametrize("seed", [3, 4])
def test_bank_matches_drive_lumped_and_mixed(seed):
    log, seen = _run([None, None, (0.995e-3, 0.5e-3)], seed, 20000, 0.05)
    assert {"tripped", "braking", "deaf", "one phase"} <= seen, seen


def test_a_lumped_drive_keeps_any_number_of_commands_in_flight():
    log, seen = _run([None], 5, 1500, 0.95)  # ~19 frames a step, 2.5 ms each in flight: past the first 32
    assert "queued" in seen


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


@pytest.mark.parametrize("table", [True, False])
def test_the_ceiling_mirror_is_the_reference_bit_for_bit(table):
    """plant/kernel.py ceiling (the numba mirror) and hwc/motor/emu/servo.py ceiling (the reference), on their own: both branches (accelerating,
    braking), the dq table's interior and its nodes, its end (held), and the form with no table, over a grid of commands and speeds.
    The step-by-step test above reaches these only through a whole drive; a mirror that drifts here is found here, first."""
    P, fixed = servo_ref.load()
    p = (
        servo_ref.with_vdc(P, fixed, MACHINE_VDC) if table else P
    )  # (the plant's servo: with_vdc gives it the dq tables)
    assert ("dq" in p) == table
    packed = K.pack(p)
    if table:
        dw, acc, brk = p["dq"]
        omegas = [dw * x for x in np.linspace(0.0, len(acc) + 1.5, 301)] + [dw * k for k in range(len(acc) + 1)]
    else:
        omegas = list(np.linspace(0.0, servo_ref.DQ_RPM * servo_ref.RPM, 301))  # 0 to the dq table's top speed
    for omega in list(omegas) + [-w for w in omegas] + [0.0]:
        for a in (-p["amax"], -1e-3, 0.0, 1e-3, p["amax"]):
            assert K.ceiling(packed, a, omega) == servo_ref.ceiling(p, a, omega), (a, omega)
