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

from host.contract import verbs
from host.served import reallive, realmodes, realmove, realscripts
from host.served.realstops import StopQueue
from host.session import streamverb
from tests.livestub import real_live
from host.session.policy import CERTIFY_S  # noqa: F401 (the wording's bound)
from host.rules.excite import home as stream_home

STOP = {"type": "stopScript"}
START = {"type": "script", "name": "excite"}
GO = {"type": "move", "target": [0.0] * 6, "speed": 0.5}
HOME = np.asarray(stream_home(), float)


def _session():
    host = SimpleNamespace(mode=None, setpoint=HOME.copy(), t=0.0, trim=None, lost=None, measured=lambda: HOME.copy(), trim_frozen=False)  # (a Host's)
    runner = SimpleNamespace(lock=threading.RLock(), rate=100.0, next=0.0, mark=lambda: 0, since=lambda m: {"overruns": 0, "ticks": 1},
                             sensor_fault=None)
    plant = SimpleNamespace(home=HOME, signature="sig", rig={}, ball=None)
    log = SimpleNamespace(add=lambda *a, **k: None)
    return SimpleNamespace(host=host, runner=runner, mode="idle", log=log, machine=None, require_on=lambda *a, **k: None,
                           ready=lambda: [plant], way_home=lambda plan=None: SimpleNamespace(T=1.0, t=0.0),
                           plan_start=lambda: HOME.copy(), set_mode=lambda m: None)


def _live(monkeypatch, build_hook):
    """A RealLive with the queues, admission and the real command path; `build_hook(live)` runs inside the start's build step."""
    said: list = []
    live: Any = real_live(None, said.append)  # the constructor's own fields (tests/livestub.py): none can lag the class
    live.policy = verbs.policy_for("real")
    live.inbox = reallive.Inbox(live.policy)
    live.session, live.lease = _session(), SimpleNamespace(holder=1, clock=lambda: 0.0, last=0.0)
    live.crank, live.planning, live.completed, live.rig_kind = None, None, 0.0, "platform"
    live.started_by, live.recording, live.wall = None, None, SimpleNamespace(anchor=lambda *a: None, stream=lambda t: None)
    live.trial, live.meter, live.trial_mark, live.hold_tap, live.trial_sig = None, None, None, None, "none"
    live._out, live._stopped_here, live.stops.lock, live.stops.epoch, live.stops.admitted = said.append, set(), threading.Lock(), 0, {}
    live._cmd, live._stop, live._wake = threading.local(), threading.Event(), threading.Event()
    live.stops.queue = StopQueue(run=lambda msg: live._run(None, msg), answer=lambda p, m, why: said.append({"to": p, "why": why}),
                                 start=lambda fn: threading.Thread(target=fn, daemon=True).start())
    live._guarded = lambda fn, name: fn
    monkeypatch.setattr(reallive.realcmd, "admit", lambda live_, msg, page: True)
    monkeypatch.setattr(reallive.realcmd, "refused", lambda msg, why, page: {"to": page, "why": why})
    monkeypatch.setattr(realscripts.zerogate, "gate", lambda live_: None)
    monkeypatch.setattr(realscripts, "build", lambda name, p: build_hook(live) or SimpleNamespace(label="x"))
    monkeypatch.setattr(realscripts, "params_for", lambda name, msg: {"scale": 0.25, "secs": 1.0, "taper": 0.1, "vmax": 0.0})
    monkeypatch.setattr(realscripts, "scale_ok", lambda s, *a, **k: s)
    monkeypatch.setattr(realscripts, "max_scale", lambda c: 1.0)
    monkeypatch.setattr(realscripts.scriptmath, "stretched", lambda s, k: s)
    monkeypatch.setattr(realscripts, "ScriptRun", type("FakeRun", (), {"__init__": lambda self, *a, **k: None}))
    monkeypatch.setattr(realscripts.certify, "worker", lambda sig: SimpleNamespace(cancel=lambda f: None))
    monkeypatch.setattr(realscripts, "certified", lambda walks, name, pr, home, rate, rig, watch=None: ((lambda s, t, r: None), {"k": 1.0, "peak": 1.0, "cap": 1.0}))
    monkeypatch.setattr(realmove, "_ask", lambda walks, name, *a, watch=None: SimpleNamespace(T=1.0, Tmin=1.0, binding="x"))
    monkeypatch.setattr(realmove.certify, "worker", lambda sig: SimpleNamespace(cancel=lambda f: None))
    return live, said


