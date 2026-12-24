"""A Stop that lands while a start is being built voids that start (host/served/reallive.py `admitted_epoch`, `drive`, `check_stop`).

The epoch is taken when the command is admitted (`command`), so a Stop admitted after it refuses the start whatever the start's own
snapshot timing is. Each start (script, Go, Balance, stream) is run through the real `command` -> `_commands` -> `realcmd.run` path with a
fake session; a Stop is admitted from inside the build step (its certification's place), on its own thread, as the hub does it.
"""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from core.rig import rig_of
from host.contract import verbs
from host.rules import streambudget
from host.rules.excite import home as stream_home
from host.served import reallive, realmodes, realmove, realpark, realscripts
from host.served.realmodes import Plan, Request
from host.session import streamverb
from host.session.basicmodes import Hold
from host.session.modegate import Snapshot
from host.session.scriptrun import AtHome
from host.session.policy import CERTIFY_S  # noqa: F401 (the wording's bound)
from tests.helpers import routine_cmd
from tests.livestub import CommandEpoch, LeaseStub, double_live, live_stub, resting_machine, runner_stub, session_stub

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


def make_live(monkeypatch, build_hook, cmd=None):
    """A RealLive with the queues, admission and the real command path; `build_hook(live)` runs inside the start's certification step. `cmd`: the
    command thread-local a test drives (its `epoch`), default a fresh one."""
    said: list = []
    live: Any = double_live(
        said.append, body={"_guarded": lambda self, fn, name: fn}, cmd=cmd or CommandEpoch()
    )  # (the constructor's own queues,
    # Stop counts and events: none can lag the class)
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
    monkeypatch.setattr(reallive.realcmd, "refused", lambda msg, why, page: {"to": page, "why": why})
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


def wait_for(done, bound: float = 10.0) -> None:
    deadline = time.monotonic() + bound
    while not done():
        assert time.monotonic() < deadline, "it did not come"
        time.sleep(0.005)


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


START = {
    "script": lambda: routine_cmd(),
    "move": lambda: GO,
    "stream": lambda: {"type": "stream", "target": [0.0] * 6},
    "balance": lambda: {"type": "mode", "mode": "balance", "secs": 1.0},
}


def start_fakes(monkeypatch, live, which):
    if which == "balance":
        balance_fakes(monkeypatch, live)
    elif which == "stream":
        monkeypatch.setattr(
            streambudget,
            "stream_filter",
            lambda rig, rate, since: SimpleNamespace(budget=SimpleNamespace(at=lambda s: 0.0)),
        )


@pytest.mark.parametrize("which", START)
def test_a_start_waits_for_the_setpoint_to_stand_under_the_watch_that_a_stop_cancels(monkeypatch, which):
    """#1833: each start asks require_on for the wait (`still`), with the Watch it has already published as the session's planning, and a
    refusal there leaves no Watch behind (a Stop would take it for a start under way, and the idle park for work)."""
    live, said = make_live(monkeypatch, lambda live_: None)
    start_fakes(monkeypatch, live, which)
    asked = []

    def require_on(planning=False, settle=False, still=None):
        asked.append((planning, settle, still is not None and still is live.planning))
        raise ValueError("the end of this test")

    live.session.require_on = require_on
    admit_and_serve(live, START[which](), 1)
    assert asked == [(False, True, True)]
    assert [m["why"] for m in said if m.get("to") == 1] == ["the end of this test"]
    assert live.planning is None


def test_a_dry_move_does_not_wait(monkeypatch):
    """It drives nothing, and it may be asked for while the setpoint moves (how long would it take)."""
    live, _ = make_live(monkeypatch, lambda live_: None)
    asked = []
    live.session.require_on = lambda planning=False, settle=False, still=None: asked.append((planning, still))
    admit_and_serve(live, {**GO, "dry": True}, 1)
    assert asked == [(True, None)]


