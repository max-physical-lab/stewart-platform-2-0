"""Heave strokes and oracle catches on the plant (catching/stroke.py, oracle.py): host + virtual machine + MuJoCo."""

import math

import pytest

from catching.machine import z_range
from catching import oracle
from catching.oracle import A_TRACK, catch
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


def test_the_oracle_docks_a_100_mm_drop(monkeypatch):
    monkeypatch.setattr(oracle, "A_PLAN", A_TRACK)  # Part A's oracle, at the accel it was studied at (at Catch's
    # A_TRACK/2 it finds no dock, touch or hold after its first touch of a 100 mm drop: docs/catching.md §2.1)
    r = catch("catch", math.sqrt(2 * G_MM * 100.0), "golf")
    assert r["docked"] and r["touches"] >= 1
    # the open-loop dock lands at ~90 mm/s (held plate: 1.4 m/s); the drives' jitter around −g at ~0.7 m/s
    # then bounces it ~4 mm (3.8 on the soft bolt welds, 4.1 rigid: their series spring took some; held plate: 61 mm)
    assert r["land_v_rel"] < 150 and r["hop_mm"] < 5.0 and r["z_min"] >= z_range()[0] - 0.4  # (its tracking)
    assert r["settle"] is not None and r["settle"] < 0.5
    assert r["touch_v_rel"][0] < r["v_imp"]  # the plate went down into touch 1


def test_a_stroke_moves_a_rolling_ball_but_keeps_its_speed():
    from catching.authority import run
    c, s = run("golf", 0.0), run("golf", 30.0)
    assert s["v_after"] == pytest.approx(c["v_after"], rel=0.03)  # no momentum from a rest-to-rest stroke
    assert s["x_after"] - c["x_after"] == pytest.approx(-30.0 / (1 + s["k"]), rel=0.05)  # it moved −L/(1+k)
