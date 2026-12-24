"""ident/servo.py on the simulated machine with a hidden drive: kp, kv and td come back from the crank log of the `excite` stream at
the bench's J0 (docs/bringup.md §3; J0 is not identified, #1293). The fit's td is host tick → the shaft starts: the hidden drive's own
td plus what the G474 and the buses add (sim.chain_delay). Heavy (a plant a run, ~20 s of simulated stream, a fit): lane."""

import dataclasses
import json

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
from tests.identcases import check_drive, check_kp, solved, world

pytestmark = pytest.mark.slow  # the fits fixture: one indirect inference per drive
NAMES = ("nominal", "slow")  # the other two: tests/test_ident_servo_gains.py


@pytest.fixture(scope="module")
def fits():
    return solved(NAMES)


@pytest.mark.parametrize("name", NAMES)
def test_the_drive_is_recovered(name, fits):
    check_drive(name, fits[name])


@pytest.mark.parametrize("name", NAMES)
def test_the_kp_is_recovered(name, fits):
    check_kp(name, fits[name])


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
