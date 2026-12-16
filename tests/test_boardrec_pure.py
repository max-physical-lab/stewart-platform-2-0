"""calrun.board.record's pure parts (host/calrun/boardrec.py): what stops a record from starting, and the record's own sequence on a fake crank engine
(the poses are the segments of host/calrun/boardrun.py; the engine is a stub that finishes each run at once). The emulator's record and the
recovery of an injected zero error are not tested here: no emulator test exists in the tree."""

from __future__ import annotations

import json
import threading
from types import SimpleNamespace

import numpy as np
import pytest

from host.calrun import boardrec
from host.calrun.boardrun import PER_RUN, design

OK_CAMD = {"camera": "ok", "profile": "board"}


def test_nothing_is_missing_when_the_record_can_start():
    assert boardrec.missing("crank-level", "off", None, 0.5, OK_CAMD, False) == []


@pytest.mark.parametrize(
    ("args", "word"),
    [
        (("platform", "off", None, 0.5, OK_CAMD, False), "rig: crank-level"),
        (("crank-level", "fault", None, 0.5, OK_CAMD, False), "state: off, on or stopped"),
        (("crank-level", "off", "legs [3]: no reply", 0.5, OK_CAMD, False), "fault: legs [3]"),
        (("crank-level", "off", None, 4.0, OK_CAMD, False), "from pose 0"),
        (("crank-level", "off", None, None, OK_CAMD, False), "unknown"),
        (("crank-level", "off", None, 0.5, {"camera": "down"}, False), "camera: down"),
        (("crank-level", "off", None, 0.5, {"camera": "ok", "profile": "lens"}, False), "camera profile: lens"),
        (("crank-level", "off", None, 0.5, OK_CAMD, True), "name: already recorded"),
    ],
)
def test_each_reason_is_named(args, word):
    assert any(word in m for m in boardrec.missing(*args))


class FakeEngine:
    """A crank engine that takes a traj in one call and ends it at once, in the phase the test chooses."""

    def __init__(self, phases, here, state="off"):
        self.phases = list(phases)
        self.here = np.array(here, float)
        self.m = SimpleNamespace(status=lambda: SimpleNamespace(state=state, fault=None))
        self.run = None
        self.c = None
        self.c_deg = None
        self.calls: list = []

    def th_now(self):
        return self.here.copy()

    def begin_enable(self):
        self.calls.append("enable")

    def start_run(self, args, epoch=0):
        self.calls.append(("run", len(args["traj"])))
        phase = self.phases.pop(0) if self.phases else "done"
        self.run = SimpleNamespace(phase=phase)
        return "run"

    def release_state(self):  # (#274: the state under the lock; its I/O is the tail run_after_lock takes)
        self.calls.append("release")
        return lambda: None

    def run_after_lock(self, tail):
        tail()

    def stop_after_lock(
        self, why
    ):  # (#270: the record's stops take this; its I/O runs on the stop worker after the lock)
        self.calls.append(("stop", why))


def record_on(tmp_path, eng, poses_theta, name="plate1"):
    lock = threading.RLock()
    th = np.array(poses_theta, float)
    return boardrec.Record(
        name=name,
        epoch=0,
        eng=eng,
        lock=lock,
        camd=lambda path: {"ok": True},
        th_pose0=th[0],
        blocks=[th[i : i + PER_RUN] for i in range(0, len(th), PER_RUN)],
        poses=len(th),
        scale=0.5,
        calib_rev=3,
        rig_sha="abc",
        dir=tmp_path / name,
    )


def test_a_record_runs_every_block_and_releases_at_pose_0(tmp_path):
    th = np.full((9, 6), 16.0)  # nine poses: three blocks of PER_RUN (the last short)
    eng = FakeEngine(["done"] * 3, here=th[0])
    rec = record_on(tmp_path, eng, th)
    rec.start()
    assert rec.join(10) == "done"
    runs = [c for c in eng.calls if isinstance(c, tuple) and c[0] == "run"]
    assert len(runs) == 3 and eng.calls[-1] == "release"
    doc = json.loads((tmp_path / "plate1" / "link.json").read_text())
    assert doc["ended"] == "done" and doc["plan"]["poses"] == 9 and doc["calib_rev"] == 3 and len(doc["runs"]) == 3


