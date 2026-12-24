"""The hidden drives that ident/servo.py gives back (tests/test_ident_servo.py, tests/test_ident_servo_gains.py: two files, since a file is
what a lane or a cloud machine is given, and one with all four drives is minutes too long)."""

import json
from typing import NamedTuple

from core import procpool
from hw.params import drive
from plant.plant import ASSETS
from hw.servo import load
from host.rules import excite as stream
from host.tapes.runlog import RunLog
from ident import servo, sim
from space.cores import workers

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


def solved(names) -> dict[str, Case]:
    """The cases `names`, each solved in a process of the pool."""
    with procpool.pool(WORKERS) as ex:
        return dict(zip(names, ex.map(one, names), strict=True))


def check_drive(name: str, case: Case) -> None:
    """kp, kv and td of the case are the hidden drive's."""
    chain = sim.chain_delay()
    kp, kv, td = case.res.theta  # kv: the plant's (the fit's params), not the effective
    hist = case.res.hist
    p, mod = load()[0], CASES[name]
    print(
        f"{name} sims {len(hist)} |g| " + " ".join(f"{h[2]:.3e}" for h in hist) + f" theta_0 {hist[0][0].tolist()}",
        flush=True,
    )
    print(
        f"{name}: td miss {(td - chain - (p['td'] + mod.get('td', 0.0))) * 1e3:+.4f} ms, "
        f"kp miss {kp / (p['kp'] * mod.get('kp', 1.0)) - 1:+.4f}, kv miss {kv / (p['kv'] * mod.get('kv', 1.0)) - 1:+.4f}, iterations {len(hist)}"
    )
    assert abs(td - chain - (p["td"] + mod.get("td", 0.0))) < TD_TOL, (chain, case.res.theta)
    assert abs(kv / (p["kv"] * mod.get("kv", 1.0)) - 1) < GAIN_TOL, case.res.theta
    assert abs(kp * kv / (p["kp"] * mod.get("kp", 1.0) * p["kv"] * mod.get("kv", 1.0)) - 1) < STIFF_TOL, case.res.theta


def check_kp(name: str, case: Case) -> None:
    p, kp = load()[0], case.res.theta[0]
    assert abs(kp / (p["kp"] * CASES[name].get("kp", 1.0)) - 1) < GAIN_TOL, case.res.theta
