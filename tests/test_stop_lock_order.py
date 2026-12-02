"""Round 17 #204: the admission lock S is never held over any lock but V, so the S->R inversion (a zero's commit taking the runner's lock under
S, against a Stop's run taking R then S) cannot form. The lock-order recorder (tests/lockorder.py) records every edge on the crank trim and the
Stop admission; the zero's rollback restores the file and the session (rezero._uncommit)."""

from __future__ import annotations

from types import SimpleNamespace

from host.calrun import calwrites, rezero
from host.cal import calib
from host.cal.calstore import CalStore, origin_of
from tests.calfixtures import cal_file as _cal_file_fixture
from tests.livestub import stops_for
from tests.lockorder import Recorder
from tests.test_calwrites import Machine, engine, verb

cal_file = _cal_file_fixture
STOP = {"type": "power", "action": "stop"}


def test_a_zero_commit_rolled_back_restores_the_file_and_the_session(cal_file):
    base = calib.load(cal_file)
    store = CalStore(cal_file)
    landed = store.update("host:rezero", "the commit", lambda d: d.update(zero=[0.05] * 6))  # the commit that landed
    session = SimpleNamespace(machine=SimpleNamespace(calib=None), keeper=None, calib=None)
    rezero._uncommit(session, store, base, landed, origin_of("test", verb="test"))
    assert store.rev() == landed["rev"] + 1, "the rollback is a new rev"
    assert store.read()["zero"] != [0.05] * 6, "the voided commit is still in the file"
    assert session.calib.rev == store.rev() and session.machine.calib is session.calib


def test_the_admission_lock_is_never_held_over_any_lock_but_the_follow_lock(tmp_path, cal_file):
    """#204 lock-order recorder: every lock the crank trim and a Stop admission take is recorded per thread. S (the admission lock) is held
    over nothing but V (the Follow lock); the engine's lock is taken before S, never after."""
    rec = Recorder()
    e = engine(tmp_path, Machine(), calib.load(cal_file))
    e.lock = rec.wrap("eng", e.lock)
    stops = stops_for(SimpleNamespace(vision=None, session=None))
    stops.lock = rec.wrap("S", stops.lock)
    assert verb(calwrites.trim, e, 0, 2.0, None, stops, stops.epoch)["ok"]
    stops.admit(2, "stop", True, STOP, frozenset())
    assert rec.violations("S", {"V"}) == set(), f"a lock taken under the admission lock: {sorted(rec.violations('S', {'V'}))}"
    assert ("eng", "S") in rec.edges, f"the engine's lock was not taken before S: {sorted(rec.edges)}"