def test_an_aborted_run_is_sent_again_then_the_record_goes_on(tmp_path):
    th = np.full((4, 6), 16.0)
    eng = FakeEngine(["aborted", "done"], here=th[0])
    rec = record_on(tmp_path, eng, th)
    rec.start()
    assert rec.join(10) == "done"
    assert [r["attempt"] for r in rec.runs] == [0, 1]


def test_a_stop_or_a_run_that_never_finishes_holds_and_is_not_released(tmp_path):
    th = np.full((4, 6), 16.0)
    eng = FakeEngine(["stopped"], here=th[0])
    rec = record_on(tmp_path, eng, th)
    rec.start()
    assert rec.join(10) == "stopped"
    assert "release" not in eng.calls


def test_legs_away_from_pose_0_are_stopped_and_held_not_released(tmp_path):
    th = np.full((4, 6), 16.0)
    eng = FakeEngine(["done"], here=th[0] + 5.0)
    rec = record_on(tmp_path, eng, th)
    rec.start()
    assert rec.join(10) == "away"
    assert "release" not in eng.calls and any(isinstance(c, tuple) and c[0] == "stop" for c in eng.calls)


def test_the_poses_are_the_design_of_ident_boardrun():
    P = design(0.5)
    assert P.shape == (
        20,
        6,
    )  # pose 0, six axes at + and -, six corners, pose 0 again and np.allclose(P[0], 0) and np.allclose(P[-1], 0)


class _Stops:
    """The Stop count of a served machine (host/served/reallive.py `_stop_epoch`) and the admission the record took (`check_stop`)."""

    def __init__(self):
        self.n = 0
        self.admitted = 0

    def check(self):
        if self.n != self.admitted:
            raise ValueError("not run: a Stop came while it was certified")


def _record_with_stops(tmp_path, eng, th, stops, camd):
    lock = threading.RLock()
    return boardrec.Record(
        name="plate1",
        epoch=0,
        eng=eng,
        lock=lock,
        camd=camd,
        th_pose0=th[0],
        blocks=[th[i : i + PER_RUN] for i in range(0, len(th), PER_RUN)],
        poses=len(th),
        scale=0.5,
        calib_rev=3,
        rig_sha="abc",
        dir=tmp_path / "plate1",
        check_stop=stops.check,
    )


def test_a_stop_while_camd_records_starts_no_run_and_enables_nothing(tmp_path):
    """The window the reviewer found: the record thread is in camd (before its first start_run) when a Stop is admitted. The Stop latches
    the machine stopped; the record must not enable it or start a run after that."""
    th = np.full((4, 6), 16.0)
    eng = FakeEngine(["done"], here=th[0])
    stops, entered, landed = _Stops(), threading.Event(), threading.Event()

    def camd(path):
        entered.set()
        assert landed.wait(5)  # the Stop lands while camd answers
        return {"ok": True}

    rec = _record_with_stops(tmp_path, eng, th, stops, camd)
    rec.start()
    assert entered.wait(5)
    stops.n += 1  # the Stop is admitted (its epoch counts it)
    landed.set()
    assert rec.join(10) == "stopped"
    assert eng.calls == [], "no enable, no run after a Stop admitted after the record was"
    doc = json.loads((tmp_path / "plate1" / "link.json").read_text())
    assert doc["ended"] == "stopped" and doc["runs"] == []


def test_a_stop_between_two_runs_refuses_the_next_one(tmp_path):
    """Checked before EACH start_run, under the loop's lock: a Stop admitted while the first run is under way ends the record there."""
    th = np.full((9, 6), 16.0)  # three blocks
    eng = FakeEngine(["done", "done", "done"], here=th[0], state="on")
    stops = _Stops()
    real_start = eng.start_run

    def start_run_then_stop(args, epoch=0):
        out = real_start(args, epoch)
        stops.n += 1  # a Stop is admitted while this run is under way
        return out

    eng.start_run = start_run_then_stop
    rec = _record_with_stops(tmp_path, eng, th, stops, lambda path: {"ok": True})
    rec.start()
    assert rec.join(10) == "stopped"
    assert sum(1 for c in eng.calls if isinstance(c, tuple) and c[0] == "run") == 1, (
        "the first run went; the next was refused"
    )
    assert "release" not in eng.calls
