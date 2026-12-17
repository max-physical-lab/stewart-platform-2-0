"""host/calrun/calwrites.py on the calibration store: every trim and current is saved through CalStore; a zero beyond MAX_ZERO waits in
`trim_pending` (never in memory alone); a refused write moves nothing; a failed fold does not loop. Engines are built on fakes (no link)."""

import math
import threading
from types import SimpleNamespace

import numpy as np
import pytest

from host.cal import calhist, calib
from host.calrun import rezero
from host.link import calmodel
from host.cal.calstore import CalStore
from host.calrun import calcurrent, calwrites
from host.base.refused import Refused
from host.cranklevel import rigfold
from host.cranklevel.rigengine import Engine, fold_zero
from host.cranklevel.stoptail import TailRunner
from host.served.loopstats import LoopStats
from tests.manualclock import ManualClock
from tests import calfixtures
from tests.calfixtures import GOOD
from tests.livestub import runner_stub, session_stub
from host.base.linkvocab import Status
from tests.machinestub import MachineStub

cal_file = calfixtures.cal_file  # the shared calibration-file fixture (tests/calfixtures.py)


def _step(eng):
    """One loop iteration (what the runner does at its tick): the status in, the host's angles out."""
    t = eng.clock.now()
    eng.m.send(eng.tick(t, eng.m.status()), t)


def current(e, ma) -> str:
    """calrun.current on a stub engine (host/calrun/calcurrent.py write)."""
    return calcurrent.write(e.s, e.m, e.lock, ma)[0]


def verb(fn, *args) -> dict:
    """A calibration verb's answer in the page's shape: {"ok", "msg"} (a Refused is its refusal)."""
    try:
        return {"ok": True, "msg": fn(*args)}
    except Refused as e:
        return {"ok": False, "msg": str(e)}


def trim_deg(e, leg: int, deg: float) -> bool:
    """Trim by `deg` in steps of at most 2 (the verb's bound): True when every step was taken."""
    steps = int(round(abs(deg) / 2))
    return all(verb(calwrites.trim, e, leg, 2.0 if deg > 0 else -2.0)["ok"] for _ in range(steps))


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


def engine(tmp_path, m: Machine, c: calmodel.Calib) -> Engine:
    """The engine's own fields, with the session stood in by a namespace (Engine.__init__ needs the link)."""
    e = Engine.__new__(Engine)
    e.s = session_stub(
        calib=c,
        machine=m,
        geom=None,
        runner=runner_stub(period=LoopStats(800.0)),
        host=SimpleNamespace(cal=None),
    )
    e.m, e.clock, e.runs_dir, e.link_log = m, ManualClock(), str(tmp_path), ""
    e.persist_zero = calwrites.fold_zero_apply  # (Engine.__init__: the hub's zero writer for a whole-turn fold)
    e.lock = e.s.runner.lock  # (Engine.__init__: the runner's lock, which the verbs take between the ticks)
    m.calib = c
    e.zero_deg = np.degrees(c.zero_error)
    e.machine = "stub"
    e.c_deg, e.ramp_deg, e.run, e.enabling, e.recovering = np.zeros(6), None, None, None, None
    e.tails = TailRunner(
        lambda err: None
    )  # (Engine.__init__: the worker that runs a tick's Stop I/O after the lock, #269)
    e.last_stat, e.snap, e.note, e.task, e.rebased = 0.0, {}, "", "idle", 0
    e.runner = SimpleNamespace(period=LoopStats(200.0))
    e.th_now = lambda: e.theta(np.degrees(m.status().q))
    e.log = lambda *a: None
    return e


def file_of(path) -> dict:
    return CalStore(path).read()


def test_trim_within_max_zero_saves_zero_only(tmp_path, cal_file):
    c = calib.load(cal_file)
    e = engine(tmp_path, Machine(), c)
    before = file_of(cal_file)
    assert verb(calwrites.trim, e, 0, 2.0)["ok"]
    after = file_of(cal_file)
    changed = {k for k in before.keys() | after.keys() if before.get(k) != after.get(k)}
    assert changed == {"zero", "write", "host_writes", "rev"}
    assert after["zero"][0] == pytest.approx(math.radians(e.zero_deg[0])) and abs(after["zero"][0]) <= calmodel.MAX_ZERO
    assert "trim_pending" not in after
    assert (
        after["host_writes"]["zero"]["actor"] == "host:trim"
        and after["host_writes"]["turns"] == before["host_writes"]["turns"]
    )


