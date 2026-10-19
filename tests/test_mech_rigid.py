"""mech/rigid.py (the rigid model, mech.sim --rigid) against design/sim.mjs,
frozen (tests/jsfixture.py): the test
outlives the JS. Plus web/sim's own checks of the model (tests/sim.test.mjs)."""

import json

import numpy as np
import pytest

from balance.servo import load
from host.scripts import SCRIPTS
from mech import sim
from mech.rigid import simulate
from balance.drive import BENCH_SERVE, TICK
from mech.rigidrun import FRAME, design_of, leg_delays, run, scene_of
from mech.model import mech_model
from space.platform import Platform
from space.scene import load_scene
from tests import jsfixture

# measured on the built twin: <= 1.6e-11 of each quantity's scale (gravity 8.9e-11, h 1.3e-7);
# a design variant <= 1.1e-7 (the JS moves its meshes in float32, design/variant.py exactly)
# (scenario[:options], design or None): the built twin with delays; a design variant with a
# push; the trapezoid F5 (acc > 0), a speed cap, J0 and fill on another variant
CASES = [("heave:rate=800,skew=1", None), ("push:rate=800", "115,16,20"),
         ("tilt:acc=240,speed=1500,J0=200,fill=0.7", "120,10,10,150")]
EVERY = 20  # recorded log rows: every 20 ms
KEYS = ("t", "target", "pose", "q", "qTarget", "qd", "motorTorque", "torqueRange", "load", "gravity",
        "velocityTorque")
TOL = {None: 1e-9, "variant": 1e-6}
# acc > 0: the F5 trapezoid's reference v = sign(e)·√(2·slew·|e|) chatters about the target,
# so round-off decides the chatter. Python against itself with home nudged 1e-12 mm (crank
# targets 2.4e-15 rad apart), tilt:acc=240: motor torque 1.1e-2 of its scale, torque-rate RMS
# 1.9e-3; the JS 1.6e-2 and 7.1e-4. The conditioning's tolerance per field (rows and stats):
CHATTER = {"qd": 2e-3, "velocityTorque": 2e-3, "motorTorque": 5e-2, "torqueRange": 5e-2, "load": 5e-2,
           "peakTorque": 1e-4, "peakLoad": 1e-4, "torqueRateRms": 5e-3}


@pytest.fixture(scope="module")
def recorded() -> dict:
    return jsfixture.load("rigid_sim", "meshes", "catalog", "rig", "servo", "servo_fixed", "materials",
                          cases=CASES, every=EVERY, keys=KEYS)


@pytest.mark.parametrize("case", range(len(CASES)))
def test_rigid_model_matches_the_recorded_js(recorded, case, frozen_servo):  # the servo the JS ran on
    c = recorded[case]
    scene = load_scene(meshes="render")
    design = None if c["design"] is None else design_of(c["design"], scene.rig)[0]
    meshes, catalog, rig = scene_of(design, scene)
    name, opts, _ = sim.parse(c["arg"], rigid=True)
    py = run(meshes, catalog, rig, c["home"], name, opts, vdc=None, delays=_js_delays)  # as recorded
    tol = TOL[None if design is None else "variant"]
    chatter = opts.get("acc", 0) > 0
    if chatter:
        tol = max(tol, 1e-5)  # the pose and cranks still agree (measured <= 2.2e-6)
    assert len(py["log"]) == c["rows"] and py["ratio"] == c["ratio"] and py["saturation"] == c["saturation"]
    assert np.abs(np.subtract(py["q0"], c["q0"])).max() < 1e-12
    for k, v in c["stats"].items():
        assert py["stats"][k] == pytest.approx(v, rel=CHATTER[k] if chatter else tol * 10), k
    rows = py["log"][::EVERY]
    for key in c["log"][0]:
        a = np.array([r[key] for r in rows], float)
        b = np.array([r[key] for r in c["log"]], float)
        t = max(tol, 1e-6) if key == "velocityTorque" else tol  # h: second differences of the IK, ~1e-7 noise
        t = CHATTER.get(key, t) if chatter else t
        assert np.abs(a - b).max() <= t * np.abs(b).max() + 1e-12, (c["arg"], key, np.abs(a - b).max())


def _js_delays(td: float, seed: float, n: int = 6) -> list:
    """The recorded JS's draw (design/sim.mjs then): uniform in 1.7–2.8 ms, td unused."""
    x, out = max(1, int(np.floor(seed + 0.5))), []
    for _ in range(n):
        x = (x * 16807) % 2147483647
        out.append(1.7e-3 + 1.1e-3 * (x / 2147483647))
    return out


