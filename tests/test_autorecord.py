"""The automatic recording (host/served/autorecord.py, realsessionrec.py): the stretches in which the machine moves are written, a still machine
leaves no file, and one person's recording and it never run together. Mutants: a hold's ripple counts, creep is missed, a still stretch is written, a
stop without motion is lost, the switch ends a recording someone asked for, a cut that loses the lead-in or the start and end lines."""

import json
import math
from types import SimpleNamespace

import numpy as np
import pytest

from host.base.linkvocab import Status
from host.served import autorecord, realrecord, realsessionrec
from host.served.autorecord import LEAD_S, STILL_S, TAIL_S, Motion, Switch
from tests.livestub import host_stub, resting_machine, session_stub

DEG = math.radians(1.0)


def _seen(samples, state="on") -> Motion:
    m = Motion()
    for t, deg in samples:
        m.see(t, [deg * DEG] + [0.0] * 5, state)
    return m


def test_a_hold_with_its_ripple_never_moved():
    m = _seen([(t / 20, 0.1 * math.sin(t)) for t in range(2000)])
    assert m.span() is None and not m.over(1000.0)


def test_a_move_is_kept_from_before_its_first_motion_to_after_its_last():
    m = _seen([(10.0, 0), (20.0, 0), (20.5, 1), (21.0, 2), (30.0, 2)])
    assert m.span() == (20.5 - LEAD_S, 21.0 + TAIL_S)


def test_slow_creep_is_motion():
    m = _seen([(float(t), 0.05 * t) for t in range(60)])  # 0.05 deg a pass: no two passes differ by MOVED
    assert m.span() is not None and not m.over(59.0)


def test_a_stretch_is_over_once_still_and_a_short_rest_does_not_cut_it():
    m = _seen([(0.0, 0), (1.0, 5)])
    assert not m.over(1.0 + STILL_S - 0.1) and m.over(1.0 + STILL_S + 0.1)


@pytest.mark.parametrize("stop", ["fault", "stopped"])
def test_a_stop_that_moved_nothing_is_kept(stop):
    m = _seen([(0.0, 0), (9.0, 0)])
    m.see(10.0, [0.0] * 6, stop)
    assert m.span() == (10.0 - LEAD_S, 10.0 + TAIL_S)
    m.see(20.0, [0.0] * 6, stop)
    assert m.over(20.0), "a held stop is still"
    assert _seen([(0.0, 0), (10.0, 0)], stop).span() is None, "it stood stopped from the start: nothing happened"


