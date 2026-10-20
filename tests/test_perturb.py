"""balance/perturb.py: the truth off the nominal (the calibration sweeps' knobs)."""

import json
from dataclasses import fields
from pathlib import Path

import numpy as np
import pytest

from balance.ball import BALLS
from balance.camera import Camera
from balance.perturb import Perturb, host_camera, parse, truth_ball

RIG = json.loads((Path(__file__).resolve().parent.parent / "web" / "assets" / "rig.json").read_text())


def test_parse_reads_known_fields_and_refuses_the_rest():
    assert parse("") == Perturb() and parse("kp=1.2,stamp_ms=-5") == Perturb(kp=1.2, stamp_ms=-5.0)
    with pytest.raises(ValueError, match="not a Perturb field"):
        parse("kq=1")


def test_nothing_moved_is_the_nominal_object_and_a_move_is_a_new_ball():
    g = BALLS["golf"]
    assert truth_ball(g, Perturb()) is g  # the plant certifies caps for a ball of BALLS
    t = truth_ball(g, Perturb(ball_k=1.3, ball_mass=1.2, roll=3))
    assert (t.k, t.mass, t.roll) == pytest.approx((g.k * 1.3, g.mass * 1.2, g.roll * 3)) and t.radius == g.radius


def test_the_hosts_camera_is_the_truths_shifted_and_tilted():
    cam = Camera(RIG)
    assert host_camera(cam, Perturb()) is cam
    h = host_camera(cam, Perturb(cam_mm=3.0, cam_deg=1.0))
    assert h.eye - cam.eye == pytest.approx([3.0, 0.0, 0.0])
    assert np.degrees(np.arccos(h.dir @ cam.dir)) == pytest.approx(1.0) and abs(h.dir @ h.up) < 1e-12
    assert cam.eye is not h.eye and set(f.name for f in fields(Perturb)) >= {"kp", "kv", "td", "j0"}
