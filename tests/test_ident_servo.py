"""ident/servo.py on the simulated machine with a hidden drive: kp, kv and td come back from the crank log of the `excite` stream at
the bench's J0 (docs/bringup.md §3; J0 is not identified, #1293). The fit's td is host tick → the shaft starts: the hidden drive's own
td plus what the G474 and the buses add (sim.chain_delay). Heavy (a plant a run, ~20 s of simulated stream, a fit): lane."""

import dataclasses
import json

import numpy as np
import pytest

from core import procpool
from hw.params import drive
from plant.plant import ASSETS
from hw.servo import load
from host.rules import excite as stream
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


def one(name):
    with open(ASSETS / "rig.json") as fh:
        rig = json.load(fh)
    p, fixed = load()
    run = sim.stream(world(name, p), stream.excite, stream.T_MULTI + 0.5)
    res = servo.indirect(run, drive(rig, fixed["j0"])["ratio"], rig, plant_of(p, fixed))
    th = res.theta
    return th[2], p, th[0], th[1], res.hist, res.converged  # kv: the plant's (the fit's params), not the effective


@pytest.fixture(scope="module")
def fits():
    with procpool.pool(WORKERS) as ex:
        return dict(zip(CASES, ex.map(one, CASES), strict=True))


@pytest.fixture(scope="module")
def chain():
    return sim.chain_delay()


@pytest.mark.parametrize("name", list(CASES))
def test_the_drive_is_recovered(name, fits, chain):
    td, p, kp, kv, hist, converged = fits[name]
    mod = CASES[name]
    print(
        f"{name} sims {len(hist)} |g| " + " ".join(f"{h[2]:.3e}" for h in hist) + f" theta_0 {hist[0][0].tolist()}",
        flush=True,
    )
    print(
        f"{name}: td miss {(td - chain - (p['td'] + mod.get('td', 0.0))) * 1e3:+.4f} ms, "
        f"kp miss {kp / (p['kp'] * mod.get('kp', 1.0)) - 1:+.4f}, kv miss {kv / (p['kv'] * mod.get('kv', 1.0)) - 1:+.4f}, iterations {len(hist)}"
    )
    assert abs(td - chain - (p["td"] + mod.get("td", 0.0))) < TD_TOL, (chain, fits[name])
    assert abs(kv / (p["kv"] * mod.get("kv", 1.0)) - 1) < GAIN_TOL, fits[name]
    assert abs(kp * kv / (p["kp"] * mod.get("kp", 1.0) * p["kv"] * mod.get("kv", 1.0)) - 1) < STIFF_TOL, fits[name]
    assert converged, fits[name]  # g = 0 within tol; a spent budget is not a solution (#1388)


@pytest.mark.parametrize("name", list(CASES))
def test_the_kp_is_recovered(name, fits):
    _, p, kp, _, _, _ = fits[name]
    assert abs(kp / (p["kp"] * CASES[name].get("kp", 1.0)) - 1) < GAIN_TOL, fits[name]


def test_an_unconverged_fit_says_so():
    """One simulation cannot solve g = 0: `converged` must be False, not θ passed off as the solution (#1388)."""
    with open(ASSETS / "rig.json") as fh:
        rig = json.load(fh)
    p, fixed = load()
    run = sim.stream(world("nominal", p), stream.excite, stream.T_MULTI + 0.5)
    res = servo.indirect(run, drive(rig, fixed["j0"])["ratio"], rig, plant_of(p, fixed), sims=1)
    assert len(res.hist) == 1 and res.converged is False, res.hist[0][2]


def slow_run(_) -> dict:
    """A fresh process's slow truth run (the stream's arrays) and the plain fit's θ̂ of it: the regression check of the next test."""
    p, fixed = load()
    with open(ASSETS / "rig.json") as fh:
        rig = json.load(fh)
    run = sim.stream(world("slow", p), stream.excite, stream.T_MULTI + 0.5)
    th = servo.params(servo.fit(run, drive(rig, fixed["j0"])["ratio"]), rig, run)
    arrays = {
        f.name: getattr(run, f.name) for f in dataclasses.fields(run) if isinstance(getattr(run, f.name), np.ndarray)
    }
    return {"theta": th, **arrays}


@pytest.mark.slow
def test_the_run_is_bitwise_reproducible_across_processes():
    """Two fresh spawn processes (core/procpool) give bit-identical run arrays and the same plain-fit θ̂ (#307: a free ceiling scale made
    the fit wander with the machine). Compared bitwise within one machine; cross-machine comparison is tolerance-based."""
    with procpool.pool(2) as ex:
        a, b = ex.map(slow_run, [0, 1])
    assert a.keys() == b.keys()
    bad = [k for k in a if not np.array_equal(a[k], b[k])]
    assert not bad, bad
