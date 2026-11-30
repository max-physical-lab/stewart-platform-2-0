"""balance/f5slots.py quant: an F5 target as the frame carries it (docs/hardware/g474-delivery.md §4.3, B9).
Off (KF F5Q 0): as is. Rounded: whole absAxis counts, within half a count. Shaped: the residual carried, so
the targets' running sum keeps within half a count of the trajectory's (first-order noise shaping), per drive."""

import math

import numpy as np

from balance import f5slots as S
from tests.conftest import make_link

Q = S.ABS_AXIS / (2 * math.pi)  # counts per motor rad


def _arrays(q: float, shape: bool):
    DF, KF = np.zeros((2, S.NDF)), np.zeros(S.NKF)
    KF[S.F5Q], KF[S.F5SHAPE] = q, float(shape)
    return DF, KF


def test_off_rounded_and_shaped():
    rng = np.random.default_rng(3)
    x = np.cumsum(rng.normal(0.0, 3e-4, 4000)) + 12.3  # motor rad: a slow drift, under a count a frame at times
    DF, KF = _arrays(0.0, False)
    assert [S.quant(DF, KF, 0, v) for v in x] == list(x)
    DF, KF = _arrays(Q, False)
    r = np.array([S.quant(DF, KF, 0, v) for v in x])
    assert np.allclose(r * Q, np.round(r * Q), atol=1e-6) and np.abs(r - x).max() <= 0.5 / Q + 1e-12
    assert not DF[:, S.F5RES].any()  # plain rounding keeps no residual
    DF, KF = _arrays(Q, True)
    s = np.array([S.quant(DF, KF, 1, v) for v in x])
    assert np.allclose(s * Q, np.round(s * Q), atol=1e-6)
    assert np.abs(np.cumsum(s - x)).max() * Q <= 0.5 + 1e-6  # the error's running sum bounded: noise shaped
    assert DF[0, S.F5RES] == 0 and abs(DF[1, S.F5RES]) <= 0.5  # drive 1's own residual


def test_the_g474_sends_whole_counts_by_default():
    # the timing tests (test_fwsend, test_host_chatter) run unrounded: this pins the default the machine runs.
    # Held at a pose off zero, every F5 target as the drives get it (motor rad from each one's origin) is a count
    from balance.plant import Plant
    from host import fwsend
    from host.delivery import RATE, quiet_usb
    from host.machine import RPM_MAX as F5_RPM  # (the Python firmware's speed field)
    from host.host import Follow, Host
    from host.machine import SimMachine, machine_clocks
    from host.runner import Runner

    rng = np.random.default_rng(4)
    clocks, tim = machine_clocks(rng)
    p = Plant(None, clocks=clocks, fast=False)
    m = SimMachine(p, speed=F5_RPM, tim=tim)
    assert fwsend.QUANT == "round" and m.fw.quant == "round" and m.fw.KF[S.F5Q] == Q
    host = Host(p.rig, RATE)
    link = make_link(rng, tim, p.t, m.status())
    run, sent = Runner(host, m, link=link), [[] for _ in range(p.n)]
    host.mode = Follow(lambda t: [3, -2, 1, 1.5, -0.7, 2])  # pyright: ignore[reportAttributeAccessIssue] (mode is inferred Hold from __init__)
    for i, dv in enumerate(p.drives):
        f5 = dv.f5

        def counted(t: float, target: float, speed_rpm: float, acc: int, i=i, f5=f5) -> None:
            sent[i].append(target)
            f5(t, target, speed_rpm, acc)
        dv.f5 = counted
    with quiet_usb():
        run.advance(0.4)
    for s in sent:
        n = np.array(s[len(s) // 2:]) * Q  # held: past the move onto the pose
        assert len(n) > 50 and np.abs(n - np.round(n)).max() < 1e-6 and np.ptp(n) == 0
