"""A Stop that lands while a start is being built voids that start (host/served/reallive.py `work`, `drive`, `check_install`).

The epoch is taken when the command is admitted (`command`), so a Stop admitted after it refuses the start whatever the start's own
snapshot timing is. Each start (script, Go, Balance, stream) is run through the real `command` -> `_commands` -> `realcmd.run` path with a
fake session; a Stop is admitted from inside the build step (its certification's place), on its own thread, as the hub does it.
"""

from __future__ import annotations

import contextlib
import threading
import time
from types import SimpleNamespace
from typing import Any, cast

import numpy as np
import pytest
from hwc.serve.access import ALLOW

from core.rig import rig_of
from host.base.refused import SETPOINT_MOVED, Refused
from host.contract import verbs
from host.rules import streambudget
from host.rules.excite import home as stream_home
from host.safety import certify
from host.served import reallive, realmodes, realmove, realpark, realscripts
from host.served.realmodes import Plan, Request
from host.session import holding, leasing, streamverb
from host.session.host import Hold
from host.session.modegate import Snapshot
from host.session.scriptrun import AtHome
from host.session.policy import CERTIFY_S  # noqa: F401 (the wording's bound)
from tests.helpers import routine_cmd
from tests.livestub import LeaseStub, admitted, double_live, live_stub, resting_machine, runner_stub, session_stub

STOP = {"type": "stopScript"}
GO = {"type": "move", "target": [0.0] * 6, "speed": 0.5}
HOME = np.asarray(stream_home(), float)


class _StillPlan(SimpleNamespace):
    """A plan that stands at home: its pose at any time is HOME (a plan is called for its pose at t: host/rules/planning.py Plan)."""

    def __call__(self, t: float) -> np.ndarray:
        return HOME.copy()


def _plan_stub():
    """A move's plan as the start and the install read it: its span, the crank rate it asks (none: the stub moves nothing), and its pose at
    each time, which the start prices through the platform's IK (zerogate.planned_rate_deg_s, #1442, #1549)."""
    return _StillPlan(T=1.0, Tmin=1.0, binding="x", rate=lambda t: 0.0, start=HOME.copy(), end=HOME.copy())


def _session():
    host = SimpleNamespace(
        ticks=(),
        mode=None,
        setpoint=HOME.copy(),
        t=0.0,
        trim=None,
        lost=None,
        legs_geom=None,
        measured=lambda: HOME.copy(),
        enc=None,  # (no leg read yet)
        trim_frozen=False,
        tick=lambda t, status: None,
        frame=lambda f: None,
    )  # (a Host's; tick and frame: what a recording's tap wraps)
    runner = runner_stub(rate=100.0)
    # the platform's rig, as a hub's plant carries it: a move's start prices its plan through the platform's IK
    # (host/served/realmove.py zerogate.planned_rate_deg_s, #1442), before the Stop epoch these tests are about (#1549)
    plant = SimpleNamespace(home=HOME, signature="sig", rig=rig_of(), ball=None)
    log = SimpleNamespace(add=lambda *a, **k: None)
    return session_stub(
        host=host,
        runner=runner,
        mode="idle",
        log=log,
        machine=resting_machine(
            msg=None
        ),  # (a recording reads the firmware's id from it, and the link: none while no device is there)
        require_on=lambda *a, **k: None,
        ready=lambda: [plant],
        way_home=lambda plan=None: SimpleNamespace(T=1.0, t=0.0),
        plan_start=lambda: HOME.copy(),
        set_mode=lambda m: None,
    )


