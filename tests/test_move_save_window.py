"""What comes while a Move's intent is being saved (up to INTENT_WAIT_S, between its certification and its install: host/served/realmove.py `start`):
each event runs inside the save, on the real install (RealLive.drive), and the test looks at what the host then drives and at what the journal says."""

from hwc.serve.control.work import Work
from host.session.holding import HOLDS as holding
from hwc.serve.control import lease as leases
from hwc.serve.control import bench as benchctl
from hwc.serve.control import admission
from host.session.holding import HOLDS
import threading
from types import SimpleNamespace

import numpy as np
import pytest
from hwc.serve.access import ALLOW

from host.base.refused import HOST_STALLED, PASSING, SETPOINT_MOVED, START_UNDER_WAY
from hwc.serve.refused import HOLD_ENDED, Reason, Refused
from host.cal import zerogate
from hwc.motor.conn import RtRpcRefused
from host.safety import certify
from hwc.ops import appendlog
from host.served import jobs, realhold, realpark, realwatch
from hwc.serve.machine import jobs as hwc_jobs
from host.served.realmove import Go

from hwc.serve.machine.modes import Hold
from host.session.scriptrun import ScriptRun
from tests.machinestub import Answer
from tests.test_move_jobs import flushed, mover, refused_move, status_of

RELEASE = {"type": "power", "action": "release"}
IDLE = {"type": "mode", "mode": "idle"}


def _hub(monkeypatch, tmp_path, during=lambda live: None):
    """(a hub at rest under a Hold, its page's messages): `during(live)` runs while a Move's intent is being written, its row not on disk yet."""
    live, told = mover(monkeypatch, tmp_path)
    live.session.host.mode = Hold(live.session.host.setpoint.copy(), "idle")
    real = appendlog.append_log

    def append(path, row):
        if row["event"] == "intent":
            during(live)
        real(path, row)

    monkeypatch.setattr(appendlog, "append_log", append)
    return live, told


def _sent(live) -> str | None:
    """A Move of page 1's, run as the command queue runs it: why it was refused, None when it went."""
    msg = {"type": "move", "target": [0, 0, 33.5, 0, 0, 0], "speed": 0.5}
    admission.stamp(live, msg, 1)
    return live.run_command(1, msg)


def _raises(why: str):
    def refuse(*a, **k):
        raise ValueError(why)

    return refuse


def _claimed_by_another(live) -> None:
    benchctl.admit_claim(live, {"type": "claim"}, 2)
    live.lease.hand(2)


def _claimed_and_back(live) -> None:
    _claimed_by_another(live)
    benchctl.admit_claim(live, {"type": "claim"}, 1)
    live.lease.hand(1)


def _nudged(live) -> None:
    live.session.host.setpoint = live.session.host.setpoint + np.r_[0.01, np.zeros(5)]


EVENTS = {
    "a Stop is admitted": (lambda live: setattr(live.stops, "epoch", 1), "a Stop came", None),
    "a Release is queued": (lambda live: admission.stamp(live, dict(RELEASE), 1), "superseded by release", None),
    "mode idle is queued": (lambda live: admission.stamp(live, dict(IDLE), 1), "superseded by mode idle", None),
    "another page claims": (_claimed_by_another, "another page took the lease", None),
    "another page claims and the first has it back": (_claimed_and_back, "another page took the lease", None),
    "its page leaves": (lambda live: live.lease.leave(1), "the lease moved on", None),
    "a fault": (
        lambda live: setattr(live.session, "require_on", _raises("the machine is faulted")),
        "the machine is faulted",
        None,
    ),
    "the setpoint moves": (_nudged, "the machine moved while it was certified", SETPOINT_MOVED),
}


@pytest.mark.parametrize("event", EVENTS)
def test_what_comes_while_the_intent_is_saved_refuses_the_move_and_the_journal_says_not_sent(
    monkeypatch, tmp_path, event
):
    act, why, code = EVENTS[event]
    live, told = _hub(monkeypatch, tmp_path, act)
    held = live.session.host.mode
    refused = refused_move(live, told)
    assert live.session.host.mode is held and live.planning is None, "nothing is installed"
    assert why in refused["message"] and refused.get("code") == code
    record = live.jobs.record(refused["job"])
    assert record["status"] == "not_sent" and why in record["reason"]
    flushed(live.jobs)
    assert status_of(jobs.Journal(live.jobs.path), refused["job"]) == "not_sent"  # (a restart reads it so too)


