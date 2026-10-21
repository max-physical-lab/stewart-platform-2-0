"""catching/worlderr.py: the calibration errors reach the world (the plant, the machine's zeros, the camera that sees)
and not the host's nominal camera; the draws are paired across σ."""

from __future__ import annotations

import numpy as np

from balance.ball import BALLS
from balance.sensor import Sensor
from catching import worlderr
from catching.stroke import sensed
from catching.worlderr import NOMINAL, WorldErr


def test_parse_and_tag():
    w = WorldErr.parse("j0=2,zero=0.5,cam_mm=1")
    assert w == WorldErr(j0=2.0, zero=0.5, cam_mm=1.0)
    assert w.tag() == "-j02-zero0.5-cam_mm1"
    assert WorldErr.parse("") == NOMINAL and NOMINAL.tag() == ""


def _world(err: WorldErr, seed: int = 3):
    p, sim, _, sensor, _ = sensed(BALLS["golf"], seed=seed, level=(0.5, -0.3))
    assert isinstance(sensor, Sensor)
    cam = sensor.cam
    worlderr.apply(err, p, sim, sensor, (0.5, -0.3), seed)
    return p, sim, cam, sensor


def test_applies_to_the_world_only():
    p0, sim0, cam0, s0 = _world(NOMINAL)
    p, sim, cam, s = _world(WorldErr(j0=2.0, zero=1.0, z=1.0, cam_mm=2.0, cam_deg=0.5, t_ms=5.0))
    assert p.j0 == 2 * p0.j0 and s.spec.stamp == 0.005 and s0.spec.stamp == 0
    assert s0.cam is cam0 and s.cam is not cam  # the host keeps the nominal camera; the one that sees moved
    np.testing.assert_array_equal(cam.eye, cam0.eye)
    assert 0 < np.linalg.norm(s.cam.eye - cam.eye) < 20
    assert abs(np.degrees(np.arccos(np.clip(s.cam.dir @ cam.dir, -1, 1))) - 0) < 3
    np.testing.assert_allclose(s.cam.dir @ s.cam.up, 0, atol=1e-12)  # still a frame
    dz = sim.zero - sim0.zero
    assert np.all(np.abs(dz) > 0) and np.all(np.abs(dz) < np.radians(5))


def test_paired_across_sigma():
    _, sim0, _, _ = _world(NOMINAL)
    _, sim1, _, _ = _world(WorldErr(zero=0.5))
    _, sim2, _, _ = _world(WorldErr(zero=1.0))
    np.testing.assert_allclose(sim2.zero - sim0.zero, 2 * (sim1.zero - sim0.zero), rtol=1e-9, atol=1e-15)


def test_torque_raises_every_ceiling_the_kernel_reads():
    p0, _, _, _ = _world(NOMINAL)
    p, _, _, _ = _world(WorldErr(torque=2.0))
    for k in ("amax", "pacc", "pbrk"):
        assert p.servo_p[k] == 2 * p0.servo_p[k]
    assert p.bank is not None and p0.bank is not None
    assert not np.array_equal(p.bank.P, p0.bank.P)
    np.testing.assert_array_equal(np.asarray(p.servo_p["dq"][1]), 2 * np.asarray(p0.servo_p["dq"][1]))