def make_live(monkeypatch, build_hook):
    """A RealLive with the queues, admission and the real command path; `build_hook(live)` runs inside the start's certification step."""
    said: list = []
    live: Any = double_live(said.append, body={"_guarded": lambda self, fn, name: fn})
    live.policy = verbs.policy_for("real")
    live.inbox = reallive.Inbox(live.policy)
    live.session, live.lease = _session(), LeaseStub(holder=1, clock=lambda: 0.0, last=0.0)
    live.crank, live.planning, live.rig_kind = None, None, "platform"
    live.started_by, live.recs.recording, live.wall = (
        None,
        None,
        SimpleNamespace(mode=None, anchor=lambda *a: None, feed=lambda *a: None, stream=lambda t: None),
    )
    live.trials.trial, live.trials.meter, live.trials.mark, live.trials.sig = None, None, None, "none"
    monkeypatch.setattr(reallive.realcmd, "admit", lambda live_, msg, page: True)
    monkeypatch.setattr(reallive.realcmd, "refused", lambda msg, why, page, code=None: {"to": page, "why": why})
    monkeypatch.setattr(realscripts.zerogate, "gate", lambda live_, *args, **kwargs: None)
    monkeypatch.setattr(
        realscripts,
        "ScriptRun",
        type(
            "FakeRun",
            (),
            {"label": "script", "__init__": lambda self, *a, **k: None, "at": classmethod(lambda cls, *a, **k: cls())},
        ),
    )
    monkeypatch.setattr(realscripts.certify, "planner", lambda sig: SimpleNamespace(cancel=lambda f: None))
    # (a Run's own checks, all before its install: the hook stands where a start is built)
    monkeypatch.setattr(realscripts, "way_home", lambda s, p, since, watch: AtHome(since))
    monkeypatch.setattr(realscripts, "judged", lambda s, p, loaded, watch: loaded)
    monkeypatch.setattr(realscripts.routinerun, "refuse", lambda loaded: build_hook(live))
    monkeypatch.setattr(realmove, "ask", lambda walks, name, *a, watch=None: _plan_stub())
    monkeypatch.setattr(realmove.certify, "planner", lambda sig: SimpleNamespace(cancel=lambda f: None))
    return live, said


def admit_and_serve(live, msg, page):
    """The command as the hub sends it (`command`), then the command thread takes it (`_commands`) until it has answered."""
    t = threading.Thread(target=live.commands_body, daemon=True)
    t.start()
    assert live.command(msg, page) is True
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and not live.inbox.empty():
        time.sleep(0.01)
    time.sleep(0.2)
    live.stop_loops()
    t.join(2)


def _stop_from_build(live):
    """A Stop admitted from inside the build step: its own thread, as the hub's (a Stop runs on the stop thread, and the start waits for it)."""
    th = threading.Thread(target=live.command, args=(STOP, 2))
    th.start()
    th.join(5)


@pytest.mark.parametrize("which", ["script", "move", "stream", "balance"])
def test_a_stop_admitted_in_the_window_before_a_start_takes_its_snapshot_refuses_it(monkeypatch, which):
    """The window the bug lived in: admitted, then a Stop, then the start's own snapshot (the epoch it is checked against). Each start's
    window is placed where its code reads the epoch: script's build, Go's gate, the stream's and the Balance's require_on."""
    live, said = make_live(monkeypatch, _stop_from_build if which == "script" else (lambda live_: None))
    if which == "script":
        msg = routine_cmd()
    elif which == "move":
        live.planning = None
        monkeypatch.setattr(realscripts.zerogate, "gate", lambda live_, *args, **kwargs: _stop_from_build(live_))
        msg = GO
    elif which == "stream":
        live.session.require_on = lambda *a, **k: _stop_from_build(live)
        monkeypatch.setattr(
            streambudget,
            "stream_filter",
            lambda rig, rate, since: SimpleNamespace(budget=SimpleNamespace(at=lambda s: 0.0)),
        )
        monkeypatch.setattr(streamverb, "Stream", type("FakeStream", (), {"__init__": lambda self, *a: None}))
        msg = {"type": "stream", "target": [0.0] * 6}
    else:
        live.session.require_on = lambda *a, **k: _stop_from_build(live)
        balance_fakes(monkeypatch, live)
        msg = {"type": "mode", "mode": "balance", "secs": 1.0}
    admit_and_serve(live, msg, 1)
    refusals = [m for m in said if m.get("to") == 1]
    assert refusals and "a Stop came" in refusals[0]["why"], refusals
    assert live.session.host.mode is None, "a start a Stop voided installs nothing"


