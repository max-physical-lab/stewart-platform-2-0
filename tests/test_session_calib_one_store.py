"""#846: the calibration the session holds is the machine's, one store. Writing it on the session writes the machine's (what the G474 is expected to
hold), and no code sets the two by hand (`s.calib = m.calib = new` was six places that had to agree). `Host.cal`, the running zero, stays apart."""

import ast
from pathlib import Path

from host.link.calmodel import IDENTITY
from host.served.realsession import Session
from host.base.clock import Clock as LinkClock
from host.base.eventlog import EventLog
from tests.machinestub import MachineStub

ROOT = Path(__file__).resolve().parents[1]
SELECTED_BY = ("host/*.py",)


def test_the_sessions_calibration_is_the_machines():
    from dataclasses import replace

    s = Session(MachineStub(), IDENTITY, LinkClock(), EventLog())
    assert s.calib is s.machine.calib is IDENTITY
    new = replace(IDENTITY, rev=7)
    s.calib = new
    assert s.machine.calib is new  # (written on the session: the machine's)
    newer = replace(IDENTITY, rev=8)
    s.machine.calib = newer
    assert s.calib is newer  # (written on the machine: the session's)


def test_the_link_log_names_each_rev_the_session_takes():
    """#1063: a shadow replay switches its zeros where the log says the host did."""
    from dataclasses import replace

    s = Session(MachineStub(), IDENTITY, LinkClock(), EventLog())
    for rev in (7, 7, 8):
        s.calib = replace(IDENTITY, rev=rev)
    assert [e["rev"] for e in s.log.events("calibration")] == [7, 8]


def _chained_calib_writes() -> list[str]:
    out = []
    for path in sorted((ROOT / "host").rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text())):
            if (
                isinstance(node, ast.Assign)
                and sum(isinstance(t, ast.Attribute) and t.attr == "calib" for t in node.targets) > 1
            ):
                out.append(f"{path.relative_to(ROOT)}:{node.lineno}")
    return out


def test_no_code_sets_the_calibration_twice_by_hand():
    assert _chained_calib_writes() == []
