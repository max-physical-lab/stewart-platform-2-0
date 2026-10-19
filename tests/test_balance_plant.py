"""The plant (balance/plant.py) against independent references (balance/validate.py).

Platform: the rigid model (mech/rigid.py, web/sim's in Python) fed the same
F5 stream moves the same way, to well under its own tracking error (~0.5 mm
in sway). Ball: analytic rolling, the restitution it was given, and rest.
Needs the built assets.
"""

import numpy as np
import pytest

import dataclasses
import json

from balance.ball import BALLS
from balance.control import pivot
from balance.plant import ASSETS, Plant
from balance.validate import SCENARIOS, bounce, cross_check, rest, roll
from host.host import Follow, Host
from host.machine import SimMachine
from host.runner import Runner

FLOOR = [0.02] * 3 + [0.01] * 3  # mm, deg: axes a scenario barely moves


@pytest.mark.parametrize("scenario", SCENARIOS)
def test_plant_moves_as_the_rigid_model(scenario, rig_json):
    r = cross_check(scenario)
    for what, part in (("scenario", r), ("approach", r["approach"])):  # about home; the way there from zero
        for k, (err, amp) in enumerate(zip(part["err_max"], part["amp"])):
            assert err <= max(0.01 * amp, FLOOR[k]), (scenario, what, k, err, amp)
    assert r["limited"] == 0, f"{scenario}: a joint range was active on {r['limited']} steps"


@pytest.mark.parametrize("ball", BALLS)
def test_ball_rolls_at_the_analytic_rate(ball):
    r = roll(ball)
    assert r["tilt"] == pytest.approx(5.0, abs=0.01)  # the servos hold the tilt
    assert r["a"] == pytest.approx(r["want"], rel=0.01)


@pytest.mark.parametrize("ball", BALLS)
def test_ball_bounces_near_its_restitution(ball):
    r = bounce(ball)
    # the golf ball (46 g) loses a little more to the servo-held plate
    assert r["e"] == pytest.approx(r["target"], abs=0.04)


@pytest.mark.parametrize("ball", BALLS)
def test_ball_stays_at_rest_on_the_level_plate(ball):
    r = rest(ball)
    assert r["drift"] < 0.05 and abs(r["gap"]) < 0.01


def test_ball_state_follows_a_moving_plate():
    # plate rocking (roll ±8°, 3 Hz) with the ball rolling on it, off-center
    p = Plant("golf")
    host = Host(p.rig)
    host.mode = Follow(lambda t: [0, 0, 0, 8 * np.sin(2 * np.pi * 3 * t), 0, 0])
    run = Runner(host, SimMachine(p))
    p.place_ball((40, 25))
    dt, rows = p.m.opt.timestep, []
    while p.t < 0.4:
        run.step()
        if p.t > 0.25:  # in full swing
            rows.append(p.ball_state())
    pos = np.array([r["pos"] for r in rows])
    vel = np.array([r["vel"] for r in rows])
    fd = (pos[2:] - pos[:-2]) / (2 * dt)  # relative velocity = d/dt of the plate-frame position
    assert np.abs(vel).max() > 50  # it is moving on the plate
    assert np.abs(fd - vel[1:-1]).max() < 0.01 * np.abs(vel).max()  # contact compliance jitters µm
    # rolling without slip: v = ω × (0, 0, r) relative to the plate
    r = p.ball.radius * 1e3
    w = np.array([s["spin"] for s in rows])
    roll_v = np.column_stack([w[:, 1] * r, -w[:, 0] * r])
    assert np.abs(roll_v - vel[:, :2]).max() < 0.02 * np.abs(vel).max() + 1


def test_an_unplaced_ball_stays_out_of_the_world():
    p = Plant("golf")
    p.advance(0.6)  # a free ball at its 1 m spawn point would have hit the plate by now
    assert p.d.ncon == 0 and abs(p.d.body("ball").xpos[2] - 1) < 1e-9


def test_the_tilt_cap_is_the_one_certified_about_this_balls_pivot():
    p = Plant("golf")
    rec = json.loads((ASSETS / "motion_space.json").read_text())["home"]["balance"]["balls"]["golf"]
    assert 0 < p.tilt_cap == rec["cap"]  # motion_space.json home.balance: the cap certified at home
    c = pivot(p)[2]
    assert p._certified_cap({"balls": {"golf": {"pivot": c + 5e-7, "cap": 9.0}}}) == 9.0
    with pytest.raises(RuntimeError, match="npm run space"):  # the ball changed since: its cap is not certified
        p._certified_cap({"balls": {"golf": {"pivot": c + 1e-3, "cap": 9.0}}})
    with pytest.raises(RuntimeError, match="no home.balance"):
        p._certified_cap(None)
    p.ball = dataclasses.replace(p.ball, radius=0.02)  # a caller's own ball: never certified
    assert p._certified_cap(None) is None
    p.ball = None
    assert p.tilt_cap is None


def test_a_plant_builds_before_its_caps_are_certified(tmp_path):
    """npm run space: python -m space space rewrites motion_space.json without home.balance,
    then balance/envelope.py builds plants to certify the caps."""
    assets = ASSETS
    for name in ("stewart.xml", "rig.json", "meshes"):
        (tmp_path / name).symlink_to(assets / name)
    data = json.loads((assets / "motion_space.json").read_text())
    del data["home"]["balance"]
    (tmp_path / "motion_space.json").write_text(json.dumps(data))
    p = Plant("golf", xml=tmp_path / "stewart.xml")
    assert pivot(p)[2] > 0
    with pytest.raises(RuntimeError, match="no home.balance"):
        _ = p.tilt_cap  # the property itself raises
