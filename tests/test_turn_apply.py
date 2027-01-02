"""#1668: a leg a fresh trusted camera pose puts a whole turn off (`Turns.bad`: host/served/realturn.py settle) starts the camera apply
(host/camera/visioncal.py `calibrate`) by the host itself while the machine is off or stopped — driven, the slip alarm stops it first
(host/calrun/slipguard.py, unchanged; here: nothing starts). The Powerup look (host/served/realpowerup.py) drives the waiting session's
`power_step` (host/served/realreprobe.py), whose settle makes the leg `bad`, and reads the finished job's outcome (`vc.result`, set by
host/camera/visionzero.py's job, never raised) at the next look: a refusal is logged once and retried after a backoff, bounded times per
episode; a success is logged with its rev. The fake vision mirrors VisionCal's start/finish contract and records each start."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, cast

import numpy as np

from hwc.motor.linkvocab import Status
from host.link.calmodel import TURN
from host.served import realturn
from host.served.realpowerup import Powerup
from host.served.realreprobe import Waiting
from hwc.serve.machine.reading import Reading
from space.scene import home_pose
from tests.livestub import host_stub, live_stub, resting_machine, session_stub

LEGS = list(range(6))
FINISH = ("calib", 7, False)


class _Vc:
    """The vision calibration stand-in, mirroring VisionCal's contract (host/camera/visioncal.py): `calibrate` arms (issuer, epoch),
    clears `result` and sets `busy`; the job then finishes (`finish(out)`: busy clear, `result` the job's {ok, msg, …}, as
    host/camera/visionzero.py returns it — never by raising). `finish_as_voided_by(current)`: the job's Stop check
    (visionzero._voided through StopAdmission.check: an epoch that is not the current Stop count raises) as the fake's one-line mirror;
    the real check is covered by tests/test_stop_rule.py."""

    def __init__(self, busy: bool = False) -> None:
        self.busy = busy
        self.calls: list = []
        self.issuer: tuple = (None, None)
        self.epoch = None
        self.result: dict | None = None

    def calibrate(self, who=None, client=None, epoch=None) -> None:
        self.calls.append((who, client, epoch))
        self.issuer, self.epoch, self.result, self.busy = (who, client), epoch, None, True

    def finish(self, out: dict) -> None:
        self.busy = False
        self.result = {"at": 0.0, **out}

    def finish_as_voided_by(self, current: int) -> bool:
        """True: the start was admitted under a Stop count that has moved on, so the job ends voided, writing nothing."""
        if self.epoch is not None and self.epoch != current:
            self.finish({"ok": False, "msg": "not run: a Stop came while it was certified"})
            return True
        return False


def _rig(state: str = "off", busy: bool = False, finish=FINISH):
    """A waiting session whose leg 2 reads a whole turn off the camera's 0 (camera: every leg at 0, fresh), in `state`; the vision stand-in
    and the Powerup over a live stub holding both. Returns (session, vision, logged, powerup, box): `box['st']` is the status the machine
    gives next (a test stops or moves the machine by replacing it), `box['now']` the session clock's now, `box['epoch']` the live's
    admitted Stop count (a test admits a Stop by bumping it). `finish` is the waiting session's finish tuple (None: the keeper is already
    started, so a recovered look ends the wait without starting one)."""
    logged: list = []
    q = np.zeros(6)
    q[2] = TURN
    box = {
        "st": Status(
            np.zeros(6),
            q,
            state=state,
            drives=("on",) * 6 if state == "on" else ("off",) * 6,
            fault=None,
        ),
        "now": 100.0,
        "epoch": 0,
    }
    host = host_stub(
        t=0.0,
        enc=Reading(*np.zeros((3, 6))),
        ik=SimpleNamespace(reach=lambda p: (np.zeros(6), np.ones(6, bool))),
    )
    host.finder.camera = cast(Any, SimpleNamespace(fresh=lambda t: home_pose(), age=lambda t: 0.0))
    turns = realturn.Turns()
    turns.gone = {2}
    s = session_stub(
        waiting=Waiting(LEGS, "first", finish),
        reprobe=lambda: [],
        machine=resting_machine(status=lambda: box["st"]),
        host=host,
        calib=SimpleNamespace(zero_error=np.zeros(6)),
        keeper=None,
        turns=turns,
        clock=SimpleNamespace(now=lambda: box["now"], sleep=lambda _s: None),
        log=SimpleNamespace(add=lambda kind, **kw: logged.append((kind, kw))),
    )
    vc = _Vc(busy)
    live = live_stub(snapshot=lambda: (s, None), vision=vc, admitted_epoch=lambda: box["epoch"])
    return s, vc, logged, Powerup(cast(Any, live)), box


def test_the_host_starts_the_camera_apply_itself_when_a_leg_reads_a_whole_turn_off_while_stopped():
    s, vc, logged, powerup, _box = _rig()
    assert powerup.look() is False  # (still waiting: the bad leg holds it)
    assert 2 in s.turns.bad
    assert vc.calls == [("host", None, 0)]
    started = [kw for kind, kw in logged if kind == "turn_apply"]
    assert len(started) == 1 and started[0]["legs"] == [2] and "whole turn" in started[0]["why"]


def test_a_second_whole_turn_reading_in_the_same_episode_starts_no_second_apply():
    s, vc, _logged, powerup, _box = _rig()
    powerup.look()
    powerup.look()  # the same reading again: the episode is the same one
    assert 2 in s.turns.bad and vc.calls == [("host", None, 0)]


def test_nothing_starts_while_driven_and_the_same_episode_starts_once_stopped():
    s, vc, _logged, powerup, box = _rig(state="on")
    powerup.look()
    assert 2 in s.turns.bad and vc.calls == []  # (driven: the slip alarm stops the machine first, unchanged)
    q = box["st"].q
    box["st"] = Status(np.zeros(6), q, state="stopped", drives=("off",) * 6, fault=None)
    powerup.look()
    assert vc.calls == [("host", None, 0)]


def test_nothing_starts_while_the_vision_thread_is_busy_and_a_later_look_starts_it():
    s, vc, _logged, powerup, _box = _rig(busy=True)
    powerup.look()
    assert 2 in s.turns.bad and vc.calls == []
    vc.busy = False
    powerup.look()
    assert vc.calls == [("host", None, 0)]


def test_a_new_episode_after_the_bad_emptied_starts_the_apply_again():
    s, vc, logged, powerup, box = _rig()
    powerup.look()
    vc.finish({"ok": True, "rev": 8, "msg": "re-zeroed all six legs (rev 8)"})  # (the job finished ok)
    assert s.turns.confirm([2]) == [2] and not s.turns.bad  # (the apply confirmed leg 2: the episode ended)
    q = np.zeros(6)
    q[3] = TURN  # leg 3 now reads a whole turn off: a new episode
    box["st"] = Status(np.zeros(6), q, state="off", drives=("off",) * 6, fault=None)
    s.turns.gone = {3}
    powerup.look()
    assert 3 in s.turns.bad and vc.calls == [("host", None, 0)] * 2
    assert [kw["legs"] for kind, kw in logged if kind == "turn_apply"] == [[2], [3]]
    done = [kw for kind, kw in logged if kind == "turn_apply_done"]
    assert len(done) == 1 and done[0]["ok"] is True and done[0]["rev"] == 8 and done[0]["legs"] == [2]


def _done(logged: list) -> list:
    return [kw for kind, kw in logged if kind == "turn_apply_done"]


def test_a_refused_apply_is_logged_once_and_retried_after_the_backoff_not_before():
    s, vc, logged, powerup, box = _rig()  # (clock at 100 s)
    powerup.look()
    assert vc.calls == [("host", None, 0)]
    vc.finish(
        {"ok": False, "msg": "the two stills disagree: the plate moved"}
    )  # (the job refused, result.ok False, nothing raised)
    powerup.look()  # (the next look reads the outcome: logged once, retry armed at +10 s)
    powerup.look()  # (looks again before the backoff: neither re-logged nor retried)
    assert 2 in s.turns.bad and vc.calls == [("host", None, 0)]
    done = _done(logged)
    assert len(done) == 1 and done[0]["ok"] is False and done[0]["legs"] == [2] and "disagree" in done[0]["msg"]
    box["now"] += 9.9
    powerup.look()
    assert vc.calls == [("host", None, 0)]  # (not before the backoff)
    box["now"] += 0.1  # (exactly the backoff)
    powerup.look()
    assert vc.calls == [("host", None, 0)] * 2  # (retried on the later look)
    assert len(_done(logged)) == 1
    assert realturn.APPLY_RETRY_S == 10.0


def test_after_three_refused_applies_the_host_stops_retrying_and_says_so():
    s, vc, logged, powerup, box = _rig()
    for i in range(3):
        powerup.look()  # (starts the next try: the first, then each one after its backoff)
        assert len(vc.calls) == i + 1
        vc.finish({"ok": False, "msg": f"refusal {i + 1}: no trusted still"})
        powerup.look()  # (the outcome is read and logged)
        box["now"] += 10.0
    powerup.look()
    powerup.look()
    assert vc.calls == [("host", None, 0)] * 3  # (bounded: no fourth ask however long the episode lasts)
    done = _done(logged)
    assert [d["ok"] for d in done] == [False] * 3
    exhausted = [d for d in done if d.get("exhausted")]
    assert len(exhausted) == 1  # (the stopping is said once)
    view = realturn.waiting_view(s)
    assert view is not None and view["next"] == ["cal vision-apply"]  # (the operator's step remains)
    assert realturn.APPLY_MAX_FAILS == 3


def test_a_successful_apply_outcome_is_logged_once_with_its_rev():
    s, vc, logged, powerup, box = _rig(finish=None)
    powerup.look()
    assert vc.calls == [("host", None, 0)]
    vc.finish({"ok": True, "rev": 8, "msg": "re-zeroed all six legs (rev 8)"})
    s.turns.confirm(range(6))  # (the job confirms every leg on success, host/camera/visionzero.py)
    assert powerup.look() is True  # (the wait ends; the outcome is read before that look's settle replaces the turns)
    done = _done(logged)
    assert len(done) == 1 and done[0]["ok"] is True and done[0]["rev"] == 8 and done[0]["legs"] == [2]


def test_a_stop_after_admission_voids_the_job_and_the_retry_carries_the_new_epoch():
    s, vc, logged, powerup, box = _rig()
    powerup.look()
    assert vc.calls == [("host", None, 0)]  # (admitted under Stop count 0)
    box["epoch"] = 1  # (a Stop is admitted while the job runs: the count moves on)
    assert vc.finish_as_voided_by(box["epoch"]) is True  # (the job ends voided, writing nothing)
    powerup.look()  # (the voided outcome is read like any refusal: logged once, retry after the backoff)
    powerup.look()
    done = _done(logged)
    assert len(done) == 1 and done[0]["ok"] is False and "Stop came" in done[0]["msg"]
    assert vc.calls == [("host", None, 0)]  # (not retried before the backoff)
    box["now"] += 10.0
    powerup.look()
    assert vc.calls == [("host", None, 0), ("host", None, 1)]  # (admitted afresh under the new Stop count)


def test_repeated_operator_supersede_of_the_host_apply_counts_toward_the_cap_and_stops_the_host():
    s, vc, _logged, powerup, box = _rig()

    def host_starts() -> int:
        return sum(1 for who, _client, _epoch in vc.calls if who == "host")

    for i in range(realturn.APPLY_MAX_FAILS):
        powerup.look()  # (the host starts its apply)
        assert host_starts() == i + 1
        vc.finish({"ok": False, "msg": "the host apply was refused"})  # (its job ends refused)
        vc.calibrate(
            who="operator", client="page"
        )  # (the operator asks its own apply before a look reads the host's outcome)
        vc.finish(
            {"ok": False, "msg": "the operator apply was refused"}
        )  # (that result, not the host's, is what the next look finds)
        powerup.look()  # (the superseded start is dropped and counted like a refusal; the backoff arms)
        box["now"] += realturn.APPLY_RETRY_S
    powerup.look()
    box["now"] += realturn.APPLY_RETRY_S
    powerup.look()
    assert host_starts() == realturn.APPLY_MAX_FAILS  # (bounded: a supersede loop cannot keep the host asking forever)
    assert s.turns.apply_fails == realturn.APPLY_MAX_FAILS and s.turns.apply_exhausted


def test_a_successful_recovery_look_with_no_bad_leg_starts_no_spurious_apply():
    s, vc, _logged, powerup, _box = _rig(finish=None)
    powerup.look()
    assert vc.calls == [("host", None, 0)] and 2 in s.turns.bad
    vc.finish({"ok": True, "rev": 8, "msg": "re-zeroed all six legs (rev 8)"})
    s.turns.confirm(range(6))  # (the apply confirmed every leg: the episode is over, `bad` empty)
    assert powerup.look() is True  # (the successful-recovery look)
    assert not s.turns.bad
    assert vc.calls == [("host", None, 0)]  # (one start only: with nothing bad, no start — its legs would be [])


def test_a_finished_but_unread_outcome_keeps_the_latch_and_starts_no_second_apply():
    s, vc, _logged, powerup, _box = _rig()
    powerup.look()
    assert vc.calls == [("host", None, 0)]
    vc.busy = False  # (the job ended, its thread clear; the outcome is still unread: `vc.result` is still the object at the start)
    powerup.look()
    powerup.look()
    assert vc.calls == [("host", None, 0)]  # (the pending latch holds: one start per try, read before any retry)
    assert s.turns.apply_pending is not None


def test_a_calibrate_value_error_busy_or_stopping_starts_nothing_and_the_next_try_starts():
    s, vc, logged, powerup, _box = _rig()
    real_calibrate = vc.calibrate

    def busy_start(who=None, client=None, epoch=None):
        raise ValueError("vision: busy (calibrate): wait for it")

    cast(Any, vc).calibrate = busy_start
    powerup.look()  # (settle makes leg 2 bad; the start is refused busy: nothing starts, nothing pending)
    assert 2 in s.turns.bad and vc.calls == [] and s.turns.apply_pending is None
    assert [kind for kind, _kw in logged if kind == "turn_apply"] == []
    assert realturn.maybe_apply(s, s.turns, vc, 0) is False  # (the ValueError is caught here, not raised)
    assert s.turns.apply_fails == 0 and s.turns.apply_pending is None  # (not counted, no backoff: a later look retries)
    vc.calibrate = real_calibrate
    assert realturn.maybe_apply(s, s.turns, vc, 0) is True
    assert vc.calls == [("host", None, 0)] and s.turns.apply_pending is not None