def balance_fakes(monkeypatch, live):
    live.session.runner.machine = resting_machine(
        tape_dropped=0
    )  # (the runner's mark reads the machine's tape count: RtMachine.tape_dropped)
    p = Plan(Request("balance", 1.0, 0.25, None, "home"), "s", 0.25)
    monkeypatch.setattr(realmodes.modegate, "snapshot", lambda live_: Snapshot(kind="emu", sig="sig"))
    monkeypatch.setattr(realmodes, "plan", lambda snap, msg: p)
    monkeypatch.setattr(realmodes, "TRIAL_MODES", ("balance",))
    monkeypatch.setattr(certify, "planner", lambda sig: SimpleNamespace(cancel=lambda f: None))
    monkeypatch.setattr(realscripts, "ask", lambda walks, name, *a, watch=None: lambda s, t, r: None)
    monkeypatch.setattr(live.session, "way_home", lambda f: SimpleNamespace(T=1.0, t=0.0), raising=False)
    import host.session.automodes as automodes
    import host.session.modectx as modectx

    monkeypatch.setattr(modectx, "from_real", lambda live_, scale, ctl=None: SimpleNamespace(level=np.zeros(6)))
    monkeypatch.setattr(automodes, "build", lambda ctx, mode, way: SimpleNamespace(label="balance"))
    monkeypatch.setattr(automodes, "rebase", lambda mode, t: None)


def test_a_command_admitted_before_a_stop_is_voided_and_one_after_it_is_not(monkeypatch):
    live, _ = make_live(monkeypatch, lambda live_: None)
    with admitted(live, routine_cmd()):
        live.stops.epoch = 1  # a Stop admitted after the start
        assert live.admitted_epoch() == 0
        with pytest.raises(ValueError, match="a Stop came"):
            live.work.check()
    assert live.admitted_epoch() == 1, "on no command's thread: the current count (a direct call)"


def test_a_direct_drive_after_a_stop_is_refused_even_after_an_enable(monkeypatch):
    """The guard itself, with no start in front of it: work admitted before a Stop does not pass (check_install)."""
    live, _ = make_live(monkeypatch, lambda live_: None)
    work = certify.Work(live.stops)
    live.stops.epoch += 1  # a Stop
    with pytest.raises(ValueError, match="a Stop came"):
        live.drive(1, object(), None, None, work)
    assert live.session.host.mode is None


def test_a_stop_that_comes_during_the_install_is_admitted_at_once_and_holds_the_balance(monkeypatch):
    """Round 9 (nit 5), rewritten for round 10: a Stop's admission takes the admission lock alone, so a Stop that comes while the Balance's
    install holds the runner's lock is admitted at once (its epoch written then), without waiting for the install. The Stop's run then holds
    the Balance it found installed and sends the daemon its FreezeTrim: the freeze is the daemon's (#1678), acknowledged by that send and
    mirrored into the host's freeze cell, and the Balance left held forwards no pose target to thaw it."""
    from host.session.host import FreezeCell, Hold

    live, _ = make_live(monkeypatch, lambda live_: None)
    balance_fakes(monkeypatch, live)
    sent: list[str] = []
    live.session.host.freeze = FreezeCell()  # the mirror the runner writes the daemon's bit into (freeze_trim's ack)
    live.session.runner.host = live.session.host
    live.session.runner.machine.client = SimpleNamespace(
        connected=True, rpc=lambda cmd, timeout_s=None: sent.append(cmd) or "trim frozen"
    )
    stops: list[threading.Thread] = []

    def trial_while_a_stop_comes(page, p, rec, sig, work=None):
        th = threading.Thread(target=live.command, args=(STOP, 2), daemon=True)  # the Stop: admitted on its own thread
        stops.append(th)
        th.start()
        th.join(0.5)
        assert not th.is_alive(), "a Stop's admission waited for the install's runner lock"
        assert live.stops.epoch == 1, "the Stop was not admitted during the install"

    monkeypatch.setattr(live, "start_trial", trial_while_a_stop_comes)
    realmodes.start(live, 1, {"type": "mode", "mode": "balance", "secs": 1.0})
    stops[0].join(5)
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and live.stops.queue.busy:
        time.sleep(0.005)
    assert isinstance(live.session.host.mode, Hold), "the Balance is left installed after the Stop"
    assert sent == ["freeze_trim"], "the Stop's FreezeTrim never reached the daemon"
    assert live.session.host.freeze.value is True, "the daemon-acknowledged freeze was not mirrored into the host"