def test_trim_beyond_max_zero_persisted_pending(tmp_path, cal_file):
    c = calib.load(cal_file)
    e = engine(tmp_path, Machine(), c)
    assert trim_deg(e, 0, 20.0)  # 20° of theta moves leg 0's zero beyond MAX_ZERO (0.2 rad)
    doc = file_of(cal_file)
    tp = doc["trim_pending"]
    assert (
        tp["legs"] == [0]
        and tp["zero"][0] == pytest.approx(math.radians(e.zero_deg[0]))
        and abs(tp["zero"][0]) > calmodel.MAX_ZERO
    )
    assert tp["base_rev"] == doc["rev"] - 1  # (the last trim's base: one rev per step)
    assert all(
        abs(z) <= calmodel.MAX_ZERO for z in doc["zero"]
    )  # the file keeps its last zero in range (the last step that was)
    assert CalStore(cal_file).read()["trim_pending"] == tp  # (reloaded, the same)
    assert not (tmp_path / "zero-unbounded.json").exists()
    assert (
        e.s.calib.zero[0] == pytest.approx(math.radians(e.zero_deg[0])) and e.s.calib.rev == doc["rev"]
    )  # memory holds it too


def test_trim_stamps_the_geometry_of_the_session(tmp_path, cal_file):
    """apply_trim writes through the store with the session's rig geometry: the saved zero is stamped with it."""
    geom = {
        "ratio": 16.0,
        "crank_len_mm": [108.6] * 6,
        "pivot": [[0.0] * 3] * 6,
        "lower": [[0.0] * 3] * 6,
        "rig_sha": "t",
    }
    e = engine(tmp_path, Machine(), calib.load(cal_file))
    e.s.geom = geom
    assert verb(calwrites.trim, e, 0, 2.0)["ok"]
    assert file_of(cal_file)["geom"] == geom


def test_trim_back_within_limit_removes_the_pending_leg(tmp_path, cal_file):
    e = engine(tmp_path, Machine(), calib.load(cal_file))
    trim_deg(e, 0, 20.0)
    assert "trim_pending" in file_of(cal_file)
    assert trim_deg(e, 0, -20.0)  # back to zero for leg 0
    doc = file_of(cal_file)
    assert "trim_pending" not in doc and doc["zero"][0] == pytest.approx(
        GOOD["zero"][0]
    )  # back where it was, and written


def test_a_fold_with_no_zero_writer_stops_and_says_why(tmp_path, cal_file):
    """The engine writes no calibration itself: a whole-turn fold with no writer wired fails safe (stopped, the task says why)."""
    e = engine(tmp_path, Machine(), calib.load(cal_file))
    e.persist_zero = None
    before = file_of(cal_file)
    fold_zero(e, [0])
    rigfold.wait(e)  # (the fold's relabel and Enable run on its worker: #255)
    assert e.task.startswith("fold failed (stopped): no zero writer")
    assert file_of(cal_file) == before


def test_fold_commit_clears_trim_pending(tmp_path, cal_file, monkeypatch):
    """A fake re-zero commit: it folds the zero to in range and drops `trim_pending`, as the spec's commit does."""
    e = engine(tmp_path, Machine(), calib.load(cal_file))
    trim_deg(e, 0, 20.0)
    assert "trim_pending" in file_of(cal_file)

    def fake_rezero(session, truth, legs, lock_timeout=10.0, **_):
        def fn(doc):
            doc["zero"] = [0.0] * 6
            doc.pop("trim_pending", None)

        CalStore(cal_file).update("host:rezero", "fake fold", fn, expect_rev=session.calib.rev, guard=("zero",))
        session.calib = calib.load(cal_file)
        return {"turns": {}, "zero": {}, "read": None}

    monkeypatch.setattr(rezero, "rezero", fake_rezero)
    fold_zero(e, [0])
    rigfold.wait(e)  # (the fold's relabel and Enable run on its worker: #255)
    doc = file_of(cal_file)
    assert "trim_pending" not in doc and e.m.state == "on"  # (the fold ends with an Enable, as before)
    assert float(np.abs(e.zero_deg).max()) == pytest.approx(0.0, abs=1e-9)