def _named(live, page: int, hold: str) -> None:
    """`page` is a job's connection: it names its bench hold (`?hold=<id>`)."""
    request = SimpleNamespace(query={"hold": hold}, app={ALLOW: SimpleNamespace(own=lambda r: False)})
    leases.on_page(live.lease)(page, request)


def _held(live, hold: str, expired: bool = False) -> None:
    now = holding.clock() - 100 if expired else None
    holding.take(holding.record_path(), hold, "a job", "a window", ttl_s=30 if expired else 1e9, idle_s=1e9, now=now)


def _ran_out(live) -> None:
    _held(live, "job-1", expired=True)


def _ran_out_and_taken_by_the_next(live) -> None:
    _ran_out(live)
    _held(live, "job-2")


def _let_go(live) -> None:
    holding.release(holding.record_path(), "job-1")


@pytest.mark.parametrize(
    "ends, pinned",
    [(_ran_out, True), (_ran_out_and_taken_by_the_next, False), (_let_go, False)],
    ids=["ran out", "ran out, the next job has it", "let go"],
)
def test_a_bench_hold_that_ends_while_the_intent_is_saved_refuses_the_move_sent_under_it(
    monkeypatch, tmp_path, ends, pinned
):
    """#1945: the watchdog stopped what ran and nothing ran yet, so the Move was installed under nobody's hold, or the next job's. The watchdog's
    next passes, which see the ended start still under way, keep the pin of a hold that ran out (#953), and there is none once the next holder has the
    machine (#1171)."""
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))

    def then(live):
        ends(live)
        for _ in range(3):
            benchctl.watch_hold(live)
            live.idle.watch()

    live, told = _hub(monkeypatch, tmp_path, then)
    _named(live, 1, "job-1")
    _held(live, "job-1")
    benchctl.watch_hold(live)
    refused = refused_move(live, told)
    assert isinstance(live.session.host.mode, Hold) and live.planning is None
    assert refused["code"] == HOLD_ENDED and "the hold on the bench" in refused["message"]
    assert status_of(live.jobs, refused["job"]) == "not_sent"
    assert live.idle.pinned == (HOLDS.words.ran_out if pinned else None)


@pytest.mark.parametrize("seen", ["as its intent is saved", "once it runs"])
def test_the_next_holders_own_start_is_not_ended_by_the_hold_before_it(monkeypatch, tmp_path, seen):
    """The watchdog looks 20 times a second: the next job may take the bench and send its Move before the pass that sees the last hold gone."""
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    live, _ = _hub(monkeypatch, tmp_path, *([] if seen == "once it runs" else [benchctl.watch_hold]))
    _named(live, 1, "job-2")
    _held(live, "job-1")
    benchctl.watch_hold(live)
    _let_go(live)
    _held(live, "job-2")
    assert _sent(live) is None
    benchctl.watch_hold(live)
    go = live.session.host.mode
    assert isinstance(go, Go) and go.cut is None and live.lease.seen.id == "job-2"


def test_an_idle_park_under_a_hold_that_came_and_was_let_go_is_tried_again_not_pinned(monkeypatch, tmp_path):
    """The let-go is the end of work: the park it catches in its certification is asked again after another wait."""
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))

    def came_and_went(live):
        _held(live, "job-1")
        benchctl.watch_hold(live)
        _let_go(live)
        benchctl.watch_hold(live)

    live, _ = _hub(monkeypatch, tmp_path, came_and_went)
    live.lease.leave(1)
    refused = _park_refused(live)
    assert isinstance(refused, Refused) and refused.code in PASSING and live.idle.pinned is None


def test_a_drive_gate_that_closes_while_the_intent_is_saved_refuses_the_move(monkeypatch, tmp_path):
    shut: list[str] = []
    live, told = _hub(monkeypatch, tmp_path, lambda live: shut.append("the zeros are doubted"))
    monkeypatch.setattr("host.served.realstart.zerogate.drive_gate", lambda *a, **k: shut[0] if shut else None)
    held = live.session.host.mode
    refused = refused_move(live, told)
    assert live.session.host.mode is held and "the zeros are doubted" in refused["message"]
    assert status_of(live.jobs, refused["job"]) == "not_sent"


