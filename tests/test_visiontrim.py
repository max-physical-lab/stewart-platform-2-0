"""host/camera/visiontrim.py: Follow — the camera's trusted rows trimmed into the legs' zeros as they come, in any state (user 11-30). Closed
loop on the C machine: a leg knocked off its zero during a move is brought back by the camera's rows alone; the estimate's deadband
keeps the noise out; a row exposed before an increment is not counted against it; a slip of any size the rows agree on is applied."""

import numpy as np
import pytest

from host.calrun import caltrim
from host.link import calmodel
from host.camera import visiontrim as VT
from host.emu.cmachine import CMachine
from host.session.host import Follow, Host
from host.session.runner import Runner
from tests.livestub import live_stub, real_live, session_stub

RATE = 15.0  # camd's detections, Hz


def _session(host):
    return session_stub(
        host=host, calib=calmodel.Calib((1, 2, 3, 4, 5, 6), (1,) * 6, (0,) * 6, (0.0,) * 6)
    )  # (rev None: the emulator's)


def _row(t, e_deg, trusted=True):
    return {"ok": True, "trusted": trusted, "t_exp": t, "e_deg": list(map(float, e_deg))}


def _sweep(knock: float | None, follow: bool, seed: int = 5, noise: float = 0.1) -> tuple[np.ndarray, VT.VisionTrim]:
    """A 2 s yaw sweep on the C machine; leg 2 knocked by `knock` deg 0.3 s in (its zero error off by it: the host's belief is wrong);
    the camera's rows (e = true − read, the C machine's own zero error the truth, ±noise) at RATE: the cranks 0.5 s after."""
    m = CMachine(None, seed=seed)
    host = Host(m.plant.rig, 800.0)
    m.calibrate_host(host)
    truth = np.array(host.cal, float)
    run = Runner(host, m)
    run.advance(
        m.plant.t + 4.0
    )  # (the fixture's supply is on at the boot; its drives take 3.1-3.3 s to power up, #576)
    vt = VT.VisionTrim(
        real_live(_session(host), lambda m: None), clock=lambda: m.plant.t
    )  # (a real session's trim commits through live.stops)
    vt.set_on(follow)
    rng = np.random.default_rng(seed)
    host.mode = Follow(lambda t: [0, 0, 0, 0, 0, 10 * np.sin(np.pi * min(t, 2.0) / 2)], 1.0)
    t0, t, knocked = m.plant.t, m.plant.t, False
    while t < t0 + 2.5:
        t += 1 / RATE
        run.advance(t)
        cal = np.array(host.cal, float)
        if knock is not None and not knocked and t - t0 >= 0.3:
            cal[2] += np.radians(knock)  # the crank slipped on its shaft: the host's zero error is off by it
            host.cal, knocked = cal, True
        e = np.degrees(truth - cal) + rng.normal(0, noise, 6)
        vt.consume(_row(m.plant.t, e), source=vt.live.session)
    return np.degrees(m.plant.cranks()[0] - m.plant.q0), vt


def test_a_knocked_leg_is_brought_back_by_the_camera_during_a_move():
    plain, _ = _sweep(None, follow=False)
    knocked, _ = _sweep(4.0, follow=False)
    healed, vt = _sweep(4.0, follow=True)
    assert abs((knocked - plain)[2]) > 3.5  # (unhealed: the leg stays off by the knock)
    assert np.abs(healed - plain).max() < 0.15
    assert vt.counts["applied"] >= 1 and all(2 in ev["legs"] for ev in vt.events if "why" not in ev)


def test_noise_alone_trims_nothing():
    _, vt = _sweep(None, follow=True, noise=0.15)
    assert vt.counts["estimates"] > 3 and vt.counts["applied"] == 0


def _vt(monkeypatch):
    calls = []
    monkeypatch.setattr(
        caltrim, "trim", lambda live, leg, deg, origin=None, epoch=None, *, source=None: calls.append((leg, deg))
    )  # (the real signature: the origin and the admission epoch)
    clock = [0.0]
    vt = VT.VisionTrim(live_stub(session=session_stub()), clock=lambda: clock[0])
    vt.set_on(True)
    return vt, calls, clock


def test_rows_exposed_before_an_increment_wait_and_untrusted_rows_are_not_counted(monkeypatch):
    vt, calls, clock = _vt(monkeypatch)
    for k in range(VT.N):
        vt.consume(_row(1.0 + k * 0.01, [1.0, 0, 0, 0, 0, 0]), source=vt.live.session)
    assert calls == [(0, pytest.approx(-1.0))]
    clock[0] = 2.0  # (the increment's instant: what came before it is measured against the old zero)
    vt._estimate(
        np.tile([1.0, 0, 0, 0, 0, 0], (VT.N, 1)), 0, vt.live.session
    )  # (one more, at clock 2.0; the stop count it was batched under)
    n = len(calls)
    for _ in range(VT.N):
        vt.consume(_row(2.0 + VT.SETTLE / 2, [1.0, 0, 0, 0, 0, 0]), source=vt.live.session)  # inside SETTLE
        vt.consume(_row(2.5, [1.0, 0, 0, 0, 0, 0], trusted=False), source=vt.live.session)
    assert len(calls) == n and vt.counts["used"] == VT.N


def test_a_slip_of_any_size_the_rows_agree_on_is_applied(monkeypatch):
    vt, calls, _ = _vt(monkeypatch)
    for _ in range(VT.N):
        vt.consume(_row(1.0, [-18.1, 0, 0, 0, 0.5, 0]), source=vt.live.session)
    assert calls == [(0, pytest.approx(18.1)), (4, pytest.approx(-0.5))]