def _admit_and_serve(live, msg, page):
    """The command as the hub sends it (`command`), then the command thread takes it (`_commands`) until it has answered."""
    t = threading.Thread(target=live._commands, daemon=True)
    t.start()
    assert live.command(msg, page) is True
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and not live.inbox.empty():
        time.sleep(0.01)
    time.sleep(0.2)
    live._stop.set()
    live._wake.set()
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
    live, said = _live(monkeypatch, _stop_from_build if which == "script" else (lambda live_: None))
    if which == "script":
        msg = START
    elif which == "move":
        live.planning = None
        monkeypatch.setattr(realscripts.zerogate, "gate", lambda live_: _stop_from_build(live_))
        msg = GO
    elif which == "stream":
        live.session.require_on = lambda *a, **k: _stop_from_build(live)
        monkeypatch.setattr(streamverb, "_filter", lambda session, since: None)
        monkeypatch.setattr(streamverb, "Stream", type("FakeStream", (), {"__init__": lambda self, *a: None}))
        msg = {"type": "stream", "target": [0.0] * 6}
    else:
        live.session.require_on = lambda *a, **k: _stop_from_build(live)
        _balance_fakes(monkeypatch, live)
        msg = {"type": "mode", "mode": "balance", "secs": 1.0}
    _admit_and_serve(live, msg, 1)
    refusals = [m for m in said if m.get("to") == 1]
    assert refusals and "a Stop came" in refusals[0]["why"], refusals
    assert live.session.host.mode is None, "a start a Stop voided installs nothing"


def _balance_fakes(monkeypatch, live):
    p = SimpleNamespace(request=SimpleNamespace(mode="balance", record=None, secs=1.0), stage="s", tier="t", scale=0.25)
    monkeypatch.setattr(realmodes.modegate, "snapshot", lambda live_: SimpleNamespace(sig="sig"))
    monkeypatch.setattr(realmodes, "plan", lambda snap, msg: p)
    monkeypatch.setattr(realmodes, "TRIAL_MODES", ("balance",))
    from host.safety import certify
    monkeypatch.setattr(certify, "worker", lambda sig: SimpleNamespace(cancel=lambda f: None))
    monkeypatch.setattr(realscripts, "_ask", lambda walks, name, *a, watch=None: (lambda s, t, r: None))
    monkeypatch.setattr(live.session, "way_home", lambda f: SimpleNamespace(T=1.0, t=0.0), raising=False)
    import host.session.automodes as automodes
    import host.session.modectx as modectx
    monkeypatch.setattr(modectx, "from_real", lambda live_, scale: SimpleNamespace())
    monkeypatch.setattr(automodes, "build", lambda ctx, mode, way: SimpleNamespace())
    monkeypatch.setattr(automodes, "rebase", lambda mode, t: None)


def test_a_command_admitted_before_a_stop_is_voided_and_one_after_it_is_not(monkeypatch):
    live, _ = _live(monkeypatch, lambda live_: None)
    live.stops.epoch = 0
    live.stops.admitted[id(START)] = 0
    live.stops.epoch = 1  # a Stop admitted after the start
    live._cmd.epoch = live.stops.admitted[id(START)]
    assert live.admitted_epoch() == 0
    live._cmd.epoch = None
    assert live.admitted_epoch() == 1, "on no command's thread: the current count (a direct call)"


def test_a_direct_drive_after_a_stop_is_refused_even_after_an_enable(monkeypatch):
    """The guard itself, with no start in front of it: an epoch taken before a Stop does not pass (check_stop)."""
    live, _ = _live(monkeypatch, lambda live_: None)
    epoch = live.stops.epoch
    live.stops.epoch += 1  # a Stop
    with pytest.raises(ValueError, match="a Stop came while it was certified"):
        live.drive(1, object(), None, None, epoch)
    assert live.session.host.mode is None


def test_a_stop_while_the_worker_is_made_cancels_the_start_before_it_certifies(monkeypatch):
    """The Watch is the planning before the worker is made: a Stop then is a cancel (answered as one, not 'no script is running') and the
    start never runs its certification."""
    from host.safety import certify

    live, _ = _live(monkeypatch, lambda live_: None)
    certified_calls, answers = [], []
    monkeypatch.setattr(realscripts, "certified", lambda *a, **k: certified_calls.append(a))

    def worker_made(sig):
        answers.append(realscripts.stop(live))  # what the hub's Stop does while the worker is made
        return SimpleNamespace(cancel=lambda f: None)

    monkeypatch.setattr(certify, "worker", worker_made)
    with pytest.raises(ValueError, match="a Stop came while it was certified"):
        realscripts.start(live, 1, "excite", {})
    assert answers == [None] and certified_calls == [] and live.planning is None


