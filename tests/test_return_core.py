"""Return's pure pieces (no plant): the strike map and its inverse, the compiled flights, the planner on a throw."""

import json
from pathlib import Path

import numpy as np
import pytest

from balance.ball import BALLS
from catching.flight import fly
from catching.impact import mirror
from returning import nbfly
from returning.strike import aim, law, nominal, normal, strike

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.parametrize("name", ["golf", "pingpong"])
def test_aim_inverts_strike(name):
    ball = BALLS[name]
    rng = np.random.default_rng(0)
    v = np.c_[rng.uniform(-1, 1, (200, 2)), -rng.uniform(1, 4, 200)]
    w = rng.normal(0, 30, (200, 3))
    v1 = np.c_[rng.uniform(-1.5, 1.5, (200, 2)), rng.uniform(1, 4, 200)]
    for lw in (nominal(ball), law(ball)):
        a = aim(v, w, v1, lw, ball)
        ok = a["miss"] < 1e-6
        assert ok.mean() > 0.97
        out = strike(v[ok], w[ok], normal(a["theta"][ok], a["phi"][ok]), a["u"][ok], lw, ball)
        assert np.abs(out["v"] - v1[ok]).max() < 1e-6


def test_strike_is_the_mirror_in_its_plane():
    """λ 1 (rigid): catching/impact.py's planar frictional touch, in 3-D."""
    ball = BALLS["golf"]
    lw = nominal(ball)
    vh, vz, th, un = 0.6, 2.0, np.radians(12.0), 0.3
    ox, oz, spin, jn, _ = mirror(vh, vz, th, un, lw.e_val[0], lw.mu, ball.k)
    # mirror's normal (−sinθ, cosθ) in x–z: tilted toward −x
    out = strike(np.array([vh, 0.0, -vz]), np.zeros(3), normal(th, np.pi), np.array(-un), lw, ball)  # mirror's plate moves along −n
    assert out["v"][0] == pytest.approx(float(ox), abs=1e-12)
    assert out["v"][2] == pytest.approx(float(oz), abs=1e-12)
    assert out["jn"] == pytest.approx(float(jn), abs=1e-12)


def test_law_fits_the_plant_better_than_nominal():
    # the plant's impacts are the Routh–Coulomb map with e_x (balance/impact.py): the nominal law (λ 1) is near it
    # (0.05–0.07 m/s rms), no longer 0.4–0.6 m/s off as on the soft contact's friction; the fit must still beat it
    rec = json.loads((ROOT / "returning" / "law.json").read_text())
    for name, r in rec.items():
        assert r["fit"]["law"]["v_rms"] < min(0.015, 0.5 * r["fit"]["nominal"]["v_rms"]), name


@pytest.mark.parametrize("name", ["golf", "pingpong"])
def test_nbfly_is_catching_flight(name):
    ball = BALLS[name]
    rng = np.random.default_rng(1)
    p, v, w = rng.normal(0, 0.1, (4, 3)), rng.normal(0, 3, (4, 3)), rng.normal(0, 80, (4, 3))
    cd, cl = nbfly.coeffs(ball)
    t, P, V = fly(p, v, ball, dt=1e-3, t_max=0.6, spin=w)
    got = nbfly.at(p, v, w, cd, cl, 1e-3, np.full(4, 0.6))
    assert np.abs(got[:, :3] - P[-1]).max() < 1e-9
    C = rng.normal(0, 0.05, (6, 3))
    T = np.array([1.0, 0.3, 0.0])
    vl, miss = nbfly.launch(C, T, np.linspace(0.3, 1.0, 6), ball, w[:1].repeat(6, 0))
    assert miss.max() < 1e-3


