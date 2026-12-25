"""Who ends a trial when something takes its place, its start fails half way or its session goes (host/served/realhold.py `make_way`, `close`; #1955),
on the served machine's own start, install and demote with a stand-in session; through the emulated hub: tests/test_run_replaced_emu.py."""

from __future__ import annotations

import threading
from types import SimpleNamespace
from typing import Any

import pytest

from host.rtclient.conn import RtRpcRefused
from host.safety import certify
from host.served import realcmd, realhold, realmodes, realrecord, realsessionrec, runfiles
from host.served.realmodes import Plan, Request
from host.served.realmove import Go
from host.session.host import Hold
from tests.machinestub import Answer
from tests.test_real_stop_epoch import balance_fakes, make_live, plan_stub

TRIAL = "a balance trial took its place"


class Served:
    """The served machine of tests/test_real_stop_epoch.py, on, and `ends`: what ended on it, in order: (which run, what is made of it, why);
    `under_lock`: the runs for which that was made while the tick's lock was held."""

    def __init__(self, monkeypatch, tmp_path):
        monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
        self.patch, self.ends, self.under_lock = monkeypatch, [], []
        self.live, self.said = make_live(monkeypatch, lambda live: None)
        balance_fakes(monkeypatch, self.live)
        monkeypatch.setattr(self.live.trials.finishes, "run", lambda job: job())
        monkeypatch.setattr(
            realmodes, "finish_trial", lambda live, tr, mt, why, *a: self.end(tr.record, "verdict", why)
        )
        monkeypatch.setattr(runfiles, "save_soon", lambda live, rec, why: self.end(rec.name, "tape", why))

    def end(self, run: str, what: str, why: str) -> None:
        free: list = []
        lock = self.live.session.runner.lock
        t = threading.Thread(target=lambda: free.append(lock.acquire(blocking=False) and lock.release() is None))
        t.start()
        t.join()
        self.ends.append((run, what, why))
        if free != [True]:
            self.under_lock.append(run)

    def trial(self, record: str | None) -> None:
        p = Plan(Request("balance", 60.0, 0.25, record, "home"), "S1", 0.25)
        self.patch.setattr(realmodes, "plan", lambda snap, msg: p)
        realmodes.start(self.live, 1, {"type": "mode", "mode": "balance"})

    def tapped(self) -> str | None:
        """Whose recording the runner's sent log is teed to: the tap itself, not what the served machine says of it."""
        log = self.live.session.runner.sent_log
        rec = self.live.recs.recording
        assert (log is None) == (rec is None) and (rec is None or log is rec.sent)
        return None if rec is None else rec.name


@pytest.fixture
def served(monkeypatch, tmp_path) -> Served:
    return Served(monkeypatch, tmp_path)


def _mode() -> Any:
    return SimpleNamespace(label="stream", outcome=None)


@pytest.mark.parametrize("record", ["one", None])
def test_a_mode_that_takes_a_trials_place_ends_it_once(served, record):
    served.trial(record)
    assert served.tapped() == record and not served.ends
    mode = _mode()
    served.live.drive(1, mode)
    why = "a stream took its place"
    want = [(record, "verdict", why)] + ([(record, "tape", why)] if record else [])
    assert served.ends == want
    assert served.live.session.host.mode is mode and served.live.trials.trial is None and served.tapped() is None
    served.live.drive(1, _mode())
    assert served.ends == want  # (nothing runs: nothing ends)
    assert not served.under_lock


def test_a_trial_whose_time_is_up_is_not_done_when_something_takes_its_place(served):
    """Its ball was still being put down (host/served/realhold.py `_level_first`)."""
    served.trial("one")
    served.live.session.host.t = served.live.trials.trial.secs + 1.0
    served.live.drive(1, _mode())
    assert served.ends == [("one", what, "a stream took its place") for what in ("verdict", "tape")]


def test_a_scripts_own_recording_ends_with_the_script(served):
    _moving(served)
    served.live.drive(1, _mode(), recording=realrecord.ServedRecording("routine", "a routine", {}))
    assert served.tapped() == "routine"
    served.live.drive(1, _mode())
    assert served.ends == [("routine", "tape", "a stream took its place")] and served.tapped() is None


