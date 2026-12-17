"""ident/servo.py on the simulated machine with a hidden drive: td and J0 come back from the crank log of the
`excite` stream (docs/bringup.md §3). The fit's td is host tick → the shaft starts: the hidden drive's own td plus what the G474 and
the buses add (sim.chain_delay). Heavy (a plant a run, ~20 s of simulated stream, a fit): lane."""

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
from tests.allowance import allowed

pytestmark = (
    pytest.mark.slow
)  # the fits fixture: 566 s on oscar at 2 workers (12-01), at the 600 s timeout on a loaded felix

WORKERS = workers()  # the one owner (space/cores.py): SP2_WORKERS under a lane, else the idle cores up to 2
CASES = {
    "nominal": {},
    "heavy": {"j0": 1.6},
    "j0_up": {"j0": 1.3},
    "light": {"j0": 0.7},
    "kv_low": {"kv": 0.8},
    "slow": {"kp": 0.7, "kv": 0.7, "td": 2.0e-3, "j0": 1.5},
    "kp_high": {"kp": 1.25},
}
J0_TOL = 0.01  # of nominal: the acceptance line, on the run's own noise draw (docs/bringup.md §3); measured 12-04 misses −0.11…+0.03 % (the largest j0_up)
TD_TOL = 0.1e-3  # s, the leg mean; measured 12-04 misses −0.043…+0.013 ms (the largest kp_high)
GAIN_TOL = 0.01  # relative, kp and kv each: measured 12-04 |miss| ≤ 0.06 %; the stiffness kp·kv and damping kv set the hammer response
STIFF_TOL = 0.01  # the stiffness kp·kv: measured 12-04 |miss| ≤ 0.1 %
# #738 (not planned): on the noise draw run_stream hard-codes, `light` settles on a second near-solution (J0 +3.9 %, kp −1.4 %) that a
# tighter stop keeps. No root finder helps: one run does not pin its J0 that closely (docs/bringup.md §3).
SECOND_ROOT = pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="#738: this noise draw has a second near-solution the estimator does not tell from the truth",
)
NAMES = [pytest.param(n, marks=[SECOND_ROOT] if n == "light" else []) for n in CASES]


def plant_of(p, fixed):
    """The simulated machine at a candidate (kp, kv, J0, td: td the host-tick fit convention) -> its stream Run."""
    from host.rules import excite as stream

    def plant(kp, kv, j0, td):
        return sim.stream(
            sim.World(servo={"kp": kp, "kv": kv, "td": td - sim.chain_delay()}, j0=j0, seed=1),
            stream.excite,
            stream.T_MULTI + 0.5,
        )

    return plant


def one(name):

    with open(ASSETS / "rig.json") as fh:
        rig = json.load(fh)
    p, fixed = load()
    mod = CASES[name]
    sv = {}
    if "kp" in mod:
        sv["kp"] = p["kp"] * mod["kp"]
    if "kv" in mod:
        sv["kv"] = p["kv"] * mod["kv"]
    if "td" in mod:
        sv["td"] = p["td"] + mod["td"]
    w = sim.World(servo=sv or None, j0=fixed["j0"] * mod["j0"] if "j0" in mod else None, seed=1)
    run = sim.stream(w, stream.excite, stream.T_MULTI + 0.5)
    th, _, hist = servo.indirect(run, drive(rig, fixed["j0"])["ratio"], rig, plant_of(p, fixed))
    return th[2] / fixed["j0"], th[3], p, th[0], th[1], hist  # kv: the plant's (the fit's params), not the effective


@pytest.fixture(scope="module")
def fits():
    with procpool.pool(WORKERS) as ex:
        return dict(zip(CASES, ex.map(one, CASES), strict=True))


@pytest.fixture(scope="module")
def chain():
    return sim.chain_delay()


@pytest.mark.parametrize("name", NAMES)
@allowed(
    gap=738, why="a strict xfail: light settles on a second root the fit does not leave (#738 is closed, not planned)"
)
def test_the_drive_is_recovered(name, fits, chain):
    j0, td, p, kp, kv, hist = fits[name]
    mod = CASES[name]
    print(
        f"{name} sims {len(hist)} |g| " + " ".join(f"{h[2]:.3e}" for h in hist) + f" theta_0 {hist[0][0].tolist()}",
        flush=True,
    )
    print(
        f"{name}: J0 miss {j0 / mod.get('j0', 1.0) - 1:+.4f}, td miss {(td - chain - (p['td'] + mod.get('td', 0.0))) * 1e3:+.4f} ms, "
        f"kp miss {kp / (p['kp'] * mod.get('kp', 1.0)) - 1:+.4f}, kv miss {kv / (p['kv'] * mod.get('kv', 1.0)) - 1:+.4f}, iterations {len(hist)}"
    )
    assert abs(j0 - mod.get("j0", 1.0)) < J0_TOL, fits[name]
    assert abs(td - chain - (p["td"] + mod.get("td", 0.0))) < TD_TOL, (chain, fits[name])
    assert abs(kv / (p["kv"] * mod.get("kv", 1.0)) - 1) < GAIN_TOL, fits[name]
    assert abs(kp * kv / (p["kp"] * mod.get("kp", 1.0) * p["kv"] * mod.get("kv", 1.0)) - 1) < STIFF_TOL, fits[name]


@pytest.mark.parametrize("name", NAMES)
@allowed(
    gap=738, why="a strict xfail: light settles on a second root the fit does not leave (#738 is closed, not planned)"
)
def test_the_kp_is_recovered(name, fits):
    _, _, p, kp, _, _ = fits[name]
    assert abs(kp / (p["kp"] * CASES[name].get("kp", 1.0)) - 1) < GAIN_TOL, fits[name]


def light_run(_) -> dict:
    """A fresh process's light truth run (the stream's arrays) and the plain fit's θ̂ of it: the regression check of the next test."""
    p, fixed = load()
    with open(ASSETS / "rig.json") as fh:
        rig = json.load(fh)
    w = sim.World(servo=None, j0=fixed["j0"] * CASES["light"]["j0"], seed=1)
    run = sim.stream(w, stream.excite, stream.T_MULTI + 0.5)
    th = servo.params(servo.fit(run, drive(rig, fixed["j0"])["ratio"]), rig, run)
    arrays = {
        f.name: getattr(run, f.name) for f in dataclasses.fields(run) if isinstance(getattr(run, f.name), np.ndarray)
    }
    return {"theta": th, **arrays}


@pytest.mark.slow
def test_the_light_run_is_bitwise_reproducible_across_processes():
    """Two fresh spawn processes (core/procpool) give bit-identical run arrays and the same plain-fit θ̂ (#307: the free c_brk made
    the fit wander with the machine). Compared bitwise within one machine; cross-machine comparison is tolerance-based."""
    with procpool.pool(2) as ex:
        a, b = ex.map(light_run, [0, 1])
    assert a.keys() == b.keys()
    bad = [k for k in a if not np.array_equal(a[k], b[k])]
    assert not bad, bad