def test_apply_current_keeps_sections(tmp_path, cal_file):
    """A bring-up file (its sections and signoff) takes a working current: only current_ma changes."""
    CalStore(cal_file).update(
        "bringup:can", "can", lambda d: d.update(can={"addresses": [1, 2, 3, 4, 5, 6]}, h5={"ok": True})
    )
    before = file_of(cal_file)
    m = Machine(state="off")
    e = engine(tmp_path, m, calib.load(cal_file))
    assert verb(current, e, CUR_LEG0)["ok"]
    after = file_of(cal_file)
    skip = {"current_ma", "rev", "write", "host_writes"}
    assert {k: v for k, v in before.items() if k not in skip} == {k: v for k, v in after.items() if k not in skip}
    assert after["current_ma"] == [1500, 1000, 1000, 1000, 1000, 1000]
    assert m.expect == e.s.calib.config().crc


def test_trim_conflict_leaves_memory_unchanged(tmp_path, cal_file):
    c = calib.load(cal_file)
    e = engine(tmp_path, Machine(), c)
    zero_before, host_before, eng_zero_before = c, e.s.host.cal, e.zero_deg.copy()

    def other(doc):  # another writer moves the zero after this one loaded it
        doc["zero"] = [0.05, -0.02, 0.0, 0.003, 0.0, -0.1]

    CalStore(cal_file).update("host:rezero", "other writer", other, expect_rev=None)
    res = verb(calwrites.trim, e, 0, 2.0)
    assert res["ok"] is False and res["msg"].startswith("calibration changed on disk by host:rezero")
    assert e.s.calib is zero_before and e.m.calib is zero_before and e.zero_deg == pytest.approx(eng_zero_before)
    assert e.s.host.cal is host_before and e.ramp_deg is None


def test_a_trim_ramps_from_the_command_of_the_moment_it_publishes_not_the_one_it_staged(
    tmp_path, cal_file, monkeypatch
):
    """#1147: the store write runs outside the engine's lock; a stream that moves the command meanwhile must not be stepped back by the ramp."""
    e = engine(tmp_path, Machine(), calib.load(cal_file))
    real_save = calwrites.save_zero

    def save_while_the_stream_moves(*a, **k):
        assert e.c_deg is not None
        e.c_deg = e.c_deg + 3.0  # (the tick's stream filter, 0.2 s of it)
        return real_save(*a, **k)

    monkeypatch.setattr(calwrites, "save_zero", save_while_the_stream_moves)
    assert verb(calwrites.trim, e, 0, 2.0)["ok"]
    assert (
        e.ramp_deg is not None and e.c_deg is not None and np.allclose(e.ramp_deg["c0_deg"], e.c_deg)
    )  # starts where the command is, not 3 deg behind it


def test_trim_lock_busy_returns_retry_message(tmp_path, cal_file):
    e = engine(tmp_path, Machine(), calib.load(cal_file))
    held = CalStore(cal_file).lock_path
    with calhist.flock(held, 1.0, "test holds the lock"):
        res = verb(calwrites.trim, e, 0, 2.0)
    assert res == {"ok": False, "msg": "calibration busy: retry"}
    assert e.ramp_deg is None and e.zero_deg[0] == pytest.approx(np.degrees(GOOD["zero"][0]))