def test_a_script_that_started_while_the_intent_is_saved_keeps_the_machine_though_its_setpoint_has_not_moved_yet(
    monkeypatch, tmp_path
):
    script = ScriptRun.__new__(ScriptRun)
    live, told = _hub(monkeypatch, tmp_path, lambda live: setattr(live.session.host, "mode", script))
    refused = refused_move(live, told)
    assert live.session.host.mode is script and refused["code"] == SETPOINT_MOVED
    assert status_of(live.jobs, refused["job"]) == "not_sent"


def test_the_watchdogs_passes_while_the_intent_is_saved_do_not_end_the_job(monkeypatch, tmp_path):
    """About 20 passes fit in the longest save; the job has no session yet, which is no session that was replaced."""
    live, _ = _hub(monkeypatch, tmp_path, realhold.ended_unjudged)
    assert _sent(live) is None
    go = live.session.host.mode
    assert isinstance(go, Go) and go.job is not None and status_of(live.jobs, go.job) == "running"


def test_a_stops_hold_never_waits_for_the_disk_a_move_is_saved_on(monkeypatch, tmp_path):
    """The save holds neither the runner's lock nor the session's: a Stop's hold is in while the disk still has the intent."""
    writing, disk = threading.Event(), threading.Event()
    live, told = _hub(monkeypatch, tmp_path, lambda live: (writing.set(), disk.wait(10.0)))
    monkeypatch.setattr(hwc_jobs, "INTENT_WAIT_S", 10.0)
    got: list[dict] = []
    move = threading.Thread(target=lambda: got.append(refused_move(live, told)), daemon=True)
    move.start()
    assert writing.wait(5.0)
    live.stops.epoch += 1
    stop = threading.Thread(target=lambda: live.hold(stopped=True), daemon=True)
    stop.start()
    stop.join(5.0)
    held_first = not stop.is_alive() and move.is_alive()
    disk.set()
    move.join(5.0)
    assert held_first, "the Stop's hold waited for the disk"
    assert isinstance(live.session.host.mode, Hold) and "a Stop came" in got[0]["message"]
    assert status_of(live.jobs, got[0]["job"]) == "not_sent"


def test_a_disk_that_refuses_the_intent_is_a_refusal_with_its_own_code_and_the_job(monkeypatch, tmp_path):
    def full(live):
        raise OSError(28, "No space left on device")

    live, told = _hub(monkeypatch, tmp_path, full)
    held = live.session.host.mode
    refused = refused_move(live, told)
    assert refused["code"] == "journal_unsaved" and "No space left" in refused["message"]
    assert status_of(live.jobs, refused["job"]) == "not_sent" and live.session.host.mode is held


def test_a_move_asked_while_one_runs_is_refused_with_no_job_and_the_first_ones_runs_on(monkeypatch, tmp_path):
    live, told = _hub(monkeypatch, tmp_path)
    assert _sent(live) is None
    first = live.session.host.mode
    refused = refused_move(live, told)
    assert "still moving" in refused["message"] and "job" not in refused
    assert live.session.host.mode is first and [r["job"] for r in live.jobs.recent(10)["jobs"]] == [first.job]
    assert status_of(live.jobs, first.job) == "running"


@pytest.mark.parametrize(
    ("refused_at", "status", "outcome"),
    [("load_trajectory", "not_sent", None), ("start_trajectory", "ended", "dropped")],
)
def test_a_move_the_daemon_refuses_is_told_to_its_page_with_its_job_and_no_job_is_left_running(
    monkeypatch, tmp_path, refused_at, status, outcome
):
    live, told = _hub(monkeypatch, tmp_path)
    live.session.runner.machine.client.answers[refused_at] = [Answer(RtRpcRefused("the pose is lost"))]
    refused = refused_move(live, told)
    assert "the pose is lost" in refused["message"] and isinstance(live.session.host.mode, Hold)
    record = live.jobs.record(refused["job"])
    assert (record["status"], record.get("outcome")) == (status, outcome)


def _park_refused(live) -> ValueError:
    """The refusal of the idle park's start (hwc/serve/machine/idlepark.py `_park`: no page, under the hub's own work)."""
    with pytest.raises(ValueError) as e, live.under(leases.begin(live, Work(live.stops))):
        realpark.start(live, None, {})
    return e.value


def _parks(live) -> str:
    return str(_park_refused(live))


