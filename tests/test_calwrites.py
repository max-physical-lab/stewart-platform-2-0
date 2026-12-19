"""Working current writes preserve the calibration's unrelated sections and require a backing file."""

import numpy as np
import pytest

from host.cal import calib
from host.link import calmodel
from host.cal.calstore import CalStore
from host.calrun import calcurrent, calwrites
from host.base.refused import Refused
from host.contract import verbs
from tests import calfixtures
from tests.livestub import session_stub
from host.base.linkvocab import Status
from tests.machinestub import MachineStub

cal_file = calfixtures.cal_file  # the shared calibration-file fixture (tests/calfixtures.py)


def current(s, m, ma) -> str:
    """calrun.current on a stub session (host/calrun/calcurrent.py write)."""
    return calcurrent.write(s, m, s.runner.lock, ma)[0]


def verb(fn, *args) -> dict:
    """A calibration verb's answer in the page's shape: {"ok", "msg"} (a Refused is its refusal)."""
    try:
        return {"ok": True, "msg": fn(*args)}
    except Refused as e:
        return {"ok": False, "msg": str(e)}


CUR_LEG0 = [1500.0, 1000.0, 1000.0, 1000.0, 1000.0, 1000.0]


class Machine(MachineStub):
    """A G474 that is on until a stop, then stopped; enable turns it on again. `calib` is what the session holds (the store's copy)."""

    def __init__(self, state="on", q=None):
        super().__init__()
        self.state, self.q, self.calls, self.msg = state, np.zeros(6) if q is None else q, [], None
        self.calib: calmodel.Calib | None = None
        self.expect, self.cfg_sent = 0, 0.0
        self.zeros_unverified: str | None = (
            None  # (RealMachine's field: a re-zero's publish snapshots it, host/calrun/rezero.py)
        )

    def status(self):
        drives = ("on",) * 6 if self.state == "on" else ("off",) * 6
        return Status(np.zeros(6), self.q.copy(), self.state, drives, "")

    def power(self, action, leg=None):
        self.calls.append(action)
        if action == "stop":
            self.state = "stopped"
        elif action == "enable":
            self.state = "on"

    def send(self, *_):
        pass

    def set_calib(self, new):  # (RealMachine.set_calib: the file's new keys, and the CONFIG expected from now)
        self.calib, self.expect, self.cfg_sent = new, new.config().crc, -1e9


def file_of(path) -> dict:
    return CalStore(path).read()


def test_apply_current_keeps_sections(cal_file):
    """A bring-up file (its sections and signoff) takes a working current: only current_ma changes."""
    CalStore(cal_file).update(
        "bringup:can", "can", lambda d: d.update(can={"addresses": [1, 2, 3, 4, 5, 6]}, h5={"ok": True})
    )
    before = file_of(cal_file)
    m = Machine(state="off")
    s = session_stub(calib=calib.load(cal_file), machine=m)
    assert verb(current, s, m, CUR_LEG0)["ok"]
    after = file_of(cal_file)
    skip = {"current_ma", "rev", "write", "host_writes"}
    assert {k: v for k, v in before.items() if k not in skip} == {k: v for k, v in after.items() if k not in skip}
    assert after["current_ma"] == [1500, 1000, 1000, 1000, 1000, 1000]
    assert m.expect == s.calib.config().crc


def test_emulator_current_never_writes_the_file(cal_file):
    """The emulator's IDENTITY has no file (rev None): a current write is refused, and the real file stays byte-identical."""
    raw = cal_file.read_bytes()
    m = Machine(state="off")
    s = session_stub(calib=calmodel.IDENTITY, machine=m)
    assert verb(current, s, m, CUR_LEG0)["ok"] is False
    assert cal_file.read_bytes() == raw


def test_legs_of_parses_all_one_and_lists():
    assert calwrites.legs_of("all") == [0, 1, 2, 3, 4, 5]
    assert calwrites.legs_of("2,4") == [2, 4]
    assert calwrites.legs_of(3) == [3]
    with pytest.raises(Refused):
        calwrites.legs_of([6])
    with pytest.raises(Refused):
        calwrites.legs_of("7")


def test_zero_sources_are_one_table_and_name_what_the_platform_takes():
    row = verbs.find({"type": "calrun", "action": "zero.apply"})
    assert row is not None
    arg = next(arg for arg in row.args if arg.name == "source")
    assert tuple(arg.choices()) == calwrites.ZERO_SOURCES == ("manual", "landing")
    for source in calwrites.ZERO_SOURCES:
        calwrites.source_ok({"source": source})
    with pytest.raises(ValueError, match="manual or landing"):
        calwrites.source_ok({"source": "fold"})