@pytest.mark.parametrize("end", ["stopScript", "mode idle", "release"])
@pytest.mark.parametrize("which", START)
def test_what_ends_a_start_ends_it_during_its_wait(monkeypatch, which, end):
    """The start waits on the command thread, where a Release and `mode idle` queue behind it: each ends the wait at once, the start installs
    nothing, and a stopScript then is a Stop that stopped something, not `no script is running`."""
    live, said = make_live(monkeypatch, lambda live_: None)
    start_fakes(monkeypatch, live, which)
    s = live.session
    s.host.mode = Hold(HOME)
    s.runner.stands = lambda: False
    s.require_on = lambda planning=False, settle=False, still=None: still is None or s.wait_still(still, 30.0)
    monkeypatch.setattr(reallive.realcmd.powerverb, "power", lambda live_, msg: None)
    msg, why = {
        "stopScript": (STOP, "a Stop came"),
        "mode idle": ({"type": "mode", "mode": "idle"}, "superseded by mode idle"),
        "release": ({"type": "power", "action": "release"}, "superseded by release"),
    }[end]
    t = threading.Thread(target=live.commands_body, daemon=True)
    t.start()
    try:
        assert live.command(START[which](), 1) is True
        wait_for(lambda: live.planning is not None)
        at = time.monotonic()
        assert live.command(msg, 2) is True
        wait_for(lambda: any(m.get("to") == 1 for m in said))
        assert time.monotonic() - at < 2.0
        wait_for(lambda: not live.stops.pending() and live.inbox.empty())
    finally:
        live.stop_loops()
        t.join(5)
    assert [m["why"] for m in said if m.get("to") == 1] == [
        f"not run: {why}" + " while it was certified" * (end == "stopScript")
    ]
    assert not any("no script is running" in str(m) for m in said)
    assert isinstance(s.host.mode, Hold), "the start installed nothing"
    assert live.planning is None


def test_a_release_while_a_streams_filter_is_built_voids_the_stream(monkeypatch):
    """No worker call would notice it, as a certification's does: the first filter loads the dynamics model, seconds with a Release queued behind."""
    live, said = make_live(monkeypatch, lambda live_: None)
    monkeypatch.setattr(reallive.realcmd.powerverb, "power", lambda live_, msg: None)

    def built(rig, rate, since):
        assert live.command({"type": "power", "action": "release"}, 2) is True
        return SimpleNamespace(budget=SimpleNamespace(at=lambda s: 0.0))

    monkeypatch.setattr(streambudget, "stream_filter", built)
    admit_and_serve(live, START["stream"](), 1)
    assert [m["why"] for m in said if m.get("to") == 1] == ["stream: not run: superseded by release"]
    assert live.session.host.mode is None and live.planning is None


def test_a_start_on_no_commands_thread_is_voided_by_a_stop_during_its_wait(monkeypatch):
    """The idle park's Go: on its thread the Stop count is the current one whenever it is read, so it is read before the wait."""
    live, _ = make_live(monkeypatch, lambda live_: None)
    live.session.require_on = lambda *a, **k: _stop_from_build(live)
    with pytest.raises(ValueError, match="a Stop came"):
        realmove.start(live, None, GO)
    assert live.session.host.mode is None


def test_a_park_is_voided_by_a_stop_since_the_count_it_was_decided_under(monkeypatch):
    live, _ = make_live(monkeypatch, lambda live_: None)
    epoch = live.stops.epoch
    _stop_from_build(live)
    with pytest.raises(ValueError, match="a Stop came"):
        realpark.start(live, None, {}, epoch=epoch)
    assert live.session.host.mode is None