@pytest.mark.parametrize("installing", [False, True], ids=["at admission", "at the install"])
def test_a_gate_that_closes_for_a_moment_refuses_the_idle_park_with_its_code(monkeypatch, tmp_path, installing):
    """#1941: without the code the idle park took a stale look or a recent stall for what a person must change, and pinned the hold for good."""
    live, _ = _hub(monkeypatch, tmp_path)
    live.lease.leave(1)
    why = Reason("the host stalled 300 ms", HOST_STALLED)
    monkeypatch.setattr(
        zerogate, "drive_gate", lambda *a, **k: why if k.get("installing", False) is installing else None
    )
    refused = _park_refused(live)
    assert isinstance(refused, Refused) and refused.code == HOST_STALLED and "the host stalled" in str(refused)


def test_the_idle_park_beside_another_start_is_refused_with_its_code_and_leaves_that_start_alone(monkeypatch, tmp_path):
    live, _ = _hub(monkeypatch, tmp_path)
    other = certify.Watch(Work(live.stops), {"kind": "script", "name": "a page's"})
    with certify.certifying(live, other):
        refused = _park_refused(live)
    assert isinstance(refused, Refused) and refused.code == START_UNDER_WAY and other.work.over is None


@pytest.mark.parametrize(
    "event, why",
    [
        ("a Stop is admitted", "a Stop came"),
        ("mode idle is queued", "superseded by mode idle"),
        ("another page claims", "has control"),
        ("a fault", "the machine is faulted"),
        ("the setpoint moves", "the machine moved"),
    ],
)
def test_what_comes_while_an_idle_parks_intent_is_saved_refuses_the_park(monkeypatch, tmp_path, event, why):
    def then(live):
        if event == "another page claims":  # (nobody led: the claim takes no lease from anyone, so it ends nothing)
            live.lease.take(2, {"type": "claim"})
        else:
            EVENTS[event][0](live)

    live, _ = _hub(monkeypatch, tmp_path, then)
    live.lease.leave(1)
    held = live.session.host.mode
    assert why in _parks(live) and live.session.host.mode is held
    (record,) = live.jobs.recent(10)["jobs"]
    assert (record["status"], record["by"]) == ("not_sent", {"page": None, "role": "host"}) and why in record["reason"]


def test_a_mode_idle_after_a_pages_start_took_the_idle_parks_place_still_ends_the_park(monkeypatch, tmp_path):
    """A page's start goes ahead of the idle park's (tests/test_real_stop_epoch.py). Once that start is over (here a dry one) and the page said `mode
    idle` and left, the park that was under way before all that does not move the machine."""

    def a_page_comes_and_goes(live):
        for msg in ({"type": "move", "target": [0, 0, 33.5, 0, 0, 0], "speed": 0.5, "dry": True}, dict(IDLE)):
            admission.stamp(live, msg, 1)
            assert live.run_command(1, msg) is None
        live.lease.leave(1)

    live, _ = _hub(monkeypatch, tmp_path, a_page_comes_and_goes)
    live.lease.leave(1)
    refused = _parks(live)
    assert isinstance(live.session.host.mode, Hold), "the park moved the machine after `mode idle`"
    (record,) = live.jobs.recent(10)["jobs"]
    assert record["status"] == "not_sent" and record["reason"] == refused == "not run: another start took its place"


def test_a_journal_pass_that_fails_is_logged_and_the_watchdog_neither_holds_nor_stops(monkeypatch, tmp_path):
    """The rows are evidence: the Go runs on, and the next pass that can read them ends the job."""
    live, told = _hub(monkeypatch, tmp_path)
    s = live.session
    assert _sent(live) is None
    go, rows, holds = s.host.mode, [], []
    s.log = SimpleNamespace(add=lambda what, **k: rows.append((what, k)))
    monkeypatch.setattr(live, "hold", lambda *a, **k: holds.append(a))
    broken = _raises("the journal's list is unreadable")
    with monkeypatch.context() as m:
        m.setattr(live.jobs, "placed_open", broken)
        realwatch.watch(live)
    assert [k["error"] for what, k in rows if what == "job_end_unrecorded"] == [
        'ValueError("the journal\'s list is unreadable")'
    ]
    assert not holds and s.host.mode is go and not [m for m in told if "watchdog" in str(m.get("message"))]
    assert status_of(live.jobs, go.job) == "running"
    s.host.mode = Hold(s.host.setpoint.copy(), "idle")
    realwatch.watch(live)
    assert status_of(live.jobs, go.job) == "ended"
