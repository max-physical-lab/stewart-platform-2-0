"""The host's catch: the closed-form flight, the fast planner, the flight estimator, one catch."""

from __future__ import annotations

import copy
import json
import time

import numpy as np
import pytest

from balance.ball import BALLS
from balance.camera import Camera
from catching import plan
from catching.machine import wait_z, z_range
from catching.oracle import A_PLAN, within
from catching.stroke import free_fall
from catching.traj import Path
from host.catch import HAND_HOP
from host.flight import Flight, FlightSpec

ASSETS = __import__("pathlib").Path(__file__).resolve().parent.parent / "web" / "assets"


@pytest.mark.parametrize("ball", ["golf", "pingpong"])
@pytest.mark.parametrize("z0,v0", [(100.0, 0.0), (30.0, -1500.0), (10.0, 2500.0)])
def test_the_closed_form_flight_is_the_rk4(ball, z0, v0):
    b = BALLS[ball]
    t, z, v = free_fall(z0, v0, b, t_max=0.6)
    zc, vc = plan.vertical(z0, v0, b, t)
    assert np.abs(zc - z).max() < 1e-3 and np.abs(vc - v).max() < 1e-2


@pytest.mark.parametrize("ball", ["golf", "pingpong"])
@pytest.mark.parametrize("h", [20.0, 100.0, 1000.0])
def test_a_replan_is_fast_and_within_every_limit(ball, h):
    b, z0 = BALLS[ball], wait_z()
    t, zb, vb = plan.flight(z0 + h, 0.0, b, 0.0)
    path = Path(z0, 0.0).cruise(0.03)
    events: list = []
    plan.warm()  # the kernels compiled or loaded, as the host's build does (the first call's cost isn't a replan's)
    t0 = time.perf_counter()
    plan.replan(path, t, zb, vb, b, events)
    assert time.perf_counter() - t0 < 0.5  # oracle.replan: 1.4–6.8 s (this: ~1 ms quiet)
    assert events[-1]["kind"] in ("dock", "touch") and within(path, 0.03)
    _, (z, _, a) = path.span(0.0)
    assert z_range()[0] <= z.min() and z.max() <= z_range()[1] and np.abs(a).max() <= 1.01 * A_PLAN


def test_a_low_drop_is_docked_with_no_impact():
    """A 3 mm drop (at A_PLAN = A_TRACK/2 a dock is reached from rest up to ~4 mm; a 10 mm one is touched first)."""
    b, z0 = BALLS["golf"], wait_z()
    t, zb, vb = plan.flight(z0 + 3.0, 0.0, b, 0.0)
    path = Path(z0, 0.0)
    events: list = []
    plan.replan(path, t, zb, vb, b, events)
    ev = events[-1]
    assert ev["kind"] == "dock"
    assert path.at(ev["t"]) == pytest.approx(np.interp(ev["t"], t, zb), abs=1e-6)
    assert path.at(ev["t"], 1) == pytest.approx(np.interp(ev["t"], t, vb), abs=1e-3)


def test_a_hold_is_planned_from_a_cut_at_rest():
    """A cut's end state is its polynomial's (~1e-13 at rest): still rest enough to hold from, never a
    start before the cut (catching/oracle.py starts, STILL)."""
    from catching.oracle import path_until, starts, try_hold as oracle_hold
    rise = Path(37.2, 0.0).to(0.5, (85.0, 0, 0))  # (a rise whose end keeps its roundoff: to 25 it is exactly 0)
    cut = path_until(rise, 0.8)
    assert cut.state[1] != 0.0 and all(p0.t >= cut.t for p0 in starts(cut, 2.0, rise))
    t, zb, vb = plan.flight(wait_z() + 200.0, 0.0, BALLS["golf"], 0.8)
    for hold in (plan.try_hold, oracle_hold):
        assert hold(copy.deepcopy(cut), t, zb, rise) is not None