def test_a_way_home_the_worker_never_answers_is_refused_with_its_wording(monkeypatch):
    """`_ask` past its bound: a refusal that names the wait (its text is not empty), a CertifyTimeout (a ValueError)."""
    from host.base.worker import CallFuture

    class Silent:
        running = None

        def call(self, name, *args, progress=None):
            f = CallFuture()
            f.set_exception(TimeoutError())
            return f

        def cancel(self, f):
            pass

        def restart(self):
            pass

    with pytest.raises(realscripts.CertifyTimeout, match="not certified: ") as e:
        realscripts.ask(Silent(), "plan_home")
    assert isinstance(e.value, ValueError) and str(e.value)


def stop_and_wait(live):
    """A stopScript admitted by the hub (`command`) and run to its end on the stop thread, as the hub does it."""
    live.command(STOP, 2)
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and live.stops.queue.busy:
        time.sleep(0.005)


def test_a_stop_just_after_a_script_is_installed_holds_it(monkeypatch):
    """A Stop that lands right after the drive installed the script holds the script (the install and the Stop's hold meet under the runner's lock):
    a Stop is never answered by a run left going."""
    live, said = make_live(monkeypatch, lambda live_: None)
    monkeypatch.setattr(
        realscripts,
        "ScriptRun",
        type(
            "FakeRun",
            (),
            {
                "label": "script",
                "__init__": lambda self, *a, **k: None,
                "at": classmethod(lambda cls, *a, **k: cls()),
                "over": lambda self, t: False,
            },
        ),
    )
    real_drive = live.drive

    def drive_then_stop(page, mode, recording=None, since=None, work=None):
        real_drive(page, mode, recording, since, work)
        stop_and_wait(live)

    monkeypatch.setattr(live, "drive", drive_then_stop)
    from host.session.host import Hold

    admit_and_serve(live, routine_cmd(), 1)
    assert isinstance(live.session.host.mode, Hold), f"the script that was installed is held, not left running: {said}"


def test_a_stop_between_the_two_checks_refuses_start_trial_and_installs_no_trial():
    """Realmodes checks under the runner lock, then installs the mode, then start_trial checks again under the same lock. The Stop
    count is bumped outside that lock, so a Stop can land between the two: start_trial must refuse (ValueError) and install no trial,
    and realmodes' except holds the installed Balance. Pinned here, deterministic: the second check sees the Stop."""
    from typing import Any, cast

    from host.served import reallive

    stub = live_stub(
        session=session_stub(ready=lambda: (_ for _ in ()).throw(AssertionError("reached"))),
    )
    from tests.livestub import stops_for  # lazy: the Stop admission of the stub (RealLive.stops)

    stub.stops = stops_for(stub)
    work = certify.Work(stub.stops)
    stub.stops.epoch = 1  # a Stop lands between the caller's check and start_trial's
    import pytest as _pt

    with _pt.raises(ValueError, match="Stop came"):
        reallive.RealLive.start_trial(
            cast(Any, stub),
            "page",
            Plan(Request("balance", 1.0, 1.0, None, "home"), "s", 1.0),
            None,
            "sig",
            work,
        )
    assert stub.trials.trial is None and stub.trials.meter is None, "a refused trial installed bookkeeping"


