"""#1122 (#1109): a drive command that waited in the hub's inbox with no command running is refused, not run late, and one that waited behind a
running command (or only ends something) is not; a start a `mode idle` came after (certifying or queued) is not run either."""

from __future__ import annotations

from hwc.motor.fwcfg import const
from host.contract.verbtable import VERBS
from types import SimpleNamespace
from typing import Any

import pytest

from host.contract.verbtable import VERBS as verbs
from host.safety import certify
from host.served import reallive, realscripts
from hwc.serve.inbox import Waiting
from tests.manualclock import ManualClock
from tests.certify_support import Call
from tests.livestub import admitted, double_live, session_stub

POLICY = verbs.policy_for("real")
DRIVE = {"type": sorted(t for t in POLICY.drives if t not in {v.type for v in verbs.rows() if v.stop_now})[0]}
STOP = {"type": "power", "action": "stop"}

BOUND = const("USB_QUIET")


def test_the_bound_is_the_g474s_own_host_silence_budget():
    assert BOUND == 0.25  # FW_USB_QUIET (fw_cfg.h): the one source


def test_a_drive_that_waited_idle_past_the_bound_is_stale_and_a_fresh_one_is_not():
    clock = ManualClock(100.0)
    w = Waiting(BOUND, VERBS.only_ends, clock)
    old, new = dict(DRIVE), dict(DRIVE)
    w.queued(old)
    clock.t += 13.0  # the thread was starved for 13 s (#1109)
    w.queued(new)
    clock.t += 0.01
    assert "13.0 s" in w.refusal(old, POLICY) and w.refusal(new, POLICY) == ""


def test_time_spent_running_another_command_is_not_waiting():
    clock = ManualClock(100.0)
    w = Waiting(BOUND, VERBS.only_ends, clock)
    first, second = dict(DRIVE), dict(DRIVE)
    w.queued(first)
    w.queued(second)
    clock.t += 120.0  # the first runs for 120 s (a certification): its page is told when it is done
    assert w.refusal(first, POLICY)  # (it waited with nothing running: nothing was said to have run)
    w.ran(120.0)
    assert w.refusal(second, POLICY) == ""


@pytest.mark.parametrize(
    "msg",
    [
        STOP,
        {"type": "power", "action": "release"},
        {"type": "power", "action": "motor", "state": "off"},
        {"type": "mode", "mode": "idle"},
        {"type": "calrun", "action": "job.stop"},
        {"type": "ping"},
    ],
    ids=lambda m: " ".join(m.values()),
)
def test_a_command_that_only_ends_something_and_a_non_drive_are_never_stale(msg):
    """Refused for its age, a Hold leaves what it was sent to end running."""
    clock = ManualClock(100.0)
    w = Waiting(BOUND, VERBS.only_ends, clock)
    w.queued(msg)
    clock.t += 30.0
    assert w.refusal(msg, POLICY) == ""


def test_a_dropped_command_leaves_nothing_behind():
    w = Waiting(BOUND, VERBS.only_ends, ManualClock(100.0))
    msg = dict(DRIVE)
    w.queued(msg)
    w.forget(msg)
    assert w.idle(msg) == 0.0


def test_the_command_loop_refuses_a_stale_drive_and_runs_a_fresh_one():
    ran: list[dict] = []
    said: list = []

    def run_command(self, page, msg):
        ran.append(msg)

    live = double_live(said.append, body={"run_command": run_command})
    live.policy = POLICY
    clock = ManualClock(100.0)
    live.waiting = Waiting(BOUND, VERBS.only_ends, clock)
    old, new = dict(DRIVE, n=1), dict(DRIVE, n=2)
    for msg in (old, new):
        live.waiting.queued(msg)
        live.inbox.put(7, msg)
        if msg is old:
            clock.t += 13.0
    clock.t += 0.01
    live.run_queued()
    assert ran == [new]
    refused = [m for m in said if isinstance(m, dict) and m.get("type") == "refused"]
    assert len(refused) == 1 and "not run" in refused[0]["message"], said


def test_a_drive_queued_before_a_recalibration_does_not_run_in_the_middle_of_it():
    ran: list[dict] = []
    said: list = []
    live = double_live(said.append, body={"run_command": lambda self, page, msg: ran.append(msg)})
    live.policy = POLICY
    live.waiting = Waiting(BOUND, VERBS.only_ends, ManualClock(100.0))
    msg = dict(DRIVE)
    live.waiting.queued(msg)
    live.inbox.put(7, msg)
    live.recal.running = True
    live.run_queued()
    assert ran == []
    assert [m["code"] for m in said if isinstance(m, dict) and m.get("type") == "refused"] == ["under_calibration"], (
        said
    )


def _ending_live(monkeypatch, said: list, ran: list) -> Any:
    """A hub whose commands are admitted, queued and taken as they are (RealLive.command, run_queued), with handlers that record."""
    monkeypatch.setattr(reallive.realcmd, "admit", lambda live, msg, page: True)  # (its gates are other tests')
    monkeypatch.setattr(reallive.realcmd.verbs, "handler_for", lambda table, msg: lambda live, page, m: ran.append(m))
    live = double_live(said.append, session=session_stub(log=SimpleNamespace(add=lambda kind, **f: None)))
    live.waiting = Waiting(BOUND, VERBS.only_ends, ManualClock(100.0))
    return live


def _refused(said: list) -> list[str]:
    return [m["message"] for m in said if isinstance(m, dict) and m.get("type") == "refused"]


def test_a_mode_idle_makes_the_starts_before_it_moot_and_no_power_action_and_no_park_after(monkeypatch):
    """A hold makes the starts before it moot, and `park --after` is none: the wait it sets would be lost."""
    said: list = []
    ran: list[dict] = []
    live = _ending_live(monkeypatch, said, ran)
    park, after = {"type": "park"}, {"type": "park", "after": 3}
    enable, idle = {"type": "power", "action": "enable"}, {"type": "mode", "mode": "idle"}
    for m in ({"type": "move"}, park, enable, after, idle, {"type": "move", "n": 2}):
        assert live.command(m, 7) is True
    live.run_queued()
    assert ran == [enable, after, idle, {"type": "move", "n": 2}], (ran, said)
    assert _refused(said) == ["not run: superseded by mode idle"] * 2


@pytest.mark.parametrize(
    "ending, why",
    [({"type": "mode", "mode": "idle"}, "mode idle"), ({"type": "power", "action": "release"}, "release")],
)
def test_an_ending_command_cancels_the_certification_under_way_and_the_start_behind_it_is_refused(
    ending, why, monkeypatch
):
    """A move certifying (up to 120 s) when `mode idle` or a Release comes: its work is over in the command's words, the start's `ask` refuses with them,
    and the move queued behind is not run."""
    said: list = []
    ran: list[dict] = []
    live = _ending_live(monkeypatch, said, ran)
    with admitted(live, {"type": "move"}, 7):
        work = live.work
    assert live.command({"type": "move", "n": 2}, 7) is True
    assert live.command(dict(ending), 7) is True
    assert work.over == (f"superseded by {why}", None)
    live.run_queued()
    assert ran == [ending], (ran, said)
    then = {
        "mode idle": "not run: superseded by mode idle",
        "release": "dropped: a Release came after it",
    }  # (urgent: the inbox drops it)
    assert _refused(said) == [then[why]], said
    done = Call()
    done.set_result(1)
    walks = SimpleNamespace(call=lambda name, *a, progress=None: done, cancel=lambda f: None)
    with pytest.raises(ValueError, match=f"superseded by {why}"):
        realscripts.ask(walks, "plan_home", watch=certify.Watch(work, {"kind": "move"}))
