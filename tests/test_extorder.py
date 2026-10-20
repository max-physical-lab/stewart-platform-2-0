"""The flight filter's observation order (host/flightobs.py): replays, the log's trim, a told state; no plant."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from balance.ball import BALLS
from balance.camera import Camera
from host.flight import Flight, FlightSpec

ASSETS = Path(__file__).resolve().parent.parent / "web" / "assets"


def flight(spec=FlightSpec()):
    c = Camera(json.loads((ASSETS / "rig.json").read_text()))
    return Flight(c, BALLS["golf"], lambda t: (c.center[2] + c.plate_top - 800.0, 0.0), spec)


def _rays(p, t, cam):
    o = np.array([[700.0, 0, 300.0], [-350.0, 600.0, 300.0]])[cam]
    d = (p - o) / np.linalg.norm(p - o)
    return t, o, d, 4e-4


def test_a_replay_does_not_count_the_forgetting_twice_and_keeps_told_state():
    f = flight()
    f.keep(0.12)
    p = np.array([0.0, 0.0, 600.0])
    f.ray(*_rays(p, 0.0, 0))
    f.ray(*_rays(p, 0.01, 1))
    base = f.resets
    f.ray(*_rays(p, 0.40, 0))  # 0.39 s after the last sighting: forgotten, a new flight
    assert f.resets == base + 1
    f.ray(*_rays(p, 0.39, 1))  # late: put back before it; the same flight is forgotten once, not twice
    assert f.resets == base + 1
    f.frozen = True
    f.ray(*_rays(p, 0.401, 1))
    assert f.frozen


def test_the_log_is_trimmed_while_there_is_no_fix():
    f = flight()
    f.keep(0.12)
    p = np.array([0.0, 0.0, 600.0])
    for k in range(400):  # one camera only: never a fix
        f.ray(*_rays(p, 0.005 * k, 0))
    assert f.x is None and f._log is not None and len(f._log) <= 0.12 / 0.005 + 2


def test_an_observation_older_than_a_told_state_is_dropped_not_applied_late():
    f = flight()
    f.keep(0.12)
    f.seed(1.0, [0.0, 0.0, 600.0], [0.0, 0.0, -1000.0], 0.5, 2.0, 5)
    x0, P0, t0 = f.x.copy(), f.P.copy(), f.t  # pyright: ignore[reportOptionalMemberAccess]
    f.ray(*_rays(np.array([0.0, 0.0, 700.0]), 0.5, 0))
    assert f.t == t0 and np.array_equal(f.x, x0) and np.array_equal(f.P, P0)  # pyright: ignore[reportArgumentType]
