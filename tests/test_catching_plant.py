"""Heave strokes and oracle catches on the plant (catching/stroke.py, oracle.py): host + virtual machine + MuJoCo."""

import math

import pytest

from catching.oracle import catch
from catching.stroke import stroke
from catching.traj import G_MM


def test_stroke_tracks_the_cruise():
    r = stroke(500.0)
    assert r["v_cruise_mean"] == pytest.approx(500.0, rel=0.02)
    assert r["track_mm"] < 0.5


def test_a_still_plate_bounces_at_e():
    r = catch("still", math.sqrt(2 * G_MM * 40.0), "golf")
    assert r["touches"] == 0 and not r["docked"]
    assert 0.70 ** 2 * 40 < r["hop_mm"] < 0.80 ** 2 * 40  # e 0.80 set, the servo-held plate yields a little


def test_the_oracle_docks_a_100_mm_drop():
    r = catch("catch", math.sqrt(2 * G_MM * 100.0), "golf")
    assert r["docked"] and r["touches"] >= 1
    # held plate: 61 mm; the open-loop dock at ~0.75 m/s leaves 2–3 mm (its lead ±1 ms moves it 0.7–2.8)
    assert r["hop_mm"] < 4.0 and r["z_min"] >= -15.0
    assert r["touch_v_rel"][0] < r["v_imp"]  # the plate went down into touch 1