def test_plan_a_throw(rig_json):
    from balance.camera import Camera
    from catching.traj import Path as QPath
    from host import launch
    from returning.limits import Sheets
    from returning.plan import Planner

    Sheets()  # raises (run `npm run space`) when motion_space.json has no home.strike: a missing build product fails, it does not skip
    cam = Camera(rig_json)
    ball = BALLS["golf"]
    top = cam.center + [0, 0, 30.0 + cam.plate_top]
    aim_at = top + [0, 0, ball.radius * 1e3 + 40]
    H = aim_at + [1500, 0, 600]
    v0, _ = launch.solve(H * 1e-3, aim_at * 1e-3, "time", 0.6, ball)
    pl = Planner(ball, law(ball), top + [-1000, 300, 0], cam.center, cam.plate_top, 140.0)
    t, p, v = fly(H * 1e-3, v0, ball, dt=1e-3, t_max=0.21)
    start = tuple(QPath(0.0, 0.0).cruise(0.01) for _ in range(3))
    st, info = pl.plan(0.21, start, 0.2, p[200, 0] * 1e3, v[200, 0] * 1e3)
    assert st is not None, info
    assert max(st.use.values()) <= 1.0
    # the chosen strike, forward: v' as planned
    out = strike(st.v_in * 1e-3, np.zeros(3), normal(np.radians(st.theta), np.radians(st.phi)),
                 np.array(st.u * 1e-3), law(ball), ball)
    assert np.abs(out["v"] * 1e3 - st.v_out).max() < 1e-3


def test_pose_maps_agree():
    """The sheets' pose map is written for the tick (host/returner.py _pose, scalars), the planner (limits.py
    sheet_pose_ab) and the walk (sheet.py via sheet_pose); Balance's tilt map (balance/envelope.py tilt) is the
    same (roll, pitch)."""
    from balance.envelope import tilt
    from host.returner import _pose
    from returning.limits import sheet_pose, sheet_pose_ab

    rng = np.random.default_rng(2)
    for a, b, s in rng.uniform(-25, 25, (300, 3)):
        assert np.abs(_pose(30.0, a, b, s) - sheet_pose_ab(30.0, a, b, s)).max() < 1e-12
    for th in (0.0, 5.0, 20.0, 35.0):
        for ph in range(0, 360, 30):
            assert np.abs(sheet_pose(0.0, th, ph, 0.0)[3:5] - np.array(tilt(th, ph))).max() < 1e-9


SHEET_SOURCE = "7aec2e5df98dd9f3"  # sha256[:16] of returning/sheet.py at SHEET 1 (re-pinned: typing only, the walk unchanged)


def test_sheet_version_follows_its_code():
    """returning/sheet.py changed: bump limits.SHEET (home.strike must be walked anew) and update the hash, or
    confirm the walk is unchanged and update the hash alone."""
    import hashlib

    from returning.limits import SHEET

    got = hashlib.sha256((ROOT / "returning" / "sheet.py").read_bytes()).hexdigest()[:16]
    assert (SHEET, got) == (1, SHEET_SOURCE), (SHEET, got)



def test_the_plant_hash_is_the_ball_plate_contact_not_the_parts_proxies(tmp_path):
    """returning/strike.py plant_hash: a collision rebuild (the parts' px_* proxies, any pair or exclude, the static
    bodies holding the world's proxies, the space's signature, the plate's bits but the ball's and the contact
    parameters its priority-1 ball overrides) keeps law.json's stamp; the plate's own contact (its margin) moves it."""
    import shutil

    from returning.strike import PLANT, ROOT, plant_hash
    for f in PLANT:
        (tmp_path / f).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / f, tmp_path / f)
    xml = tmp_path / "web/assets/stewart.xml"
    h0, text = plant_hash(tmp_path), xml.read_text()
    assert h0 == plant_hash()
    xml.write_text(text.replace('<mesh name="px_top_plate.0" vertex="', '<mesh name="px_top_plate.0" vertex="0 0 0 ', 1)
                   .replace('data="', 'data="x', 1))
    assert plant_hash(tmp_path) == h0
    mod = (text.replace("  <contact>\n", '  <contact>\n    <exclude body1="crank0" body2="rod3" />\n', 1)
                   .replace('<body name="frame">', '<body name="frame">\n<geom name="px_x" mesh="px_x" />', 1)
                   .replace('contype="5" conaffinity="5" group="3" rgba="0.5 0.5 0.5 0.2" condim="3"',
                            'contype="13" conaffinity="13" group="3" rgba="0.5 0.5 0.5 0.2" condim="6"', 1))
    assert mod.count("<exclude") > text.count("<exclude") and "px_x" in mod and 'condim="6"' in mod  # all three edits
    xml.write_text(mod)
    assert plant_hash(tmp_path) == h0
    xml.write_text(text.replace('name="plate" type="cylinder"', 'name="plate" type="cylinder" margin="0.001"'))
    assert plant_hash(tmp_path) != h0
