"""#199, #843: the session's mode label (Move, Script, Stream) is the installed mode's own (`Mode.label`), so the install is the only writer of a
drive's label: a Stop's hold in the gap after the drive returns keeps its own label, and no caller writes one."""

from types import SimpleNamespace

import numpy as np

from host.base.linkvocab import Status
from host.rules import zeros

from host.rules.planning import Plan
from host.served import realmove
from host.served.realmove import Go
from tests.built import home, rig
from tests.livestub import real_live, resting_machine, session_stub, stops_for
from tests.livestub import LeaseStub


def test_the_modes_that_run_carry_their_own_label():
    from host.session.scriptrun import ScriptRun
    from host.session.streammode import Stream

    assert (Go.label, ScriptRun.label, Stream.label) == ("move", "script", "stream")


def test_move_installs_a_mode_that_says_move_and_writes_no_label_after_the_drive(monkeypatch):
    """realmove hands drive a Go (its label is move); it writes none of its own after the drive returns (a Stop's hold could be overwritten then)."""
    p = SimpleNamespace(signature="sig", rig=rig(), rate=1.0, home=home())
    host = SimpleNamespace(trim_frozen=False, mode=SimpleNamespace(label="idle"), setpoint=p.home.copy())
    machine = resting_machine(status=lambda: Status(np.zeros(6), np.zeros(6), state="on"))
    assert zeros.trust_of(machine) is zeros.ZeroTrust.HOME_VERIFIED
    s = session_stub(host=host, machine=machine)
    s.require_on = lambda *a, **k: None
    s.ready = lambda: [p]
    s.plan_start = lambda: host.setpoint.copy()
    s.runner.rate = 1.0
    live = real_live(s, lambda m: None, lease=LeaseStub(holder=1))
    live.vision = None
    live.stops = stops_for(live)
    live.session = s
    live.planning = None
    live.wall = None
    seen: list = []
    monkeypatch.setattr(
        realmove.zerogate, "drive_gate", lambda live_, installing=False, action="move", rate_deg_s=None: None
    )
    monkeypatch.setattr(realmove.certify, "planner", lambda sig: SimpleNamespace())
    monkeypatch.setattr(
        realmove, "ask", lambda worker, name, start, target, *a, **k: Plan(start, target, 1.0, 1.0, None)
    )
    monkeypatch.setattr(realmove.certify, "Watch", lambda info: SimpleNamespace(cancel=lambda: None, worker=None))

    actions: list = []

    def drive(page, mode, rec=None, since=None, epoch=None, action="move", rate_deg_s=None):
        seen.append(mode.label)  # (the stub installs nothing: the label is the mode's)
        actions.append(action)

    monkeypatch.setattr(live, "drive", drive)
    realmove.start(live, 1, {"type": "move", "target": p.home.tolist(), "speed": 0.5})
    assert seen == ["move"], f"realmove did not hand drive a move: {seen}"
    assert actions == ["move_home"], f"a target at home is the allow-list's move home: {actions}"
    assert host.mode.label == "idle", f"realmove wrote a label after the drive returned: {host.mode.label!r}"


def test_a_stop_keeps_the_label_of_the_mode_it_replaces_and_takes_another_when_asked():
    """stop_mode (host/session/brake.py): the hold a stop leaves says what it replaced (a finished move is still Move); a label asked for wins,
    and a brake already under way is relabelled, not replaced (its end does not move)."""
    import numpy as np

    from host.session.brake import Brake, stop_mode

    host = SimpleNamespace(mode=Go.__new__(Go), ticks=(), setpoint=np.zeros(6))
    assert stop_mode(host).label == "move"
    assert stop_mode(host, "idle").label == "idle"
    brake = Brake(np.zeros(6), np.ones(6), 1.0, 0.0, "move")
    host.mode = brake
    assert stop_mode(host) is brake and brake.label == "move"
    assert stop_mode(host, "idle") is brake and brake.label == "idle"