def test_a_park_is_named_as_one(served):
    served.trial("one")
    served.live.drive(1, Go(plan_stub(60.0), park=True))
    assert {why for _, _, why in served.ends} == {"a park took its place"}


def _moving(served) -> Go:
    """A Move under way with no trial and no recording."""
    go = Go(plan_stub(60.0), t0=0.0)
    served.live.session.host.mode = go
    return go


@pytest.mark.parametrize("why", ["a stream took its place", TRIAL])
def test_a_move_alone_ends_there_and_is_told_what_took_its_place(served, why):
    """No watch has looked for as long as it moved: what takes its place starts from motion, though the machine is held for it on the way."""
    go = _moving(served)
    if why == TRIAL:
        served.trial("one")
    else:
        served.live.drive(1, _mode())
    assert go.cut == why and served.live.idle.moved["why"] == why and not served.ends


def test_a_second_trial_takes_the_tap_from_the_first(served):
    served.trial("one")
    served.trial("two")
    assert served.ends == [("one", "verdict", TRIAL), ("one", "tape", TRIAL)]
    assert served.tapped() == "two" and served.live.trials.trial.record == "two" and not served.under_lock


def test_a_verdict_that_fails_costs_neither_the_tape_nor_the_start_that_took_the_trials_place(served, monkeypatch):
    """The second trial is installed and drives by then: a start refused would say otherwise."""

    def broken(job):
        raise RuntimeError("probe: no thread for the verdict")

    served.trial("one")
    monkeypatch.setattr(served.live.trials.finishes, "run", broken)
    served.trial("two")
    assert served.ends == [("one", "tape", TRIAL)]
    assert served.tapped() == "two" and served.live.trials.trial.record == "two"
    assert [m["message"] for m in served.said if m.get("type") == "error"] == [
        "what ran before was not saved whole: RuntimeError: probe: no thread for the verdict"
    ]


def test_a_save_that_fails_after_a_start_leaves_the_next_one_made(served):
    """A start can take off two recordings: the run's own and the automatic one."""
    made: list[str] = []
    with realsessionrec.handover(served.live, served.live.session) as given:
        given += [lambda: 1 / 0, lambda: made.append("the automatic recording")]
    assert made == ["the automatic recording"] and "ZeroDivisionError" in served.said[-1]["message"]


@pytest.mark.parametrize("fails", ["the daemon", "its recording", "its trial"])
def test_a_trial_whose_start_fails_after_the_first_made_way_leaves_nothing_on(served, monkeypatch, fails):
    """Before anything of it is in, before its recording is on the tap, or after: the plate holds, no tap is left, and the next recorded trial starts."""

    def broken(*a, **k):
        raise RuntimeError("probe: half way")

    served.trial("one")
    with monkeypatch.context() as m:
        where = {
            "the daemon": (served.live.session.runner.machine, "resume_motion"),
            "its recording": (realrecord.ServedRecording, "attach"),
            "its trial": (realmodes, "Trial"),
        }
        m.setattr(*where[fails], broken)
        with pytest.raises(RuntimeError, match="half way"):
            served.trial("two")
    why = "its start failed: probe: half way"
    own = [("two", "tape", why)] if fails == "its trial" else []
    assert served.ends == [("one", "verdict", TRIAL), ("one", "tape", TRIAL), *own] and not served.under_lock
    assert isinstance(served.live.session.host.mode, Hold) and served.live.trials.trial is None
    assert served.tapped() is None
    served.trial("three")
    assert served.tapped() == "three"


@pytest.mark.parametrize("asked", ["load_trajectory", "start_trajectory"])
def test_a_start_that_fails_ends_nothing_of_what_took_the_machine_meanwhile(served, asked):
    """Two starts at once: the park's path, or its start, is refused because a trial has come in its place."""
    served.live.consistency.look("imu", True)  # (nothing ran before the park: a start from rest)

    class Beaten(Answer):
        def wait(self) -> str:
            served.trial("one")
            raise RtRpcRefused("another trajectory came in its place")

    served.live.session.runner.machine.client.answers[asked] = [Beaten()]
    with pytest.raises(ValueError, match="came in its place"):
        served.live.drive(1, Go(plan_stub(60.0), park=True))
    assert not served.ends and served.tapped() == "one" and served.live.trials.trial.record == "one"
    assert not isinstance(served.live.session.host.mode, Hold)


