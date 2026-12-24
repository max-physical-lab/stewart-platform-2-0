"""ident/servo.py on the simulated machine with a hidden drive: kp, kv and td come back from the crank log of the `excite` stream at
the bench's J0 (docs/bringup.md §3; J0 is not identified, #1293). The fit's td is host tick → the shaft starts: the hidden drive's own
td plus what the G474 and the buses add (sim.chain_delay). Heavy (a plant a run, ~20 s of simulated stream, a fit): lane."""

import dataclasses
import json
from typing import NamedTuple

import numpy as np
import pytest

from core import procpool
from hw.params import drive
from core.rig import rig_of
from plant.plant import ASSETS
from hw.servo import load
from host.rules import excite as stream
from host.tapes.runlog import RunLog
from ident import servo, sim
from space.cores import workers

pytestmark = (
    pytest.mark.slow
)  # the fits fixture: one indirect inference per drive; 566 s for seven drives on oscar at 2 workers (12-01)

WORKERS = workers()  # the one owner (space/cores.py): SP2_WORKERS under a lane, else the idle cores up to 2
CASES = {
    "nominal": {},
    "kv_low": {"kv": 0.8},
    "slow": {"kp": 0.7, "kv": 0.7, "td": 2.0e-3},
    "kp_high": {"kp": 1.25},
}
# the tolerances: measured 12-04 with J0 still fitted (the misses stayed inside these); re-measure at the fixed J0 (#1293)
TD_TOL = 0.1e-3  # s, the leg mean; measured 12-04 misses −0.043…+0.013 ms (the largest kp_high)
GAIN_TOL = 0.01  # relative, kp and kv each: measured 12-04 |miss| ≤ 0.06 %; the stiffness kp·kv and damping kv set the hammer response
STIFF_TOL = 0.01  # the stiffness kp·kv: measured 12-04 |miss| ≤ 0.1 %


def world(name, p):
    """The hidden drive of a case: the bench's J0 (the sim's default) with the case's kp, kv and td offsets."""
    mod = CASES[name]
    sv = {}
    if "kp" in mod:
        sv["kp"] = p["kp"] * mod["kp"]
    if "kv" in mod:
        sv["kv"] = p["kv"] * mod["kv"]
    if "td" in mod:
        sv["td"] = p["td"] + mod["td"]
    return sim.World(servo=sv or None, seed=1)


def plant_of(p, fixed):
    """The simulated machine at a candidate (kp, kv, td: td the host-tick fit convention; J0 the bench's) -> its stream Run."""
    from host.rules import excite as stream

    def plant(kp, kv, td):
        return sim.stream(
            sim.World(servo={"kp": kp, "kv": kv, "td": td - sim.chain_delay()}, j0=servo.j0(), seed=1),
            stream.excite,
            stream.T_MULTI + 0.5,
        )

    return plant


class Case(NamedTuple):
    """A case's truth run, its fit, and the first candidate's run (at the fit itself)."""

    run: RunLog
    res: servo.Indirect
    first: RunLog


def one(name) -> Case:
    with open(ASSETS / "rig.json") as fh:
        rig = json.load(fh)
    p, fixed = load()
    run = sim.stream(world(name, p), stream.excite, stream.T_MULTI + 0.5)
    tried, plant = [], plant_of(p, fixed)

    def noted(*th):
        tried.append(plant(*th))
        return tried[-1]

    # indirect raises NotConverged unless g = 0 is solved within tol (#1388)
    res = servo.indirect(run, drive(rig, fixed["j0"])["ratio"], rig, noted)
    return Case(run, res, tried[0])


@pytest.fixture(scope="module")
def fits():
    with procpool.pool(WORKERS) as ex:
        return dict(zip(CASES, ex.map(one, CASES), strict=True))


@pytest.fixture(scope="module")
def chain():
    return sim.chain_delay()


@pytest.mark.parametrize("name", list(CASES))
def test_the_drive_is_recovered(name, fits, chain):
    (kp, kv, td), hist = (
        fits[name].res.theta,
        fits[name].res.hist,
    )  # kv: the plant's (the fit's params), not the effective
    p, mod = load()[0], CASES[name]
    print(
        f"{name} sims {len(hist)} |g| " + " ".join(f"{h[2]:.3e}" for h in hist) + f" theta_0 {hist[0][0].tolist()}",
        flush=True,
    )
    print(
        f"{name}: td miss {(td - chain - (p['td'] + mod.get('td', 0.0))) * 1e3:+.4f} ms, "
        f"kp miss {kp / (p['kp'] * mod.get('kp', 1.0)) - 1:+.4f}, kv miss {kv / (p['kv'] * mod.get('kv', 1.0)) - 1:+.4f}, iterations {len(hist)}"
    )
    assert abs(td - chain - (p["td"] + mod.get("td", 0.0))) < TD_TOL, (chain, fits[name].res.theta)
    assert abs(kv / (p["kv"] * mod.get("kv", 1.0)) - 1) < GAIN_TOL, fits[name].res.theta
    assert abs(kp * kv / (p["kp"] * mod.get("kp", 1.0) * p["kv"] * mod.get("kv", 1.0)) - 1) < STIFF_TOL, fits[
        name
    ].res.theta


@pytest.mark.parametrize("name", list(CASES))
def test_the_kp_is_recovered(name, fits):
    p, kp = load()[0], fits[name].res.theta[0]
    assert abs(kp / (p["kp"] * CASES[name].get("kp", 1.0)) - 1) < GAIN_TOL, fits[name].res.theta


def test_an_unconverged_fit_raises_with_the_next_step(fits):
    """One simulation cannot solve g = 0: `indirect` raises NotConverged naming the next step, and returns no θ (#1388)."""
    with open(ASSETS / "rig.json") as fh:
        rig = json.load(fh)
    case = fits["nominal"]
    asked = []

    def first(*th):  # the one candidate `indirect` asks for with sims=1: the fixture's first, simulated once
        asked.append(th)
        return case.first

    with pytest.raises(servo.NotConverged, match="Raise the default"):
        servo.indirect(case.run, drive(rig, servo.j0())["ratio"], rig, first, sims=1)
    assert np.array_equal(asked, [case.res.hist[0][0]])


def with_contacts(name) -> RunLog:
    return sim.stream(dataclasses.replace(world(name, load()[0]), contacts=True), stream.excite, stream.T_MULTI + 0.5)


def test_the_run_is_bitwise_reproducible_across_processes(fits):
    """A fresh spawn process (core/procpool) gives the run the fixture's worker gave, bit for bit, and so the same fit (#307: a free ceiling
    scale made the fit wander with the machine). The fresh one searches for contacts and the fixture's does not (sim.World `contacts`), so
    this also holds the two to the same bits. Compared bitwise within one machine; cross-machine comparison is tolerance-based."""
    with procpool.pool(1) as ex:
        fresh = ex.submit(with_contacts, "slow").result()
    a, b = fits["slow"].run, fresh
    arrays = [f.name for f in dataclasses.fields(a) if isinstance(getattr(a, f.name), np.ndarray)]
    assert {"sent", "tick_t"} <= set(arrays)
    bad = [k for k in arrays if not np.array_equal(getattr(a, k), getattr(b, k), equal_nan=True)]
    assert not bad, bad
    ratio = drive(rig_of(), servo.j0())["ratio"]
    refit = servo.fit(b, ratio)
    assert (refit.kp, refit.kv) == (fits["slow"].res.fit.kp, fits["slow"].res.fit.kv)
    assert np.array_equal(refit.td, fits["slow"].res.fit.td)