def test_leg_delays_are_the_js_generator_over_the_tick_phase():
    assert [round(x * 1e3, 2) for x in _js_delays(0, 1)] == [1.7, 1.84, 2.53, 2.2, 2.29, 1.94]  # design/sim.mjs tdMs
    td = load()[0]["td"]
    u = (np.array(_js_delays(td, 1)) - 1.7e-3) / 1.1e-3  # the generator's draws
    want = td - BENCH_SERVE + FRAME * (1 + np.arange(6) % 2) + TICK * u
    assert np.abs(np.array(leg_delays(td, 1)) - want).max() < 1e-15
    assert td - 0.1e-3 < min(want) and max(want) < td + 0.91e-3  # td − 0.09 … td + 0.90 ms


@pytest.fixture(scope="module")
def built():
    s = load_scene(meshes="render")
    return s.rig, mech_model(s.meshes, s.catalog, s.rig), load()[0]


def test_a_run_starts_at_rest_at_home_and_plays_the_script_about_it(built):
    # web/sim's check (tests/sim.test.mjs)
    rig, mech, servo = built
    home, sc = np.array([0, 0, 30, 0, 0, 0.0]), SCRIPTS["heave"]
    log = simulate(Platform(rig), mech, servo, home, sc.trajectory, sc.duration, rate=800)["log"]
    first, last = log[0], log[-1]
    assert first["target"] == home.tolist() and np.linalg.norm(np.subtract(first["pose"], home)) < 0.05  # gravity sag
    assert np.abs(first["qd"]).max() < 1e-2  # at rest, one servo step in
    assert np.allclose(last["target"], home + sc.trajectory(sc.duration), atol=1e-9)
    with pytest.raises(ValueError, match="home"):
        simulate(Platform(rig), mech, servo, [0, 0, 0], sc.trajectory, sc.duration)


@pytest.mark.parametrize("name", ["heave", "push"])  # push: the wrench is sampled at model updates (<= 4 ms late)
def test_a_4ms_model_follows_the_1ms_one(built, name):
    # web/sim's check (tests/sim.test.mjs): the mechanism model every 4 ms (servo still every DT)
    rig, mech, servo = built
    sc = SCRIPTS[name]
    runs = [simulate(Platform(rig), mech, servo, np.zeros(6), sc.trajectory, sc.duration, push=sc.push, rate=800,
                     model_period=p) for p in (1e-3, 4e-3)]
    pairs = list(zip(*(r["log"] for r in runs)))
    dx = max(np.linalg.norm(np.subtract(a["pose"][:3], b["pose"][:3])) for a, b in pairs)
    dtau = max(np.abs(np.subtract(a["motorTorque"], b["motorTorque"])).max() for a, b in pairs)
    assert dx < 2e-3 and dtau < 0.01 * runs[0]["saturation"], (name, dx, dtau)


def test_plots_compare_reads_what_the_rigid_runs_write(tmp_path, monkeypatch, capsys):
    # mech.sim --rigid [--design] names and tags its files; mech.plots --compare reads those
    # (sim_<scenario>_rate800<TAG>_rigid.json, simulator mech.rigid) and refuses the rest
    from mech import plots
    from mech.rigidrun import main

    main(["hold:rate=800"], sim.parse, tmp_path)
    main(["--design", "115,16,20", "hold:rate=800"], sim.parse, tmp_path)
    capsys.readouterr()
    monkeypatch.setattr(plots, "OUT", tmp_path)
    monkeypatch.setattr(plots, "PUSH", (("hold", 0, "hold"),))
    plate = json.loads(plots.PLATE.read_text())
    runs = plots.load_push(["", "_r115_b16_e20"], plate)["hold"]
    assert len(runs) == 2 and all(len(log) == 301 for _, log in runs), [len(log) for _, log in runs]
    f = tmp_path / "sim_hold_rate800_r115_b16_e20_rigid.json"
    f.write_text(json.dumps({**json.loads(f.read_text()), "simulator": "mech.sim"}))
    with pytest.raises(SystemExit, match="rigid model"):
        plots.load_push(["", "_r115_b16_e20"], plate)
    # the machine's sway/fast: a file of that name from design/sim.mjs (no simulator) is refused
    (tmp_path / "mech.json").write_text("{}")
    for n in ("sway", "fast"):
        (tmp_path / f"sim_{n}_rate800_skew1.json").write_text(json.dumps({"log": []}))
    with pytest.raises(SystemExit, match="web/sim, not the machine"):
        plots.main([str(tmp_path / "figs")])
