"""host/analysis/camtrack.py compare: the camera's crank angles against the encoders' recovers the camera's τ, each leg's constant, a step at
each reversal (τ refined with it: the hub's τ alone reads a 0.8° step as 0.68-0.72°), and a gain of 1 with full coherence where the motion is; a camera that sees 10 % more motion reads a gain of 1.1."""

import numpy as np
import pytest

from host.analysis import camtrack as CT

TAU, FPS = 0.07, 15.0


def _record(step_deg=0.0, scale=1.0, seed=0):
    rng = np.random.default_rng(seed)
    t = np.arange(0.0, 120.0, 0.002)
    f = 0.2 + (3.0 - 0.2) * t / t[-1]  # a chirp 0.2 -> 3 Hz, each leg its own phase
    q = np.column_stack([np.radians(5.0) * np.sin(2 * np.pi * np.cumsum(f) * 0.002 + k) for k in range(6)])
    read_at = CT.reader(t, q)
    exp = np.arange(1.0, 118.0, 1 / FPS)
    qe, ve = read_at(exp)
    const = np.radians(np.arange(6) - 2.5)
    theta = scale * qe + const + np.radians(step_deg / 2) * np.sign(ve) + rng.normal(0, np.radians(0.05), qe.shape)
    return exp + TAU, theta, read_at, np.degrees(const)


def test_tau_constants_and_full_coherence():
    t_recv, theta, read_at, const = _record()
    doc = CT.compare(t_recv, theta, read_at)
    assert doc["tau_hub"]["ok"] and doc["tau_s"] == pytest.approx(TAU, abs=1e-3)
    assert [x["const_deg"] for x in doc["legs"]] == pytest.approx(const.tolist(), abs=0.02)
    assert max(abs(x["step_deg"]) for x in doc["legs"]) < 0.05
    for row in doc["bands"]:
        for b in row:
            assert b["gain"] == pytest.approx(1.0, abs=0.02) and b["coherence"] > 0.98


def test_a_step_at_each_reversal_is_measured():
    t_recv, theta, read_at, _ = _record(step_deg=0.8)
    doc = CT.compare(t_recv, theta, read_at)
    assert [x["step_deg"] for x in doc["legs"]] == pytest.approx([0.8] * 6, abs=0.03) and doc["tau_s"] == pytest.approx(
        TAU, abs=1e-3
    )


def test_a_camera_that_sees_more_motion_reads_a_gain_above_one():
    t_recv, theta, read_at, _ = _record(scale=1.1)
    doc = CT.compare(t_recv, theta, read_at)
    assert all(b["gain"] == pytest.approx(1.1, abs=0.02) for row in doc["bands"] for b in row)


def test_no_motion_no_tau():
    t = np.arange(0.0, 60.0, 0.002)
    read_at = CT.reader(t, np.zeros((len(t), 6)))
    exp = np.arange(1.0, 58.0, 1 / FPS)
    doc = CT.compare(exp + TAU, np.zeros((len(exp), 6)), read_at)
    assert not doc["tau_hub"]["ok"] and "legs" not in doc
