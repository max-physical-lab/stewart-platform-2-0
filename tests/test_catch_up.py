"""host/rules/streambudget.py catch_up: the drives' catch-up H(t) against six fitted servos (hwc/motor/emu/servo.py), and the
overshoot of the normalized step response over the workspace (the peak the stream budget must room for)."""

import numpy as np

from host.rules.dynamics import Dynamics
from host.machine.machine import ACC
from host.rules.streambudget import catch_up
from hwc.motor.emu.servo import Servo, load


def _jr(dyn: Dynamics, pose) -> np.ndarray:
    """The motor-side inertia of the legs' coupled loop, per_torque·M/N as host/rules/plan.py budget() forms it (its chatter
    term needs the delivery asset, which this test does not read)."""
    N, eta, j0 = dyn.drive["ratio"], dyn.drive["efficiency"], dyn.j0
    return dyn.model(pose)["M"] / (eta * N * j0) / N


def test_the_catch_up_is_the_drives_own(rig_json):
    dyn = Dynamics(rig_json)
    pose = [20, 20, 30, 10, -10, 15]  # an off-center pose: the legs' loops couple
    p = load()[0]
    (V, y) = catch_up(dyn.servo, _jr(dyn, pose))
    H = np.einsum("ik,tk,jk->tij", V, y, V)
    for acc in ([300, -200, 150, 0, -250, 100], [1, 1, 1, 1, 1, 1]):
        acc, dt = np.array(acc, float), p["dt"]
        drives = [Servo(dict(p), td=0.0) for _ in acc]
        th, om, alpha = np.zeros(6), np.zeros(6), []
        Jr = _jr(dyn, pose)
        for i in range(int(0.1 / dt)):  # three periods of the slowest mode
            t = i * dt
            for k, d in enumerate(drives):
                d.command(t, acc[k] * t * t / 2, 1e9, ACC)
            al = np.array([d.step(t, th[k], om[k]) for k, d in enumerate(drives)])
            alpha.append(al)
            om = om + np.linalg.solve(Jr, al) * dt
            th = th + om * dt
        want = np.abs(H @ (Jr @ acc)).max(axis=0)
        assert np.allclose(np.abs(alpha).max(axis=0), want, rtol=0.01), (np.abs(alpha).max(axis=0), want)


def test_the_catch_up_overshoots_its_steady_command_by_a_measured_peak_over_the_workspace(rig_json, motion_space_json):
    dyn = Dynamics(rig_json)
    corners = [e["at"][k] for e in motion_space_json["extents"] for k in ("min", "max")]
    peaks = [float(catch_up(dyn.servo, _jr(dyn, pose))[1].max()) for pose in [[0] * 6, *corners]]
    lo, hi = min(peaks), max(peaks)
    assert 1.37 <= lo and hi <= 1.68, (lo, hi)  # measured 2026-12-01 (felix): 1.379 … 1.674
