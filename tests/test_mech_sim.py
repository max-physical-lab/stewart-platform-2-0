"""mech/sim.py: a scripted run is the agent page's run (host/simulate.py, a
Live session) step for step, its torque statistics are every plant step's,
and its file is what mech/plots.py reads."""

import json
import zlib
from pathlib import Path

import numpy as np
import pytest

from balance.servo import load
from host.dynamics import Dynamics
from host.simulate import Simulator
from design.variant import current_design
from mech import plots, sim
from mech.machine import Run
from mech.simsummary import summary


def test_a_run_is_the_agent_pages_run(rig_json, motion_space_json):
    # same draws (magnets from Live(seed=0), the rest from crc32 of the name), same
    # machine: the plant's state after the same steps is identical, bit for bit
    s = Simulator()
    s.run("hold")
    assert s._live is not None
    live = s._live.plant
    run = Run(rig_json, "hold", np.random.default_rng(zlib.crc32(b"hold")),
              np.random.default_rng(0).uniform(0, 2 * np.pi, 6))
    while run.plant.s < live.s:
        run.runner.step()
    assert run.plant.s == live.s
    assert np.array_equal(run.plant.d.qpos, live.d.qpos) and np.array_equal(run.plant.d.qvel, live.d.qvel)


def test_torque_statistics_are_every_steps(rig_json):
    run = Run(rig_json, "hold", np.random.default_rng(1), np.zeros(6))
    p, taus = run.plant, []
    p.stats_from = 0.0
    for _ in range(300):
        run.runner.step()
        taus.append(p.j0 * p.alpha)
    taus = np.array(taus)
    env, st = p.take_envelope(), p.stats()
    assert np.array_equal(env["range"][:, 0], taus.min(0)) and np.array_equal(env["range"][:, 1], taus.max(0))
    assert st["peakTorque"] == np.abs(taus).max()
    assert st["torqueRateRms"] == pytest.approx(np.sqrt(((np.diff(taus, axis=0) / p._dt) ** 2).mean()), rel=1e-12)



def test_a_scripts_run_by_advance_reads_every_step(rig_json):
    # the runner's runs of steps (the kernel's) would bypass step(): a recorded plant is stepped one at a time
    run = Run(rig_json, "hold", np.random.default_rng(1), np.zeros(6))
    p = run.plant
    p.stats_from, s0, first = 0.0, p.s, p.prev is None
    run.runner.advance(p.t + 0.05)
    st = p.stats()
    assert st["peakTorque"] > 0 and st["torqueRateRms"] > 0 and p.wall > 0
    assert p.rough_n == (p.s - s0 - first) * p.n  # a rate on every step (but a first)

def test_j0_rescales_the_drive_not_its_torque_ceiling(rig_json):
    a = Run(rig_json, "hold", np.random.default_rng(1), np.zeros(6)).plant
    b = Run(rig_json, "hold", np.random.default_rng(1), np.zeros(6), j0=2 * a.j0).plant
    assert b.j0 * b.servo_p["amax"] == pytest.approx(a.j0 * a.servo_p["amax"], rel=1e-15)
    assert b.servo_p["kp"] == a.servo_p["kp"] and b.drive["inertia"] > a.drive["inertia"]
    assert b.m.dof_armature[b.a_dof] == pytest.approx(b.drive["inertia"])


def test_options_and_tags():
    assert sim.parse("sway:rate=800,skew=1") == ("sway", {"rate": 800.0, "skew": 1.0}, "sway_rate800_skew1")
    assert sim.parse("push:J0=200")[2] == "push_J0200"
    for bad in ("sway:fill=0.3", "sway:bogus=1", "sway:rate=x", "nope", "sway:skew=1.5", "sway:skew=-1",
                "sway:J0=0", "sway:acc=256", "sway:speed=0", "sway:rate=0"):
        with pytest.raises(SystemExit):
            sim.parse(bad)


def test_a_rate_the_delivery_was_not_measured_at_is_refused_before_any_run():
    """host/plan.py budgets the chatter from the delivery measured at 800 Hz only: every Run and every Trial
    would die in plan_move / Host at any other rate; the rigid model takes any."""
    with pytest.raises(SystemExit, match="800 Hz only"):
        sim.parse("sway:rate=400")
    assert sim.parse("sway:rate=400", rigid=True)[1] == {"rate": 400.0}
    from balance.loop import Trial  # noqa: PLC0415

    with pytest.raises(ValueError, match="800 Hz only"):
        Trial(None, None, rate=400.0)  # pyright: ignore[reportArgumentType]  # refused on the rate before it reads them


def test_the_file_is_what_plots_read(rig_json, motion_space_json):
    home = motion_space_json["home"]["pose"]
    res = sim.simulate(rig_json, home, "hold", {"rate": 800, "skew": 1}, Dynamics(rig_json))
    log = [r for r in res["log"] if r["t"] >= 0]
    # logged from PRE before the script, or from the run's start if the move home is shorter (0.26 s
    # at speed 0.5 on the locked delivery's budget: host/fwsend.py)
    assert -sim.PRE - 2e-4 <= res["log"][0]["t"] < 0 and log[-1]["t"] >= 0.3
    assert np.array(log[0]["torqueRange"]).shape == (6, 2) and res["home"] == home
    assert abs(res["saturation"] - load()[1]["tau_max"]) < 1e-12  # J0·A_MAX: the bench's torque ceiling
    out = summary("hold", res)
    assert out["poseErrNormMax"][0] < 0.1 and out["driveLoadMax"] < 1
    data = {"design": current_design(rig_json), **res}
    plots._check_plate(Path("sim_hold.json"), data, json.loads(plots.PLATE.read_text()))
    plots._check_home(Path("sim_hold.json"), data)
    assert plots.model_of(data) == "mech.sim" and plots.model_of({"log": []}) == "web/sim"