def _frames(cam, ball, p0, v0, ts, R, rng, sigma=(0.3, 0.5)):
    """Synthetic frames of a free flight (catching/flight.py's model) through the camera."""
    from catching.flight import fly
    t, ps, _ = fly(np.asarray(p0) * 1e-3, np.asarray(v0) * 1e-3, ball, dt=1e-4, t_max=ts[-1] + 1e-3)
    out = []
    for tk in ts:
        p = ps[int(round(tk / 1e-4)), 0] * 1e3
        px = cam.project(p, R) + rng.normal(0, sigma[0], 2)
        d = cam.diameter(p, R, ball.radius * 1e3) + rng.normal(0, sigma[1])
        out.append((type("F", (), {"t": tk, "px": px, "d_px": d})(), p))
    return out


def test_the_flight_estimate_converges_on_a_free_flight():
    rig = json.loads((ASSETS / "rig.json").read_text())
    cam, ball, R = Camera(rig), BALLS["golf"], np.eye(3)
    top = cam.center[2] + cam.plate_top + wait_z()
    f = Flight(cam, ball, lambda t: (top - 500.0, 0.0), FlightSpec(px=0.3, d_px=0.5))
    p0, v0 = np.array([20.0, -10, top + 300]), np.array([100.0, 0, -500])
    frames = _frames(cam, ball, p0, v0, np.arange(0, 0.12, 1 / 120), R, np.random.default_rng(0))
    for fr, _ in frames:
        f.frame(fr, R)
    est, truth = f.at(frames[-1][0].t), frames[-1][1]
    err = est["pos"] - truth
    assert abs(err[2]) < 3 * est["sigma_z"] + 0.5 and np.abs(err[:2]).max() < 2.0
    assert est["sigma_vz"] < 80.0 and not est["bounces"]


def test_the_estimate_bounces_off_the_plate_and_lands():
    rig = json.loads((ASSETS / "rig.json").read_text())
    cam, ball = Camera(rig), BALLS["golf"]
    top = cam.center[2] + cam.plate_top + wait_z()
    f = Flight(cam, ball, lambda t: (top, 0.0))
    f.x, f.P, f.t, f.n = np.array([0, 0, top + ball.radius * 1e3 + 20.0, 0, 0, 0]), np.eye(6), 0.0, 3
    est = f.at(0.1)  # down 20 mm (63.9 ms, 626 mm/s), up at e·626 (back at 166 ms)
    assert est["bounces"] == 1 and est["vel"][2] > 0
    f.x[2] = top + ball.radius * 1e3 + 0.02  # a 0.02 mm drop: slower than `seat`
    assert f.at(0.1)["landed"]


@pytest.mark.slow  # 18 s in the merge gate (test:changed 6f5f464, load ~12); the whole suite runs it
def test_the_host_catches_a_drop_and_hands_it_to_balance():
    from catching.trial import run
    m, _ = run({"xy": [20.0, -10.0], "height": 30.0, "v": [50.0, 0, 0]}, "golf", seed=1)
    assert not m["lost"] and m["handoff"] is not None and m["handoff"] <= 0.3
    assert m["hop"] < HAND_HOP and m["plan_acc_max"] <= 1.01 * A_PLAN and not m["tripped"] and m["jumps"] == 0


def test_once_the_ball_is_gone_the_plate_waits_for_the_next():
    from catching.trial import setup
    p, runner, catch, _ = setup("golf", seed=2)
    runner.advance(p.t + 0.8)
    for n in (1, 2):
        p.place_ball([10.0, 0.0], 25.0)
        t0 = p.t
        tilt, step = runner.host.setpoint[3:5].copy(), 0.0
        while (len(catch.hand_offs) < n or p.t < catch.hand_offs[-1] + 0.05) and p.t < t0 + 2.0:
            runner.step()
            step, tilt = max(step, np.abs(runner.host.setpoint[3:5] - tilt).max()), runner.host.setpoint[3:5].copy()
        assert len(catch.hand_offs) == n and step < 0.5  # deg per tick: Balance starts level, its clock now
        p.park_ball()  # taken away: Balance forgets it, levels the plate, Catch rises to wait again
        t0 = p.t
        while catch.handed is not None and p.t < t0 + 2.0:
            runner.step()
        runner.advance(p.t + catch.spec.rise + 0.1)
        assert catch.state(p.t)["phase"] == "waiting" and catch.state(p.t)["caught"] == n
        assert abs(runner.host.setpoint[2] - catch.spec.z_wait) < 1e-6


