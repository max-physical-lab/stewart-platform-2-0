"""A flag's reply (0x3A, 0x3E) the kernel takes (balance/fwread.py flag_mine, flag, fit) against the one Python
takes (host/fwreads.py _replied): the same firmware, the same reply, every array of it bit for bit after
(FB, k_en, asked, misses, each fit as the next kernel run takes it); and each reply the kernel leaves to
Python (a check waiting for that register, a 0x3A = 0, a 0x3E = 1, a suspect drive's 0x3E). A stale
request's (given up on, or asked before a 0x92 or 0x3D) the kernel takes before it reads the value:
Python's _replied records only its tick then (the A/B pins it). The same numba arithmetic either path."""

from typing import Any

import numpy as np
import pytest

from balance import f5slots as S
from balance import fwread
from host.live import Live
from tests.test_kreads_cases import ENABLE, MOVE
from tests.stories import STEPS

LEG = 2


@pytest.fixture(scope="module")
def fw(rig_json):
    mp = pytest.MonkeyPatch()
    mp.setenv("SP2_KREADS", "1")
    s: Any = Live(rig_json, lambda m: None, seed=11)
    mp.undo()
    for cmd, seconds in ((None, STEPS[0][1]), (ENABLE, 0.3), (MOVE[0], 0.0), (MOVE[1], 0.6)):
        if cmd:
            s._apply(cmd)
        s.runner.advance(s.plant.t + seconds)
        s._power()
    f = s.runner.machine.fw
    assert f.kreads and f.state == "on" and f.KF[S.ON] and f.BI[f.bus_k[LEG], S.ELIG]
    return f


def _arrays(f) -> tuple:
    return (f.DF, f.DI, f.FB, f.KF, f.WR, f.BI, *f.tickbank.arrays)


def _seen(f) -> list:
    f._kernel()  # the fits as the next kernel run takes them (host/fwkernel.py _elig)
    return [a.tobytes() for a in _arrays(f)] + [tuple(f.want), tuple(f.drives), f.state]


def _out(f) -> tuple:
    """A request of LEG's in flight: (its k, its epoch)."""
    f.asks[LEG] += 1
    f.asked[LEG] = f.p.t
    return int(f.asks[LEG]), float(f.epoch[LEG])


@pytest.mark.parametrize("reg, v, dk, dep", [(fwread.EN, 1.0, 0, 0), (fwread.TRIP, 0.0, 0, 0),
                                             (fwread.EN, 0.0, -1, 0), (fwread.TRIP, 1.0, 0, -1)])
def test_the_kernels_flag_reply_is_pythons(fw, reg, v, dk, dep):
    """Current (dk = dep = 0); given up on (a newer request out: dk); asked before a 0x3D (dep)."""
    fw.enabled[LEG], fw.tripped[LEG] = False, True  # the flags' old values: the reply changes them
    k, ep = _out(fw)
    k, ep, tr = k + dk, ep + dep, fw.p.t + 1e-4
    fw._kernel()
    assert fwread.flag_mine(LEG, v, k, ep, reg, fw.DI, fw.FB)
    before = [a.copy() for a in _arrays(fw)]
    fw._replied(LEG, tr, v, k, ep, reg)
    python = _seen(fw)
    for a, b in zip(_arrays(fw), before, strict=True):
        a[...] = b  # in place: the views stay bound
    DF, DI, FB, KF, WR, BI, TF, TI, TN, TX, buf = _arrays(fw)
    fwread.flag(LEG, tr, v, k, ep, reg, DF, DI, BI, KF, WR, TF, TI, TN, TX, buf, FB)
    fwread.fit(LEG, DF, DI, TF, TI)
    assert _seen(fw) == python
    if not dk:
        assert np.isnan(fw.asked[LEG]) and fw.misses[LEG] == 0
    if not (dk or dep):
        assert (fw.enabled[LEG] and fw.k_en[LEG] == k) if reg == fwread.EN else not fw.tripped[LEG]


@pytest.mark.parametrize("case", ["want en", "want trip", "en 0", "trip 1", "suspect"])
def test_the_kernel_leaves_these_to_python(fw, case):
    k, ep = _out(fw)
    reg = fwread.EN if case in ("want en", "en 0") else fwread.TRIP
    v = {"en 0": 0.0, "trip 1": 1.0, "want en": 1.0}.get(case, 0.0)
    want, suspect = fw.want[LEG], bool(fw.suspect[LEG])
    fw.want[LEG] = case[5:] if case.startswith("want") else None
    fw.suspect[LEG] = case == "suspect"
    try:
        fw._kernel()  # WANT synced (host/fwkernel.py _elig)
        assert not fwread.flag_mine(LEG, v, k, ep, reg, fw.DI, fw.FB)
    finally:
        fw.want[LEG], fw.suspect[LEG] = want, suspect
        fw.asked[LEG] = np.nan
