"""#199: the session's mode label (Move, Script, Stream) is written with the drive's install, under the runner's lock, not by the caller after
the drive returns: a Stop's hold in that gap keeps its own label (the drive's install is the only writer of a drive's label)."""

import threading
from types import SimpleNamespace

from host.served import realmove
from host.served.reallive import RealLive
from tests.livestub import real_live, session_stub, snapshot_of, stops_for
from tests.lockorder import Recorder


class _Mode:
    pass


def _drive_self(owned: list):
    """A minimal `self` for RealLive.drive: the session's mode writes are recorded with whether the runner's lock is held."""
    rec = Recorder()
    lock = rec.wrap("R", threading.RLock())  # (the recorder's per-thread stack says whether the runner's lock is held)

    class Session:
        host = SimpleNamespace(setpoint=[0.0], mode=None)
        machine = None
        runner = SimpleNamespace(lock=lock)
        _mode = "idle"

        def require_on(self, planning=False, settle=False):
            return None

        @property
        def mode(self):
            return self._mode

        @mode.setter
        def mode(self, value):
            owned.append((value, "R" in rec.stack()))
            self._mode = value

    stops = SimpleNamespace(check=lambda epoch: None, epoch=0, thaw_if_no_stop=lambda seen: None)
    me = SimpleNamespace(session=Session(), spec=SimpleNamespace(kind="real"), stops=stops, lease=None, started_by=None, recording=None)
    me.snapshot = snapshot_of(me)  # (RealLive.snapshot: the atomic (session, spec) pair drive reads)
    return me


def test_the_drive_writes_its_label_under_the_runner_lock_with_the_install(monkeypatch):
    from host.served import realmodes

    owned: list = []
    me = _drive_self(owned)
    monkeypatch.setattr(realmodes, "refuse_second_tap", lambda live, rec: None)
    mode = _Mode()
    RealLive.drive(me, "page", mode, None, None, None, label="move")  # pyright: ignore[reportArgumentType] -- a minimal self: only the drive's attributes
    assert me.session.host.mode is mode
    assert ("move", True) in owned, f"the label was not written under the runner's lock: {owned}"


def test_move_does_not_write_its_own_label_after_the_drive(monkeypatch):
    """realmove hands its label to drive; it writes none of its own after the drive returns (a Stop's hold could be overwritten then)."""
    p = SimpleNamespace(signature="sig", rig=None, rate=1.0, home=None)
    host = SimpleNamespace(trim_frozen=False, mode=None, setpoint=[0.0])
    s = session_stub(host=host, mode="idle", machine=SimpleNamespace(status=lambda: SimpleNamespace(state="on"), zeros_unverified=None))
    s.require_on = lambda *a, **k: None
    s.ready = lambda: [p]
    s.plan_start = lambda: [0.0]
    s.runner.rate = 1.0
    live = real_live(s, lambda m: None, lease=SimpleNamespace(holder=1))
    live.vision = None
    live.stops = stops_for(live)
    live.session = s
    live.planning = None
    live.wall = None
    seen: list = []
    monkeypatch.setattr(realmove.zerogate, "gate", lambda live_: None)
    monkeypatch.setattr(realmove.certify, "planner", lambda sig: SimpleNamespace())
    monkeypatch.setattr(realmove, "ask", lambda *a, **k: SimpleNamespace(T=1.0, Tmin=1.0, binding=None))
    monkeypatch.setattr(realmove.certify, "Watch", lambda info: SimpleNamespace(cancel=lambda: None, worker=None))

    def drive(page, mode, rec=None, since=None, epoch=None, label=None):
        seen.append(label)  # (the stub installs nothing: the label is what realmove asks for)

    monkeypatch.setattr(live, "drive", drive)
    realmove.start(live, 1, {"type": "move", "target": [0, 0, 0, 0, 0, 0], "speed": 0.5})
    assert seen == ["move"], f"realmove did not hand its label to drive: {seen}"
    assert s.mode == "idle", f"realmove wrote its label after the drive returned: {s.mode!r}"