def test_the_switch_is_kept_over_a_restart_one_a_machine_kind(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    assert Switch("real", True).on and not Switch("emu", False).on
    Switch("real", True).set(False)
    Switch("emu", False).set(True)
    assert not Switch("real", True).on and Switch("emu", False).on
    (tmp_path / "autorecord.real.json").write_text("{")
    assert Switch("real", True).on


def test_a_choice_that_cannot_be_saved_is_refused_and_changes_nothing(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    s = Switch("real", True)

    def full(*_a, **_k):
        raise OSError("disk full")

    monkeypatch.setattr(autorecord.durable, "replace_file", full)
    with pytest.raises(ValueError, match="disk full"):
        s.set(False)
    assert s.on


# ---- who records, and when (the watchdog's pass, realsessionrec.watch) ----


class _Bench:
    """A live machine in state `on` whose cranks the test moves; attach and the files are recorded, not made."""

    def __init__(self, monkeypatch, tmp_path):
        monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
        self.t, self.deg, self.state, self.saved = 0.0, 0.0, "on", []
        machine = resting_machine(status=lambda: Status(np.zeros(6), np.full(6, self.deg * DEG), self.state))
        self.host = host_stub(t=0.0)
        session = session_stub(machine=machine, host=self.host)
        monkeypatch.setattr(realrecord.ServedRecording, "attach", lambda rec, host, *a, **k: setattr(rec, "t0", host.t))
        monkeypatch.setattr(realrecord.ServedRecording, "detach", lambda rec: None)
        monkeypatch.setattr(realrecord, "camera_of", lambda live: None)
        monkeypatch.setattr(realsessionrec.recimu, "pinned", lambda m: __import__("contextlib").nullcontext())
        monkeypatch.setattr(
            realsessionrec.runfiles,
            "save_soon",
            lambda live, rec, ended: self.saved.append((rec.meta.get("auto", False), ended)),
        )
        recs = SimpleNamespace(
            session_rec=None, recording=None, auto_retry_t=0.0, auto=Switch("real", True), saving=set()
        )
        self.live = SimpleNamespace(
            absent=False, spec="real:/dev/x", recs=recs, session=session, swap=session.runner.lock, _out=self._told
        )

    def _told(self, m):
        raise AssertionError(m)

    def run(self, seconds: float, speed: float = 0.0):
        for _ in range(round(seconds * 10)):
            self.t += 0.1
            self.deg += 0.1 * speed
            self.host.t = self.t
            realsessionrec.watch(self.live)

    @property
    def shown(self):
        r = realsessionrec.state(self.live, self.t)
        return None if r is None else r["kind"]

    def rec(self, action, **k):
        realsessionrec.verb(self.live, None, {"type": "rec", "action": action, **k})


@pytest.fixture
def bench(monkeypatch, tmp_path):
    monkeypatch.setattr(realsessionrec.leasing, "owner_meta", lambda live, page: {})
    return _Bench(monkeypatch, tmp_path)


def test_a_still_machine_is_never_recorded_however_long(bench):
    bench.run(3 * realsessionrec.MAX_S)
    assert bench.shown is None and bench.saved == []
    bench.state = "off"
    bench.run(1)
    assert bench.saved == []


def test_each_stretch_of_motion_is_one_recording(bench):
    for _ in range(2):
        bench.run(10)
        assert bench.shown is None
        bench.run(3, speed=5)
        assert bench.shown == "auto"
        bench.run(STILL_S + 1)
    assert bench.shown is None and bench.saved == [(True, "still")] * 2


def test_record_takes_over_from_the_automatic_one_and_end_gives_it_back(bench):
    bench.run(3, speed=5)
    bench.rec("start", name="mine")
    assert bench.saved == [(True, "yielded")] and bench.shown == "session"
    bench.run(60)  # (still: a recording someone asked for goes on)
    assert bench.shown == "session"
    bench.rec("end")
    assert bench.saved[-1] == (False, "ended") and bench.shown is None
    bench.run(10)
    assert bench.shown is None
    bench.run(3, speed=5)
    assert bench.shown == "auto"


def test_record_pressed_while_it_waits_leaves_no_automatic_file(bench):
    bench.run(10)
    bench.rec("start", name="mine")
    assert bench.shown == "session" and bench.saved == []


def test_the_switch_during_a_persons_recording_only_says_what_follows(bench):
    bench.rec("start", name="mine")
    bench.rec("auto", on=False)
    bench.run(3, speed=5)
    assert bench.shown == "session"
    bench.rec("end")
    bench.run(5, speed=5)
    assert bench.shown is None and bench.saved == [(False, "ended")]
    bench.rec("auto", on=True)
    bench.run(3, speed=5)
    assert bench.shown == "auto"


def test_the_switch_off_ends_the_automatic_one_with_what_it_has(bench):
    bench.run(3, speed=5)
    bench.rec("auto", on=False)
    bench.run(0.1)
    assert bench.shown is None and bench.saved == [(True, "off")]
    bench.run(3, speed=5)
    assert bench.shown is None and len(bench.saved) == 1


def test_end_does_not_end_the_automatic_one_and_says_how_to(bench):
    bench.run(3, speed=5)
    with pytest.raises(ValueError, match="rec auto --no-on"):
        bench.rec("end")
    assert bench.shown == "auto"


# ---- what is written ----


def test_the_files_hold_the_stretch_and_its_start_and_end(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    rec = realrecord.ServedRecording("a", "a", {"auto": True})
    rec._tap.machine = SimpleNamespace(has_firmware=False)
    for k in range(1000):
        t = k / 10
        rec._tap.record_tick(t, 0.0, np.full(6, k), np.zeros(6), np.zeros(6), np.zeros(6))
        rec._tap.frame_seen(t, None if k % 2 else np.full((3, 2), float(k)), t, None)
        rec.sent.append((t, np.full(6, k)))
    rec.events = [{"t": t, "kind": n} for t, n in ((0.0, "rec_start"), (1.0, "esp"), (51.0, "move"), (99.0, "rec_end"))]
    whole, sent, events = rec.kept()
    assert len(whole.tick_t) == len(sent) == 1000 and len(events) == 4
    rec.motion = _seen([(0.0, 0), (50.0, 5), (52.0, 9)])
    run, sent, events = rec.kept()
    assert run.tick_t[0] == pytest.approx(48.0) and run.tick_t[-1] == pytest.approx(54.0)
    assert run.sent[0, 0] == 480 and len(sent) == len(run.tick_t) == len(run.frame_t) == len(run.frame_px) == 61
    first = run.frame_px[0]
    assert first is not None and first[0, 0] == 480 and run.frame_px[1] is None
    assert [(e["kind"], e["t"]) for e in events] == [("rec_start", 48.0), ("move", 51.0), ("rec_end", 54.0)]
    json.dumps(events)