STARTS = ["script", "move", "stream", "balance"]


def start_with(monkeypatch, which, certified, hold=None):
    """(the hub, `which` start on it, what it installed as a trial): the start is page 1's, sent already (under the bench hold `hold`); `certified(live)`
    runs at its last step before its install."""
    import host.session.automodes as automodes

    live, _ = make_live(monkeypatch, certified)
    installed: list = []
    if hold is not None:
        holding.take(holding.record_path(), hold, "a job", "a window")
        request = SimpleNamespace(query={"hold": hold}, app={ALLOW: SimpleNamespace(own=lambda r: False)})
        leasing.on_page(live.lease)(1, request)
        leasing.watch_hold(live)
    sent = admitted(live, {"type": {"balance": "mode"}.get(which, which)})
    if which == "script":
        monkeypatch.setattr(realscripts.zerogate, "drive_gate", lambda *a, **k: None)
        loaded = SimpleNamespace(
            script=lambda: SimpleNamespace(label="Routine x"),
            params={},
            stamp={"check": {"peak": 0.0, "cap": 0.0, "accel": 0.0}},
        )
        start = lambda: realscripts.start(live, 1, cast(Any, loaded), None)
    elif which == "move":
        monkeypatch.setattr(realmove, "ask", lambda walks, name, *a, watch=None: certified(live) or _plan_stub())
        start = lambda: realmove.start(live, 1, GO)
    elif which == "stream":
        budget = SimpleNamespace(at=lambda s: 0.0)
        monkeypatch.setattr(streambudget, "stream_filter", lambda *a: certified(live) or SimpleNamespace(budget=budget))
        monkeypatch.setattr(
            streamverb, "Stream", type("FakeStream", (), {"label": "stream", "__init__": lambda self, *a: None})
        )
        start = lambda: streamverb.stream(live, 1, {"type": "stream", "target": [0.0] * 6})
    else:
        balance_fakes(monkeypatch, live)
        monkeypatch.setattr(
            automodes, "build", lambda ctx, mode, way: certified(live) or SimpleNamespace(label="balance")
        )
        monkeypatch.setattr(live, "start_trial", lambda *a, **k: installed.append(a))
        start = lambda: realmodes.start(live, 1, {"type": "mode", "mode": "balance", "secs": 1.0})

    def run():
        with sent:
            start()

    return live, run, installed


def _idles(live) -> None:
    leasing.stamp(live, {"type": "mode", "mode": "idle"}, 1)


def _hold_ran_out(live) -> None:
    holding.take(holding.record_path(), "job-1", "a job", "a window", now=holding.clock() - 100)
    leasing.watch_hold(live)


@pytest.mark.parametrize(
    "ends, why", [(_idles, "superseded by mode idle"), (_hold_ran_out, "the hold on the bench ran out")]
)
@pytest.mark.parametrize("announced", [True, False], ids=["certified", "not begun"])
@pytest.mark.parametrize("which", STARTS)
def test_what_ends_a_start_before_its_install_installs_nothing(monkeypatch, tmp_path, which, announced, ends, why):
    """A `mode idle` waits its turn behind the start, and the watchdog looks at the hold 20 times a second: either may come between the start's leaving
    the queue and its place in `planning` (#1965), or after its last certification. Its Work, which the install asks, is there from its admission."""
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    live, start, installed = start_with(monkeypatch, which, ends if announced else lambda live_: None, hold="job-1")
    if not announced:
        ends(live)
    with pytest.raises(ValueError, match=f"not run: {why}"):
        start()
    assert live.planning is None and not installed, "a trial is installed"
    assert live.session.host.mode is None or isinstance(live.session.host.mode, Hold), "a mode is installed"


