"""Parity of the follow check across its two implementations: the C core's `follow_check` (firmware/g474/core/fw_reads.c, run
through the emulator library over a hardened core) and host/link/reads.py `follow_stalls` on a recorded run.

One frozen-reads scenario (firmware/g474/test/ut_follow_diag.c's hang, on the emulator's crude plant): every leg sweeps, leg 2's
drive is then frozen deaf to F5 while the sweep continues, and the C core faults it. The reads the core actually took during the
run (their times, the crank angles they gave, the target it held at each) are fed to `follow_stalls`, which must fire at the same
read. The caller picks the stretch (the gating is the core's, reads.py's contract), so recording starts at `on`."""

from __future__ import annotations

import math

import numpy as np

from host.base.linkvocab import RATIO
from host.emu import lib as c
from host.emu.settings import SettingsWorld
from host.link import reads
from tests.conftest import cold_clocks
from tests.g474c.world import cal_and_start

LEG = 2
TICK = 1.25e-3  # the host's TARGET spacing (ut_follow_diag.c's stream)


def _sweep(tau: float) -> float:
    """Half-cosine 0 -> 0.3 rad (crank) over 1 s, then held (ut_follow_diag.c's sweep)."""
    u = min(max(tau, 0.0), 1.0)
    return 0.3 * 0.5 * (1.0 - math.cos(math.pi * u))


def test_follow_stalls_fires_where_the_c_follow_check_fired():
    rng = np.random.default_rng(3)
    clocks = cold_clocks(3)
    abs0, cal, theta0 = cal_and_start(clocks, rng)
    w = SettingsWorld(abs0, cal, theta0, clocks, fw=c.FwC(0.0, hardened=True))

    enabled = False
    q_on: np.ndarray | None = None
    t_stream0, k = 0.0, 0
    frozen = False
    t_c: float | None = None
    t_read: list[float] = []
    q: list[float] = []
    tgt: list[float] = []
    last_read = math.nan
    while w.p.t < 12.0 and t_c is None:
        t = w.p.t
        if not enabled and t >= 0.3:
            assert w.power("enable") == ""
            enabled = True
        st = w.snap()
        if q_on is None and st["state"] == "on":
            q_on, t_stream0 = st["q"].copy(), t
        if q_on is not None:
            while t_stream0 + k * TICK <= t:
                tau = k * TICK
                delta = _sweep(tau) + (_sweep(tau - 1.0) if tau >= 1.0 else 0.0)
                w.usb(q_on + delta, t_stream0 + tau)
                k += 1
            if not frozen and t - t_stream0 >= 1.0:
                w.fault(LEG, "frozen_f5")
                frozen = True
        w.step()
        st = w.snap()
        if q_on is not None and st["t_read"][LEG] != last_read and np.isfinite(st["t_read"][LEG]):
            last_read = float(st["t_read"][LEG])
            if np.isfinite(st["q"][LEG]) and np.isfinite(st["target"][LEG]):
                t_read.append(last_read)
                q.append(float(st["q"][LEG]))
                tgt.append(float(st["target"][LEG]) / RATIO + float(st["c"][LEG]))  # motor rad -> the crank angle it aims at
        if st["state"] == "fault" and "does not follow F5" in st["fault"]:
            t_c = w.p.t

    assert frozen and q_on is not None, "the scenario never froze leg 2 (the core never came on?)"
    assert t_c is not None, f"the C follow check never fired: state={w.snap()['state']!r} fault={w.snap()['fault']!r}"
    hits = reads.follow_stalls(np.array(t_read), np.array(q), np.array(t_read), np.array(tgt))
    assert len(hits) == 1, f"follow_stalls fired {hits} on the core's own reads; the C check fired at {t_c}"
    assert abs(hits[0] - t_c) <= 0.06, (
        f"follow_stalls fired at {hits[0]} (its read), the C check at {t_c} (detection step): "
        f"{len(t_read)} reads recorded, the last at {t_read[-1]}"
    )
