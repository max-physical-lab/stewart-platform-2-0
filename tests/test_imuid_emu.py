"""host/cal/imuid.py against the emulated ESP's own lines (host/emu/espwire.py) with a hidden mount and bias: the sim's sensor, not imusim's, as the truth.

The emulated ESP's lines are sampled at its 200 Hz over the synthetic plate's poses (the plate's pose is what the emulator's plant gives it), parsed
back through host/sense/imumount.py `parse` as the hub's tap does, and the encoders' motions are those poses. What the identification says about the board's
lean must be the `axes` the wire was built with: so the SIM's sensor model and the identification agree on the frame (the sensor's axes are the columns)."""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest
from scipy.spatial.transform import Rotation

from host.cal import imuid
from host.cal import imudyn as D
from host.emu import espwire as E
from host.emu import imusim as S
from host.sense import imumount as IM

TURN_DEG = [1.5, -2.0, 1.0]  # the hidden board's turn from the CAD's, about the CAD board's own axes
BIAS_G = np.array([0.02, -0.03, 0.146])
HZ = 200.0


@pytest.fixture(scope="module")
def A_cad():
    return IM.candidates(IM.plate_frame())[0]


def _run(A, seed: int, secs: float = 40.0):
    """One run: (encoder times, poses, sample times, f, w) of an emulated ESP built on axes `A`, over `S.trajectory`."""
    tf = np.arange(0, secs + 1.0, 1e-3)
    pf = S.trajectory(tf, seed=seed)
    p = SimpleNamespace(
        t=0.0, plant=SimpleNamespace(pose=lambda: np.array([np.interp(p.t, tf, pf[:, j]) for j in range(6)]))
    )
    wire = E.EspWire(
        SimpleNamespace(world=SimpleNamespace(p=p)), seed=seed, axes=A, lever=IM.plate_frame().r, bias_g=BIAS_G
    )
    ts, fs, ws = [], [], []
    for k in range(int((secs - 0.5) * HZ)):
        t = 0.5 + k / HZ
        p.t = t
        s = IM.parse(wire.sample(t), IM.RESET)
        assert s is not None
        ts.append(t)
        fs.append(s[0])
        ws.append(s[1])
    te = np.arange(0, secs, 0.005)
    pe = np.column_stack([np.interp(te, tf, pf[:, j]) for j in range(6)])
    return te, pe, np.array(ts), np.array(fs), np.array(ws)


@pytest.fixture(scope="module")
def ident(A_cad):
    A = A_cad @ Rotation.from_rotvec(np.radians(TURN_DEG)).as_matrix()
    ms, ts, fs, ws, at = [], [], [], [], 0.0
    for seed in (2, 3, 4):
        te, pe, t, f, w = _run(A, seed)
        ms.append(D.motion(te + at, pe))
        ts.append(t + at)
        fs.append(f)
        ws.append(w)
        at += te[-1] + 5.0
    return imuid.identify(ms, np.concatenate(ts), np.concatenate(ws), np.concatenate(fs), A_cad)


def test_the_emulated_sensors_hidden_mount_is_the_lean_the_identification_reports(ident, A_cad):
    want = np.degrees(A_cad @ np.radians(TURN_DEG))
    b = ident["lean"]["board_deg"]
    got = np.array([b["about_plate_x"], b["about_plate_y"], b["about_plate_z"]])
    assert got == pytest.approx(want, abs=0.3)
    assert np.all(np.abs(got - want) < 3 * np.array(ident["lean"]["board_sd_deg"]))
    assert ident["gate"]["pass"], ident["gate"]["why"]


def test_the_emulated_sensors_hidden_bias_is_the_accelerometers_across_gravity(ident):
    s = ident["static"]
    assert np.array(s["bias_g"])[1:] == pytest.approx(
        BIAS_G[1:], abs=0.006
    )  # (the axis along gravity trades with its gain: not asserted)
    assert np.array(s["level_deg"]) == pytest.approx([0.0, 0.0], abs=0.3)  # (the emulated plant's base is level)