def test_replans_faster_than_they_take_effect_keep_the_setpoint_continuous():
    """Frames 8.3 ms apart, plans in force 10 ms after theirs: a plan cut from a pending one takes
    over when that one would have (gates stage 0 #7: the setpoint jumped 7 mm in a tick, 43 in 20 ms)."""
    from dataclasses import replace
    from balance.sensor import CameraSpec
    from catching.machine import heave_cap
    from catching.trial import WARMUP, setup
    b = BALLS["pingpong"]
    truth = replace(b, restitution=b.restitution + 0.048, mu=b.mu * 1.457, cd=b.cd * 0.86)
    cam = CameraSpec(latency=0.0392, noise_px=0.94, noise_d_px=0.94)
    p, runner, catch, _ = setup("pingpong", truth, cam, seed=7, level=(1.17, 0.967))
    runner.advance(p.t + catch.spec.rise + WARMUP)
    p.place_ball([38.44, 33.86], 39.04, [-137.3, 102.9, 0.0])
    t0, z, steps, tilt = p.t, [], [], 0.0
    while p.t < t0 + 1.0:
        runner.step()
        if not z or runner.host.setpoint[2] != z[-1]:
            z.append(runner.host.setpoint[2])
        tilt = max(tilt, np.abs(runner.host.setpoint[3:5]).max())
    steps = np.abs(np.diff(z))
    assert steps.max() <= 1.05 * float(heave_cap(np.array(z)).max()) / runner.host.rate + 0.05
    assert catch.stats["plans"] > 5


def test_balance_reads_no_ball_in_the_air_onto_the_plate():
    """A throw still up in the air is not a ball on the plate (Pitcher's phantom: read onto the plate,
    140 mm out, the balancer tilted to its cap): its sighting is kept, not read."""
    from types import SimpleNamespace
    from balance.sensor import Frame
    from host.modes import AIR_MM, Balance
    rig = json.loads((ASSETS / "rig.json").read_text())
    cam, r = Camera(rig), BALLS["golf"].radius * 1e3
    R, x = np.eye(3), cam.center + np.array([0.0, 0, 30])
    host = SimpleNamespace(setpoint=np.array([0.0, 0, 30, 0, 0, 0]), belief=lambda t: (R, x))
    bal = Balance(lambda t, est: np.zeros(6), BALLS["golf"].k, r, cam, base=host.setpoint)

    def sight(t, xy, h):
        p = x + np.array([*xy, cam.plate_top + r + h])
        return Frame(t, t, cam.project(p, R), np.zeros(2), d_px=cam.diameter(p, R, r))

    for i, h in enumerate((2000.0, 300.0, 3 * AIR_MM / 2)):
        bal.frame(sight(0.01 * i, (140.0, 0.0), h), host)
        assert bal.est.x is None and bal.seen is not None and bal.seen.px is not None and bal.seen.xy is None
    bal.frame(sight(0.05, (40.0, 10.0), 0.0), host)  # on the plate: read there
    assert bal.seen is not None and bal.seen.xy is not None
    assert np.allclose(bal.seen.xy, [40.0, 10.0], atol=0.5) and bal.est.x is not None


def test_the_frames_tilt_cap_is_the_glides_after_the_hand_off():
    from types import SimpleNamespace
    from typing import cast

    from host.catch import GLIDE_NEAR, GLIDE_RAMP, Catch, CatchSpec
    from host.modes import Balance
    c = Catch.__new__(Catch)
    c.spec, c.base, c.handed = CatchSpec(), np.array([0, 0, 30.0, 0, 0, 0]), None
    pol = SimpleNamespace(spec=SimpleNamespace(tilt_max=12.0))
    c.balance = cast("Balance", SimpleNamespace(base=np.array([0, 0, 0.0, 0, 0, 0]), policy=pol))  # only what tilt_cap reads
    assert c.tilt_cap(12.0) == 12.0  # before the hand-off: the balancer's own
    c.handed = 1.0
    for below, want in ((30.0, c.spec.glide_tilt), (GLIDE_NEAR, 12.0), (GLIDE_NEAR + GLIDE_RAMP / 2, 7.5)):
        c.balance.base[2] = c.base[2] - below
        assert c.tilt_cap(12.0) == pytest.approx(want)
    assert c.tilt_cap(5.0) == 5.0  # never above the frame's own cap