@pytest.mark.parametrize("which", STARTS)
def test_a_stop_admitted_after_a_starts_last_certification_refuses_its_install(monkeypatch, which):
    """The Stop is counted as it is admitted and frees the command thread when it runs: the install may come in between."""

    def counted(live_):
        live_.stops.epoch += 1

    live, start, installed = start_with(monkeypatch, which, counted)
    with pytest.raises(ValueError, match="a Stop came"):
        start()
    assert live.session.host.mode is None and not installed, "nothing is installed"


@pytest.mark.parametrize("which", STARTS)
def test_the_idle_parks_start_does_not_take_the_cancel_meant_for_a_pages(monkeypatch, which):
    """The park looks whether a start is under way and then starts on a thread of its own: a page's start can begin in between."""
    parks: list[str] = []

    def park_then_idle(live_):
        if parks:
            return  # (the park's own certification, if it gets that far)
        parks.append("begun")
        with contextlib.suppress(ValueError), live_.under(certify.Work(live_.stops)):
            realmove.start(live_, None, GO, park=True)
        _idles(live_)

    live, start, installed = start_with(monkeypatch, which, park_then_idle)
    with pytest.raises(ValueError, match="not run: superseded by"):
        start()
    assert parks and live.session.host.mode is None and not installed, "nothing is installed"


@pytest.mark.parametrize("which", STARTS)
def test_a_setpoint_that_moved_since_the_start_was_certified_refuses_its_install(monkeypatch, which):
    """0.01 mm is a move, and the refusal carries the code a recorder asks again on (host/analysis/recdrive.py)."""

    def moved(live_):
        live_.session.host.setpoint = HOME + np.r_[0.01, np.zeros(5)]

    live, start, installed = start_with(monkeypatch, which, moved)
    with pytest.raises(Refused, match="not run: the machine moved while it was certified") as e:
        start()
    assert e.value.code == SETPOINT_MOVED
    assert live.session.host.mode is None and not installed, "nothing is installed"


@pytest.mark.parametrize("lost", ["taken over", "left"])
@pytest.mark.parametrize("which", STARTS)
def test_a_start_whose_page_lost_the_machine_while_it_was_certified_installs_nothing(monkeypatch, which, lost):
    """A person's `claim.take` (Lease.hand) tells the job that it drives nothing any more: a start of the job's that was let through before is no exception."""
    live, start, installed = start_with(
        monkeypatch, which, lambda live_: live_.lease.hand(2) if lost == "taken over" else live_.lease.leave(1)
    )
    with pytest.raises(ValueError, match="not run: the lease moved on while it was certified"):
        start()
    assert live.session.host.mode is None and not installed, "nothing is installed"


@pytest.mark.parametrize("which", STARTS)
def test_a_start_is_not_run_once_another_page_took_the_lease_even_if_its_page_has_it_back(monkeypatch, which):
    """As a command that waited in the queue is not (tests/test_queued_lease.py): the page was told meanwhile that another leads."""

    def lost_and_back(live_):
        for page in (2, 1):
            assert leasing.admit_claim(live_, {"type": "claim"}, page) == "claimed"
            live_.lease.hand(page)

    live, start, installed = start_with(monkeypatch, which, lost_and_back)
    with pytest.raises(ValueError, match="not run: another page took the lease"):
        start()
    assert live.session.host.mode is None and not installed, "nothing is installed"


@pytest.mark.parametrize("which", STARTS)
def test_a_pages_start_goes_ahead_while_the_idle_parks_is_certified(monkeypatch, which):
    """Only the idle park gives way: a person's command never waits for it."""
    live, start, installed = start_with(monkeypatch, which, lambda live_: None)
    parks = certify.Work(live.stops)
    live.planning = certify.Watch(parks, {"kind": "move"})
    start()
    assert parks.over == ("another start took its place", None), "the park would be installed over the page's"
    assert live.session.host.mode is not None and (which != "balance" or len(installed) == 1), "the start is installed"