def test_a_refused_start_ends_nothing(served):
    served.trial("one")
    work = certify.Work(served.live.stops)
    served.live.stops.epoch += 1  # a Stop since the start was admitted
    with pytest.raises(ValueError, match="a Stop came"):
        served.live.drive(1, _mode(), work=work)
    assert not served.ends and served.tapped() == "one" and served.live.trials.trial.record == "one"


def test_a_trial_refused_for_the_session_recording_ends_nothing(served):
    served.trial(None)
    first = served.live.trials.trial
    served.live.recs.session_rec = realrecord.ServedRecording("session", "a session", {})
    with pytest.raises(ValueError, match="the session recording session is on"):
        served.trial("two")
    assert not served.ends and served.live.trials.trial is first


def test_a_trial_under_the_name_of_the_one_it_would_replace_is_refused_and_ends_nothing(served):
    """One name is one tape: the first run's would be written under it, and the second's lost at its end."""
    served.trial("one")
    first = served.live.trials.trial
    with pytest.raises(ValueError, match="one.*being taken or written"):
        served.trial("one")
    assert not served.ends and served.live.trials.trial is first and served.tapped() == "one"


def _a_trial(served) -> None:
    served.trial("one")


def _a_session(served) -> None:
    realsessionrec.start(served.live, "one", None)


def _a_routine(served, record: str | None = "one") -> None:
    loaded = SimpleNamespace(name="r", params={}, meta={}, script=lambda: SimpleNamespace(label="a routine"))
    served.patch.setattr(realcmd.routinerun, "resolve", lambda msg: loaded)
    realcmd.record(served.live, 1, {"type": "script", "routine": "r", "record": record})


@pytest.mark.parametrize("start", [_a_trial, _a_session, _a_routine])
def test_a_name_whose_tape_is_being_written_is_refused(served, start):
    """Its files are not there yet: only the host knows that it is taken."""
    served.live.recs.saving.add("one")
    with pytest.raises(ValueError, match="one.*being taken or written"):
        start(served)
    assert served.live.recs.session_rec is None and served.tapped() is None


def test_a_routine_run_again_while_its_first_tape_is_being_written_gets_a_name_of_its_own(served):
    """The hub stamps that name itself, to the second: nobody could choose another."""
    started: list[str] = []
    clock = SimpleNamespace(localtime=lambda now: None, strftime=lambda form, t: "0101000000")
    served.patch.setattr(realcmd.routinerun, "time", clock)
    served.patch.setattr(realcmd.realscripts, "start", lambda live, page, loaded, rec: started.append(rec.name))
    served.live.recs.saving.add("r-0101000000")
    _a_routine(served, record=None)
    assert started == ["r-0101000000-2"]


def test_a_session_recording_started_again_while_its_first_tape_is_being_written_gets_a_name_of_its_own(served):
    served.patch.setattr(realrecord, "stamp_name", lambda machine, what: f"{what}-0101-000000")
    served.live.recs.saving.add("session-0101-000000")
    realsessionrec.start(served.live, None, None)
    assert served.live.recs.session_rec.name == "session-0101-000000-2"


def test_a_session_that_goes_during_a_move_leaves_its_end_to_the_watchdog(served):
    go = _moving(served)
    realhold.close(served.live)
    assert served.live.session.host.mode is go and served.live.idle.moved is None and not served.ends


def test_a_session_that_goes_ends_its_trial(served):
    served.trial("one")
    realhold.close(served.live)
    assert served.ends == [("one", "verdict", "closed"), ("one", "tape", "closed")]
    assert served.live.trials.trial is None and served.tapped() is None
    realhold.close(served.live)
    assert len(served.ends) == 2 and not served.under_lock  # (nothing runs: nothing ends)


def test_a_session_goes_whatever_its_recordings_do(served, monkeypatch):
    """A failure while they end is said and stops neither the other one's end nor what follows: the stop to the drives (host/served/realend.py)."""
    served.trial("one")
    monkeypatch.setattr(realhold.realsessionrec, "finish", lambda live, why: 1 / 0)
    realhold.close(served.live)
    assert [e[1] for e in served.ends] == ["verdict", "tape"]
    served.trial("two")
    monkeypatch.setattr(served.live.recs.recording, "detach", lambda: 1 / 0)
    realhold.close(served.live)
    assert served.live.recs.recording is None