def test_a_stop_that_comes_during_the_install_is_admitted_at_once_and_holds_the_balance(monkeypatch):
    """Round 9 (nit 5), rewritten for round 10: a Stop's admission takes the admission lock alone, so a Stop that comes while the Balance's
    install holds the runner's lock is admitted at once (its epoch and freeze written then), without waiting for the install. The install's
    thaw is then skipped (a Stop came since), and the Stop's hold leaves the Balance held: it is never left driving."""
    from host.session.host import Hold

    live, _ = _live(monkeypatch, lambda live_: None)
    _balance_fakes(monkeypatch, live)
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
    while time.monotonic() < deadline and live.stops.queue._busy:
        time.sleep(0.005)
    assert isinstance(live.session.host.mode, Hold), "the Balance is left installed after the Stop"
    assert live.session.host.trim_frozen is True, "the Stop's freeze was thawed by the install that it came during"


def test_a_way_home_the_worker_never_answers_is_refused_with_its_wording(monkeypatch):
    """`_ask` past its bound: a refusal that names the wait (its text is not empty), a CertifyTimeout (a ValueError)."""
    from concurrent.futures import Future

    class Silent:
        running = None

        def call(self, name, *args, progress=None):
            f = Future()
            f.set_exception(TimeoutError())
            return f

        def cancel(self, f):
            pass

        def restart(self):
            pass

    with pytest.raises(realscripts.CertifyTimeout, match="not certified within") as e:
        realscripts._ask(Silent(), "plan_home")
    assert isinstance(e.value, ValueError) and str(e.value)


def _stop_and_wait(live):
    """A stopScript admitted by the hub (`command`) and run to its end on the stop thread, as the hub does it."""
    live.command(STOP, 2)
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and live.stops.queue._busy:
        time.sleep(0.005)


def test_a_stop_in_the_gap_between_the_certification_and_the_install_is_a_cancel_not_a_refusal(monkeypatch):
    """The gap after a start's certification (its Watch is still the frames' `certifying` until the drive returns): a stopScript there
    cancels the start, and the start is refused with the Stop's words, not 'no script is running' followed by a silent void."""
    live, said = _live(monkeypatch, lambda live_: None)
    monkeypatch.setattr(realscripts.scriptmath, "stretched", lambda s, k: (_stop_and_wait(live), s)[1])
    _admit_and_serve(live, START, 1)
    refusals = [m for m in said if m.get("to") == 1]
    assert refusals and "a Stop came" in refusals[0]["why"], refusals
    assert not any("no script is running" in str(m) for m in said), "the Stop is not refused: it cancelled the start"
    assert live.session.host.mode is None and live.planning is None


def test_a_stop_just_after_a_script_is_installed_holds_it(monkeypatch):
    """A Stop that lands after the drive installed the script (the Watch is still set until the drive returns) holds the script: a cancel
    of a finished certification alone would leave it running."""
    live, said = _live(monkeypatch, lambda live_: None)
    monkeypatch.setattr(realscripts, "ScriptRun", type("FakeRun", (), {"__init__": lambda self, *a, **k: None, "over": lambda self, t: False,
                                                                       "scale": 0.25}))
    real_drive = live.drive

    def drive_then_stop(page, mode, recording=None, since=None, epoch=None):
        real_drive(page, mode, recording, since, epoch)
        _stop_and_wait(live)

    monkeypatch.setattr(live, "drive", drive_then_stop)
    from host.session.host import Hold

    _admit_and_serve(live, START, 1)
    assert isinstance(live.session.host.mode, Hold), "the script that was installed is held, not left running"


def test_a_stop_between_the_two_checks_refuses_start_trial_and_installs_no_trial():
    """M9: realmodes checks under the runner lock, then installs the mode, then start_trial checks again under the same lock. The Stop
    count is bumped outside that lock, so a Stop can land between the two: start_trial must refuse (ValueError) and install no trial,
    and realmodes' except holds the installed Balance. Pinned here, deterministic: the stale epoch is what the second check sees."""
    from types import SimpleNamespace
    from typing import Any, cast
    import threading

    from host.served import reallive

    stub = SimpleNamespace(session=SimpleNamespace(runner=SimpleNamespace(lock=threading.Lock()), ready=lambda: (_ for _ in ()).throw(AssertionError("reached"))),
                           trial=None, meter=None)
    stub.check_stop = lambda epoch: stub.stops.check(epoch)
    from tests.livestub import stops_for  # lazy: the Stop admission of the stub (RealLive.stops)
    stub.stops = stops_for(stub)
    epoch = 0  # taken by the caller before the build
    stub.stops.epoch = 1  # a Stop lands between the caller's check and start_trial's
    import pytest as _pt
    with _pt.raises(ValueError, match="Stop came"):
        reallive.RealLive.start_trial(cast(Any, stub), "page", SimpleNamespace(request=SimpleNamespace(mode="balance", secs=1.0, record=None), stage="s",
                                                                    tier="t", scale=1.0), None, "sig", epoch)
    assert stub.trial is None and stub.meter is None, "a refused trial installed bookkeeping"