def test_failed_fold_does_not_loop(tmp_path, cal_file, monkeypatch):
    """A fold that fails stops the machine (do_stop clears the control), so the ticks after it do not fold again: the file gets one
    begin/abort pair from the one attempt, and the rezero is asked once."""
    m = Machine(state="on")
    e = engine(tmp_path, m, calib.load(cal_file))
    e.zero_deg = np.array([20.0, 0, 0, 0, 0, 0])  # leg 0 beyond MAX_ZERO: a fold is due
    calls = []

    def failing_rezero(session, truth, legs, lock_timeout=10.0, **_):
        calls.append(list(legs))
        store = CalStore(cal_file)
        store.begin("rezero", "host:rezero", {"legs": list(legs)}, expect_rev=session.calib.rev)
        store.abort(store.read()["pending"]["id"], "host:rezero", "not at rest", True)
        raise ValueError("legs [0] are moving: a zero is taken at rest")

    monkeypatch.setattr(rezero, "rezero", failing_rezero)
    rev0 = file_of(cal_file)["rev"]
    _step(e)
    rigfold.wait(e)  # (the fold's relabel runs on its worker: #255)
    assert m.state == "stopped" and e.task.startswith("fold failed") and e.c_deg is None
    for _ in range(5):
        _step(e)  # stopped: the off-state tick, which never folds
    assert len(calls) == 1
    assert file_of(cal_file)["rev"] == rev0 + 2  # one begin and one abort


def test_emulator_session_never_writes_the_file(tmp_path, cal_file):
    """The emulator's IDENTITY has no file (rev None): its trim and current are refused, and the real file stays byte-identical."""
    raw = cal_file.read_bytes()
    m = Machine(state="on")
    e = engine(tmp_path, m, calmodel.IDENTITY)
    assert verb(calwrites.trim, e, 0, 2.0) == {"ok": False, "msg": str(calwrites._no_file())}
    m.state = "off"
    assert verb(current, e, CUR_LEG0)["ok"] is False
    assert cal_file.read_bytes() == raw


def test_foreign_turns_are_adopted_into_memory(tmp_path, cal_file):
    """Another writer moves the turns (a key the trim's guard does not name) before a trim: memory takes the file's turns, not the stale ones,
    so the next CONFIG carries what the file holds."""
    e = engine(tmp_path, Machine(), calib.load(cal_file))

    def other(doc):
        doc["turns"] = [1, 1, 1, 1, 1, 1]

    CalStore(cal_file).update("host:rezero", "other writer", other, expect_rev=None)
    assert verb(calwrites.trim, e, 0, 2.0)["ok"]
    doc = file_of(cal_file)
    assert e.s.calib.turns == (1, 1, 1, 1, 1, 1) and e.s.calib.rev == doc["rev"]


def test_a_refused_trim_changes_no_file(tmp_path, cal_file):
    """The readiness check runs before the store write (one lock): a refused trim leaves the file byte-identical and the zero as it was."""
    c = calib.load(cal_file)
    e = engine(tmp_path, Machine(state="off"), c)
    before, zero = cal_file.read_bytes(), e.zero_deg.copy()
    r = verb(calwrites.trim, e, 0, 2.0)
    assert not r["ok"] and "Enable first" in r["msg"]
    assert cal_file.read_bytes() == before and np.array_equal(e.zero_deg, zero)


def test_a_crank_trim_waits_for_the_admission_lock_as_well_as_the_engines(tmp_path, cal_file):
    """Round 9 nit 10: the crank trim's check (a Stop admitted since the command) and its write are one step under the engine's lock AND the
    admission lock (order: engine, then admission; a Stop's admission never takes the engine's lock). A Stop admitting meanwhile is waited
    for, so the check sees it or the write lands before the Stop is admitted."""
    from host.served.realcmd import admit  # noqa: F401 (the live is a RealLive: its real admission lock)
    from tests.livestub import real_live

    e = engine(tmp_path, Machine(), calib.load(cal_file))
    live = real_live(None, lambda m: None)
    live.crank = e
    live.check_stop = lambda epoch: None
    live.admitted_epoch = lambda: 0
    done: list = []
    live.stops.lock.acquire()  # a Stop's admission is under way
    th = threading.Thread(
        target=lambda: done.append(calwrites.crank_write(live, "trim", {"leg": 0, "deg": 2.0})), daemon=True
    )
    th.start()
    th.join(0.3)
    assert not done, "the crank trim wrote while a Stop's admission held the admission lock"
    live.stops.lock.release()
    th.join(5)
    assert done and "id1" in done[0], "the crank trim did not run once the admission was free"
