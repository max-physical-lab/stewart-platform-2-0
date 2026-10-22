"""mech/rigid.py (the rigid model, mech.sim --rigid): web/sim's own checks of the model
(f116335d^:tests/sim.test.mjs) and the files mech.sim --rigid writes."""

import json

import numpy as np
import pytest

from balance.servo import load
from host.scripts import SCRIPTS
from mech import sim
from mech.rigid import simulate
from mech.model import mech_model
from space.platform import Platform
from space.scene import load_scene

@pytest.fixture(scope="module")
def built():
    s = load_scene(meshes="render")
    return s.rig, mech_model(s.meshes, s.catalog, s.rig), load()[0]


def test_a_run_starts_at_rest_at_home_and_plays_the_script_about_it(built):
    # web/sim's check (f116335d^:tests/sim.test.mjs)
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
    # web/sim's check (f116335d^:tests/sim.test.mjs): the mechanism model every 4 ms (servo still every DT)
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
    # the machine's sway/fast: a file of that name from f116335d^:design/sim.mjs (no simulator) is refused
    (tmp_path / "mech.json").write_text("{}")
    for n in ("sway", "fast"):
        (tmp_path / f"sim_{n}_rate800_skew1.json").write_text(json.dumps({"log": []}))
    with pytest.raises(SystemExit, match="web/sim, not the machine"):
        plots.main([str(tmp_path / "figs")])
