"""The plant (plant/plant.py) against independent references (evals/validate.py).

Platform: the rigid model (mech/rigid.py, the deleted JS twin's in Python) fed the same
F5 stream moves the same way, to well under its own tracking error (~0.5 mm
in sway). Ball: analytic rolling, the restitution it was given, and rest.
Needs the built assets.
"""

import numpy as np
import pytest

import dataclasses
import json
import re

from hw.ball import BALLS
from plant.ballbody import pivot
from plant.plant import ASSETS, Plant
from evals.validate import RIGID_SPEED, SCENARIOS, bounce, cross_check, rest, roll
from kin.crank import CrankIK

FLOOR = [0.02] * 3 + [0.01] * 3  # mm, deg: axes a scenario barely moves


@pytest.mark.parametrize("scenario", SCENARIOS)
def test_plant_moves_as_the_rigid_model(scenario):
    r = cross_check(scenario)
    for what, part in (("scenario", r), ("approach", r["approach"])):  # about home; the way there from zero
        for k, (err, amp) in enumerate(zip(part["err_max"], part["amp"], strict=True)):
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
    # (the plate driven with an F5 to every drive each 800 Hz tick, no firmware between, as evals/validate.py replay: what is checked
    # is the plant's ball; the C firmware's F5 holds jerk the plate enough to hop the ball 37 % of the steps, the delivery's own story)
    p = Plant("golf")
    ik, q, every = CrankIK(p.rig), p.q0, round(1 / 800 / p.m.opt.timestep)
    p.place_ball((40, 25))
    rows, ts = [], []
    while p.t < 0.4:
        if p.s % every == 0:
            q = ik.solve([0, 0, 0, 8 * np.sin(2 * np.pi * 3 * p.t), 0, 0], q)
            p.f5(p.ratio * (q - p.q0), RIGID_SPEED, 0)
        p.step()
        if p.t > 0.25 and not p.mr.lag():  # in full swing; MuJoCo's own states (within a macro reads are carried)
            rows.append(p.ball_state())
            ts.append(p.t)
    pos = np.array([r["pos"] for r in rows])
    vel = np.array([r["vel"] for r in rows])
    t = np.array(ts)
    fd = (pos[2:] - pos[:-2]) / (t[2:] - t[:-2])[:, None]  # relative velocity = d/dt of the plate-frame position
    assert np.abs(vel).max() > 50  # it is moving on the plate
    assert np.abs(fd - vel[1:-1]).max() < 0.01 * np.abs(vel).max()  # contact compliance jitters µm
    # rolling without slip: v = ω × (0, 0, r) relative to the plate
    assert p.ball is not None
    r = p.ball.radius_mm
    w = np.array([s["spin"] for s in rows])
    roll_v = np.column_stack([w[:, 1] * r, -w[:, 0] * r])
    assert np.abs(roll_v - vel[:, :2]).max() < 0.02 * np.abs(vel).max() + 1


def test_an_unplaced_ball_stays_out_of_the_world():
    p = Plant("golf")
    p.advance(0.6)  # a free ball at its 1 m spawn point would have hit the plate by now
    assert p.d.ncon == 0 and abs(p.d.body("ball").xpos[2] - 1) < 1e-9


def test_the_tilt_cap_is_the_one_certified_about_this_balls_pivot(motion_space_json):
    p = Plant("golf")
    rec = motion_space_json["home"]["balance"]["balls"]["golf"]
    assert p.tilt_cap is not None and 0 < p.tilt_cap == rec["cap"]  # motion_space JSON home.balance: the cap certified at home
    c = pivot(p)[2]

    def balls(pivot=c, cap=9.0, cone=9.0, sampled=9.03):
        return {"balls": {"golf": {"pivot": pivot, "cap": cap, "sampled": sampled, "cone": {"cap_certified": cone}}}}

    assert p._certified_cap(balls(c + 5e-7)) == 9.0
    with pytest.raises(RuntimeError, match="npm run space"):  # the ball changed since: its cap is not certified
        p._certified_cap(balls(c + 1e-3))
    with pytest.raises(RuntimeError, match="control.envelope"):  # sampled between azimuths only: over the cone it covers
        p._certified_cap({"balls": {"golf": {"pivot": c, "cap": 9.0}}})
    for bad in (balls(cone=8.9), balls(sampled=8.99), balls(cap=0.0, cone=0.0)):  # not the cone's cap, above the sampled, none
        with pytest.raises(RuntimeError, match="certified cap"):
            p._certified_cap(bad)
    with pytest.raises(RuntimeError, match="no home.balance"):
        p._certified_cap(None)
    assert p.ball is not None
    p.ball = dataclasses.replace(p.ball, radius=0.02)  # a caller's own ball: never certified
    assert p._certified_cap(None) is None
    p.ball = None
    assert p.tilt_cap is None


NEEDS_ASSETS = pytest.mark.skipif(not (ASSETS / "stewart.xml").exists(), reason="built assets absent: run npm run assets")


@NEEDS_ASSETS
def test_a_plant_builds_before_its_caps_are_certified(tmp_path):
    """npm run space: python -m space space rewrites motion_space JSON without home.balance,
    then control/envelope.py builds plants to certify the caps."""
    assets = ASSETS
    for name in ("stewart.xml", "rig.json", "catalog.json", "joint_limits.json", "collision.npz", "meshes"):
        (tmp_path / name).symlink_to(assets / name)
    data = json.loads((assets / "motion_space.json").read_text())
    del data["home"]["balance"]
    (tmp_path / "motion_space.json").write_text(json.dumps(data))
    p = Plant("golf", xml=tmp_path / "stewart.xml")
    assert pivot(p)[2] > 0
    with pytest.raises(RuntimeError, match="no home.balance"):
        _ = p.tilt_cap


def _assets(tmp_path, signature):
    """A copy of the built assets' model and motion space, the motion space's signature changed in both files; the rest linked."""
    for name in ("rig.json", "catalog.json", "joint_limits.json", "collision.npz", "meshes"):
        (tmp_path / name).symlink_to(ASSETS / name)
    xml, data = (ASSETS / "stewart.xml").read_text(), json.loads((ASSETS / "motion_space.json").read_text())
    xml, n = re.subn(r'name="motion_space" data="[^"]*"', f'name="motion_space" data="{signature}"', xml)
    assert n == 1
    data["signature"] = signature
    (tmp_path / "stewart.xml").write_text(xml)
    (tmp_path / "motion_space.json").write_text(json.dumps(data))
    return tmp_path / "stewart.xml"


@NEEDS_ASSETS
def test_a_plant_refuses_a_motion_space_older_than_the_assets_beside_it(tmp_path):
    """motion_space JSON and the model agree with each other (space/constrain.py wrote one from the other)
    but not with the rig, catalog and joint tables they were computed for: SEARCH, CLEAR or ERR moved on."""
    xml = _assets(tmp_path, "deadbeef")
    with pytest.raises(RuntimeError, match="not the motion space the assets beside it define now"):
        Plant(None, xml=xml)