def balance_fakes(monkeypatch, live):
    live.session.runner.machine = resting_machine(
        tape_dropped=0
    )  # (the runner's mark reads the machine's tape count: RtMachine.tape_dropped)
    p = Plan(Request("balance", 1.0, 0.25, None, "home"), "s", 0.25)
    monkeypatch.setattr(realmodes.modegate, "snapshot", lambda live_: Snapshot(kind="emu", sig="sig"))
    monkeypatch.setattr(realmodes, "plan", lambda snap, msg: p)
    monkeypatch.setattr(realmodes, "TRIAL_MODES", ("balance",))
    from host.safety import certify

    monkeypatch.setattr(certify, "planner", lambda sig: SimpleNamespace(cancel=lambda f: None))
    monkeypatch.setattr(realscripts, "ask", lambda walks, name, *a, watch=None: lambda s, t, r: None)
    monkeypatch.setattr(live.session, "way_home", lambda f: SimpleNamespace(T=1.0, t=0.0), raising=False)
    import host.session.automodes as automodes
    import host.session.modectx as modectx

    monkeypatch.setattr(modectx, "from_real", lambda live_, scale, ctl=None: SimpleNamespace(level=np.zeros(6)))
    monkeypatch.setattr(automodes, "build", lambda ctx, mode, way: SimpleNamespace(label="balance"))
    monkeypatch.setattr(automodes, "rebase", lambda mode, t: None)


def test_a_command_admitted_before_a_stop_is_voided_and_one_after_it_is_not(monkeypatch):
    cmd = CommandEpoch()
    live, _ = make_live(monkeypatch, lambda live_: None, cmd=cmd)
    live.stops.epoch = 0
    start = routine_cmd()
    live.stops.admitted[id(start)] = 0
    live.stops.epoch = 1  # a Stop admitted after the start
    cmd.epoch = live.stops.admitted[id(start)]
    assert live.admitted_epoch() == 0
    cmd.epoch = None
    assert live.admitted_epoch() == 1, "on no command's thread: the current count (a direct call)"


def test_a_direct_drive_after_a_stop_is_refused_even_after_an_enable(monkeypatch):
    """The guard itself, with no start in front of it: an epoch taken before a Stop does not pass (check_stop)."""
    live, _ = make_live(monkeypatch, lambda live_: None)
    epoch = live.stops.epoch
    live.stops.epoch += 1  # a Stop
    with pytest.raises(ValueError, match="a Stop came while it was certified"):
        live.drive(1, object(), None, None, epoch)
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

    def trial_while_a_stop_comes(page, p, rec, sig, epoch=None):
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

    def drive_then_stop(page, mode, recording=None, since=None, epoch=None):
        real_drive(page, mode, recording, since, epoch)
        stop_and_wait(live)

    monkeypatch.setattr(live, "drive", drive_then_stop)
    from host.session.host import Hold

    admit_and_serve(live, routine_cmd(), 1)
    assert isinstance(live.session.host.mode, Hold), f"the script that was installed is held, not left running: {said}"


def test_a_stop_between_the_two_checks_refuses_start_trial_and_installs_no_trial():
    """Realmodes checks under the runner lock, then installs the mode, then start_trial checks again under the same lock. The Stop
    count is bumped outside that lock, so a Stop can land between the two: start_trial must refuse (ValueError) and install no trial,
    and realmodes' except holds the installed Balance. Pinned here, deterministic: the stale epoch is what the second check sees."""
    from typing import Any, cast

    from host.served import reallive

    stub = live_stub(
        session=session_stub(ready=lambda: (_ for _ in ()).throw(AssertionError("reached"))),
    )
    stub.check_stop = lambda epoch: stub.stops.check(epoch)
    from tests.livestub import stops_for  # lazy: the Stop admission of the stub (RealLive.stops)

    stub.stops = stops_for(stub)
    epoch = 0  # taken by the caller before the build
    stub.stops.epoch = 1  # a Stop lands between the caller's check and start_trial's
    import pytest as _pt

    with _pt.raises(ValueError, match="Stop came"):
        reallive.RealLive.start_trial(
            cast(Any, stub),
            "page",
            Plan(Request("balance", 1.0, 1.0, None, "home"), "s", 1.0),
            None,
            "sig",
            epoch,
        )
    assert stub.trials.trial is None and stub.trials.meter is None, "a refused trial installed bookkeeping"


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
