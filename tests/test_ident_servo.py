"""ident/servo.py on the simulated machine with a hidden drive: td and J0 come back from the crank log of the
`excite` stream (docs/bringup.md §3). Heavy (a plant a run, ~20 s of simulated stream, a fit): lane."""

import multiprocessing as mp
import os
from concurrent.futures import ProcessPoolExecutor

import pytest

from balance.params import drive
from balance.servo import load
from ident import servo, sim

WORKERS = max(1, min(int(os.environ.get("SP2_WORKERS", 2)), 4))
CASES = {"nominal": {}, "heavy": {"j0": 1.6}, "light": {"j0": 0.7}, "slow": {"kp": 0.85, "td": 0.7e-3, "j0": 1.3}}
J0_TOL = 0.08  # of nominal: the largest miss in the lane runs was 0.054 (docs/bringup.md §3)
TD_TOL = 0.25e-3  # s, the leg mean; the largest miss was 0.18 ms


def one(name):
    import json
    rig = json.load(open("web/assets/rig.json"))
    p, fixed = load()
    mod = CASES[name]
    sv = {}
    if "kp" in mod:
        sv["kp"] = p["kp"] * mod["kp"]
    if "td" in mod:
        sv["td"] = p["td"] + mod["td"]
    w = sim.World(servo=sv or None, j0=fixed["j0"] * mod["j0"] if "j0" in mod else None, seed=1)
    run = sim.stream(w, servo.excite, servo.T_END + 0.5)
    f = servo.fit(run, drive(rig, fixed["j0"])["ratio"])
    return f.j0(fixed["j0"], servo.effective(rig, run)) / fixed["j0"], float(f.td.mean()), p["td"]


@pytest.fixture(scope="module")
def fits():
    with ProcessPoolExecutor(WORKERS, mp_context=mp.get_context("spawn")) as ex:
        return dict(zip(CASES, ex.map(one, CASES)))


@pytest.mark.parametrize("name", CASES)
def test_j0_and_the_delay_are_recovered(name, fits):
    j0, td, td_nom = fits[name]
    assert abs(j0 - CASES[name].get("j0", 1.0)) < J0_TOL, fits[name]
    assert abs(td - (td_nom + CASES[name].get("td", 0.0))) < TD_TOL, fits[name]