@pytest.mark.parametrize("meanwhile", ["started", "taken"])
def test_an_idle_park_certified_while_somebody_came_back_to_the_machine_installs_nothing(monkeypatch, meanwhile):
    live, _ = make_live(monkeypatch, lambda live_: None)
    live.lease.leave(1)
    live.session.host.mode = Hold(HOME.copy())
    theirs = SimpleNamespace(label="move")

    def come_back(walks, name, *a, watch=None):
        if meanwhile == "started":
            live.session.host.mode = theirs
        else:
            live.lease.hand(2)
        return _plan_stub()

    monkeypatch.setattr(realmove, "ask", come_back)
    with pytest.raises(ValueError, match="something else was started" if meanwhile == "started" else "has control"):
        realpark.start(live, None, {})
    assert not isinstance(live.session.host.mode, realmove.Go), "the park is not installed"


def _held_by_a_thread(lock) -> bool:
    """Whether `lock` is held (asked from a thread of its own: an RLock lets its holder in again)."""
    got: list[bool] = []

    def ask() -> None:
        got.append(lock.acquire(blocking=False))
        if got[0]:
            lock.release()

    t = threading.Thread(target=ask)
    t.start()
    t.join()
    return not got[0]


@pytest.mark.parametrize("which", STARTS)
def test_a_start_waits_once_outside_the_runners_lock_and_is_certified_from_where_that_wait_left_the_setpoint(
    monkeypatch, which
):
    """The setpoint comes to rest within the wait: a start that read it before was refused by its own install. The look again under the lock, where the
    tick that mirrors the setpoint cannot run, waits for nothing."""
    live, start, installed = start_with(monkeypatch, which, lambda live_: None)
    session, asked = live.session, []

    def require_on(planning=False, settle=False, still=None):
        locked = _held_by_a_thread(session.runner.lock)
        asked.append((locked, settle, still is not None))
        if still is not None:
            session.host.setpoint = HOME + np.r_[0.0, 0.0, 1.0, 0.0, 0.0, 0.0]

    session.require_on = require_on
    session.plan_start = lambda: session.host.setpoint.copy()
    start()
    assert session.host.mode is not None and (which != "balance" or len(installed) == 1), "the start is installed"
    assert asked == [(False, True, True), (True, False, False)]


def test_a_park_decided_before_a_stop_never_starts(monkeypatch):
    """The idle park's Work is admitted at the Stop count it was decided at (host/served/idlepark.py), and a Stop since voids it."""
    live, _ = make_live(monkeypatch, lambda live_: None)
    live.session.host.mode = hold = Hold(HOME.copy())
    live.stops.epoch = 1  # a Stop, since the park was decided at count 0
    with pytest.raises(ValueError, match="not run: a Stop came"), live.under(certify.Work(live.stops, 0)):
        realpark.start(live, None, {})
    assert live.session.host.mode is hold


@pytest.mark.parametrize("which", ["move", "balance"])
def test_a_hold_that_arose_while_the_start_was_certified_or_built_refuses_the_install(monkeypatch, which):
    """#1163: the gate at admission says nothing of what arose while the way was certified or the mode built (seconds): both install points ask again."""
    import host.session.automodes as automodes

    live, _ = make_live(monkeypatch, lambda live_: None)
    installed: list = []

    def arise():
        live.session.machine.hold_enable = "cal_pending: test hold"

    if which == "move":
        live.planning = None
        monkeypatch.setattr(
            realmove,
            "ask",
            lambda walks, name, *a, watch=None: arise() or _plan_stub(),
        )
        cmd, start = GO, realmove.start
    else:
        balance_fakes(monkeypatch, live)
        monkeypatch.setattr(automodes, "build", lambda ctx, mode, way: arise() or SimpleNamespace(label="balance"))
        monkeypatch.setattr(live, "start_trial", lambda *a, **k: installed.append(a))
        cmd, start = {"type": "mode", "mode": "balance", "secs": 1.0}, realmodes.start
    with pytest.raises(ValueError, match="not run: cal_pending: test hold"):
        start(live, 1, cmd)
    assert live.session.host.mode is None and not installed, "nothing is installed"
