"""calrun.record on the emulator (stage a): the can poll and the h5 repeats the hub records are what ident's analysers read, and
they pass the analysis on the emulated machine (its G474 and plant, lane n = 2). Waits for the stamp (fresh assets): the pure half is
tests/test_calrecord.py. The servo and latency recordings (stage b) need the trial path and are not here."""

import math
import os
from types import SimpleNamespace

import pytest

from host.calrun import calrecord
from host.cal.bringup_steps import H5_REPEATS
from host.session import machsel
from core import paths
from host.served.realsession import Session
from ident.ctx import Ctx
from ident.step_can import analyse_can, analyse_h5
from tests.realws import enable_at_rest, on_again
from core.profile import smoothstep
from host.session.host import Follow
from tests.emufix import powered

H5_MOVE = 1.5  # link s: ident/step_can.py's move to home
SCALE = float(os.environ.get("SP2_EMU_SCALE", "0.25"))


@pytest.fixture(scope="module")
def sess():
    s = Session.open(machsel.parse("emu"), scale=SCALE, emu=powered({"booted": True, "seed": 3}))
    try:
        on_again(s)  # (braked at connect: on again)
        yield s
    finally:
        s.close()  # also when on_again fails: the leak check would report a second error


@pytest.fixture
def cal(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "calibration_path", lambda: tmp_path / "calibration.json")
    return tmp_path


def test_can_on_the_emulator_is_what_analyse_can_passes(sess, cal):
    calrecord.start(SimpleNamespace(session=sess), None, {"step": "can"})
    o = analyse_can(Ctx(dir=cal, mode="real", cal=None))  # type: ignore[arg-type]  # cal=None: the test's input, no calibration file (Ctx types it CalFile)
    assert o.ok, [(c.name, c.value, c.limit) for c in o.checks if not c.ok]


def _home(s) -> None:
    """H5 starts at home (z 32.5), and each repeat ends landed on the blocks (released): on again from rest, then the recipe's
    "move to home" as ident's own H5 driver runs it (ident/step_can.py: a smoothstep in pose over 1.5 s). Not the certified way out: a
    landing is on the blocks by design (L2's R1 7.1° past its range on the emulator), outside the space, and none leaves it ("a way home
    is not on the hub yet": h5 itself never drives there)."""
    if s.status().state != "on":
        enable_at_rest(s)
        assert s.wait("on", 10.0), s.status()
    # the host's own tick must have taken the "on" too: on that transition it sets Hold(the measured pose) (host/session/host.py), which would
    # replace a Follow put in before it (12-01, felix under load: the move was dropped and the plate came to rest where it had landed)
    end = s.clock.now() + 10.0
    while s.host.power != "on":
        assert s.clock.now() < end, "the host's tick never took the on"
        s.clock.sleep(0.01)
    home = s.ready()[0].home
    with s.runner.lock:
        start = s.host.setpoint.copy()
        s.host.mode = Follow(lambda t: start + (home - start) * smoothstep(t / H5_MOVE), H5_MOVE)
    s.clock.sleep(H5_MOVE)
    # at home and at rest (h5 releases only a still plate) as the plant gets there, not a fixed 0.5 s after the move: on a loaded box the
    # emulator runs behind the hub's clock (12-01: two runs beside other jobs found the plate short of home, four alone were home)
    calrecord._rest(s, 30.0)
    assert calrecord._at_home(s), "the plate came to rest away from home"


@pytest.mark.usefixtures("patient_emulator")
def test_h5_repeats_on_the_emulator_accumulate_and_analyse(sess, cal):
    for _ in range(H5_REPEATS):
        _home(sess)
        calrecord.start(
            SimpleNamespace(
                session=sess,
                admitted_epoch=lambda: None,
                stops=SimpleNamespace(check=lambda epoch: None, came_since=lambda epoch: False),
            ),
            None,
            {"step": "h5"},
        )
    o = analyse_h5(Ctx(dir=cal, mode="real", cal=None))  # type: ignore[arg-type]  # cal=None: the test's input, no calibration file (Ctx types it CalFile)
    # the plant's gearbox holds a released plate (hw/params.py HOLD, measured on REAL 12-05 e5-1205b, #297): released at home it does not
    # fall, as the machine did not, so H5 says homing A (land on the blocks) is out; the spread is computed, not judged here
    fell = [c for c in o.checks if c.name.startswith("plate fell")]
    assert len(fell) == 1 and not fell[0].ok and isinstance(f := fell[0].value, float) and f < 0.1, (
        fell[0].value if fell else None
    )
    spread = [c for c in o.checks if c.name == "landing spread, worst leg (deg)"]
    assert len(spread) == 1 and isinstance(v := spread[0].value, float) and math.isfinite(v)
    rest = [c for c in o.checks if c not in spread + fell]
    assert all(c.ok for c in rest), [(c.name, c.value, c.limit) for c in rest if not c.ok]
