"""Parity of the follow check across its two implementations: the C core's `follow_check` (firmware/g474/core/fw_reads.c, run
through the emulator library over the C core) and hwc/motor/reads.py `follow_stalls` on a recorded run.

One frozen-reads scenario (firmware/g474/test/ut_follow_diag.c's hang, on the emulator's crude plant): every leg sweeps, leg 2's
drive is then frozen deaf to F5 while the sweep continues, and the C core faults it. The reads the core actually took during the
run (their times, the crank angles they gave, the target it held at each) are fed to `follow_stalls`, which must fire at the same
read. The caller picks the stretch (the gating is the core's, and `follow_stalls` leaves it to the caller), so recording starts at `on`."""

from __future__ import annotations

import math

import numpy as np

from host.base import machines
from host.emu.corebuild import BUILD
from hwc.motor.emu import lib as c
from hwc.motor.emu.world import World
from hwc.motor import reads
from tests.conftest import cold_clocks
from tests.g474c.world import cal_and_start
from host.base.machines import RATIO

LEG = 2
TICK = 1.25e-3  # the host's TARGET spacing (ut_follow_diag.c's stream)


def _sweep(tau: float) -> float:
    """Half-cosine 0 -> 0.3 rad (crank) over 1 s, then held (ut_follow_diag.c's sweep)."""
    u = min(max(tau, 0.0), 1.0)
    return 0.3 * 0.5 * (1.0 - math.cos(math.pi * u))


def _delta(tau: float) -> float:
    """The sweep of both seconds: the first 0.3 rad, then another (the freeze lands between them)."""
    return _sweep(tau) + (_sweep(tau - 1.0) if tau >= 1.0 else 0.0)


def _world() -> World:
    rng = np.random.default_rng(3)
    clocks = cold_clocks(3)
    abs0, cal, theta0 = cal_and_start(clocks, rng)
    return World(abs0, cal, theta0, clocks, fw=c.FwC(BUILD, 0.0))


class _Run:
    """The scenario's state: when the stream started, how many TARGETs went out, the frozen leg, the reads taken."""

    def __init__(self) -> None:
        self.q_on: np.ndarray | None = None
        self.t0, self.k = 0.0, 0
        self.frozen = False
        self.t_c: float | None = None
        self.t_read: list[float] = []
        self.q: list[float] = []
        self.tgt: list[float] = []
        self.last_read = math.nan


def _stream(w: World, run: _Run, t: float) -> None:
    """The host's TARGETs every TICK from `on`, and the freeze at the first sweep's end."""
    assert run.q_on is not None
    while run.t0 + run.k * TICK <= t:
        tau = run.k * TICK
        w.usb(run.q_on + _delta(tau), run.t0 + tau)
        run.k += 1
    if not run.frozen and t - run.t0 >= 1.0:
        w.fault(LEG, "frozen_f5")
        run.frozen = True


def _record(run: _Run, st: dict) -> None:
    """One recorded read, when the leg was read again and the core holds a finite angle and target for it."""
    if st["t_read"][LEG] == run.last_read or not np.isfinite(st["t_read"][LEG]):
        return
    run.last_read = float(st["t_read"][LEG])
    if np.isfinite(st["q"][LEG]) and np.isfinite(st["target"][LEG]):
        run.t_read.append(run.last_read)
        run.q.append(float(st["q"][LEG]))
        run.tgt.append(float(st["target"][LEG]) / RATIO + float(st["c"][LEG]))  # motor rad -> the crank it aims at


def _scenario() -> tuple[World, _Run]:
    """The hang on the emulator: enable, stream the sweeps, freeze leg 2 between them, run to its follow fault."""
    w, run = _world(), _Run()
    enabled = False
    while w.p.t < 12.0 and run.t_c is None:
        t = w.p.t
        if not enabled and t >= 0.3:
            assert w.power("enable") == ""
            enabled = True
        if run.q_on is None and w.snap()["state"] == "on":
            run.q_on, run.t0 = w.snap()["q"].copy(), t
        if run.q_on is not None:
            _stream(w, run, t)
        w.step()
        st = w.snap()
        if run.q_on is not None:
            _record(run, st)
        if st["state"] == "fault" and "does not follow F5" in st["fault"]:
            run.t_c = w.p.t
    return w, run


def test_a_follow_faults_diagnosis_completes_over_the_crude_world():
    """#1691: past the fault's cause the core reads the frozen drive's 0x39/0x35/0x32/0x3E/0x34/0x90 before its hold
    F5 (fw_follow_diag.c's diagnosis); the world must answer every one (before, the 0x34 read raised AssertionError and the
    step crashed). The diagnosis ends with every answer in: the fault text says held, with no read missing."""
    w, run = _scenario()
    assert run.t_c is not None
    while w.p.t < run.t_c + 1.0 and "held after" not in w.snap()["fault"]:
        w.step()
    fault = w.snap()["fault"]
    assert "held after" in fault and "(cap)" not in fault, fault
    assert "0x39 error" in fault and "no answer" not in fault, fault
    assert any(e[2] == 0x34 for e in w.sent), "the diagnosis never asked 0x34"


def test_follow_stalls_fires_where_the_c_follow_check_fired():
    w, run = _scenario()
    assert run.frozen and run.q_on is not None, "the scenario never froze leg 2 (the core never came on?)"
    assert run.t_c is not None, (
        f"the C follow check never fired: state={w.snap()['state']!r} fault={w.snap()['fault']!r}"
    )
    hits = reads.follow_stalls(
        np.array(run.t_read), np.array(run.q), np.array(run.t_read), np.array(run.tgt), *machines.FOLLOW_TRAVEL_DEG
    )
    assert len(hits) == 1, f"follow_stalls fired {hits} on the core's own reads; the C check fired at {run.t_c}"
    assert abs(hits[0] - run.t_c) <= 0.06, (
        f"follow_stalls fired at {hits[0]} (its read), the C check at {run.t_c} (detection step): "
        f"{len(run.t_read)} reads recorded, the last at {run.t_read[-1]}"
    )
