"""calrun.record on the emulator (13 §A10 (a)): the can poll and the h5 repeats the hub records are what ident's analysers read, and
they pass the analysis on the emulated machine (its G474 and plant, lane n = 2). Waits for the stamp (fresh assets): the pure half is
tests/test_calrecord.py. The servo and latency recordings (b) need P5.5b's trial path and are not here."""

import os
from types import SimpleNamespace

import pytest

from host import calrecord, machsel, paths
from host.realsession import Session
from ident.ctx import Ctx
from ident.step_can import analyse_can, analyse_h5
from tests.realws import on_again
from host.host import Follow

SCALE = float(os.environ.get("SP2_EMU_SCALE", "0.25"))


@pytest.fixture(scope="module")
def sess():
    s = Session.open(machsel.parse("emu"), scale=SCALE, emu={"booted": True, "seed": 3}, link_timeout=0.4)
    on_again(s)  # (braked at connect: on again)
    yield s
    s.close()


@pytest.fixture
def cal(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "calibration_path", lambda: tmp_path / "calibration.json")
    return tmp_path


def test_can_on_the_emulator_is_what_analyse_can_passes(sess, cal):
    calrecord.start(SimpleNamespace(session=sess), None, {"step": "can"})
    o = analyse_can(Ctx(dir=cal, mode="real", cal=None))  # type: ignore[arg-type]
    assert o.ok, [c.name for c in o.checks if not c.ok]


def test_h5_repeats_on_the_emulator_accumulate_and_analyse(sess, cal):
    # H5 starts at home (z 32.5 since X75; the booted machine holds pose 0): the certified way home, as a page's Go would run it
    plan = sess.way_home()
    with sess.runner.lock:
        sess.host.mode = Follow(plan, plan.T)
    sess.clock.sleep(plan.T + 0.5)
    for _ in range(calrecord.H5_REPEATS):
        calrecord.start(SimpleNamespace(session=sess), None, {"step": "h5"})
    o = analyse_h5(Ctx(dir=cal, mode="real", cal=None))  # type: ignore[arg-type]
    assert o.ok, [c.name for c in o.checks if not c.ok]
