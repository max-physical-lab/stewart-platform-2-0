"""The served session's admission surface, stood in for a test that calls a verb with a fake live (host/served/reallive.py RealLive):
`admitted_epoch` (the Stop count the command was admitted under: 0, no Stop in the test) and `check_stop` (a Stop since that count:
none here). A test passes its own fields beside them; a test that needs a Stop builds its own check_stop."""

from functools import partial
from types import SimpleNamespace
import threading
import time
from typing import Any, cast


def live_stub(**fields: Any) -> SimpleNamespace:
    """`vision` None by default: camd down, as host/cal/zerogate.py kick reads it (a test passes its own to stand one in). The state groups
    RealLive has (`port`, `trials`, `recs`: host/served/livestate.py) are the real classes at rest, and `snapshot()` reads the stub's own
    `session` and `spec` at each call, so the code under test has one shape to read."""
    from host.served.livestate import PortClaimState, RecordingState, TrialState  # lazy: the served session's import is heavy

    live = SimpleNamespace(
        **{
            "admitted_epoch": lambda: 0,
            "check_stop": lambda epoch: None,
            "vision": None,
            "port": PortClaimState(),
            "trials": TrialState(),
            "recs": RecordingState(),
            **fields,
        }
    )
    if "snapshot" not in fields:
        live.snapshot = snapshot_of(live)
    return live


class LeaseStub:
    """A hwc.serve.lease Lease as the hub's code keys it: hashed by identity and weak-referenceable (host/session/leasing.py's tables), which a
    SimpleNamespace is not. Holds the fields a test passes."""

    def __init__(self, **fields: Any) -> None:
        self.__dict__.update(fields)


def real_live(session: Any, emit: Any, lease: Any = None, kind: str = "real") -> Any:
    """A RealLive built by its own constructor (never object.__new__): a field the constructor adds (`_finishers`, the Stop counts) is then
    there for every test that uses this, so a fixture cannot lag the class. A test sets the fields it needs after this, as it always did."""
    from host.served.reallive import RealLive  # lazy: the served session's import is heavy

    spec = cast(Any, SimpleNamespace(kind=kind))  # (a MachineSpec for the constructor's one read: its kind)
    return RealLive(session, spec, {}, emit, lease or LeaseStub(holder=None), 1.0)


def power_live(crank: Any, body: dict | None = None, **fields: Any) -> Any:
    """A RealLive for powerverb.power: the constructor's own fields, the crank engine, and the session's guard as a pass-through (a test
    reads the handler's effect, not the guard's). `body`: method overrides (see double_live)."""
    live = double_live(lambda msg: None, body={"_guarded": lambda self, fn, name: fn, **(body or {})})
    live.crank = crank
    for k, v in fields.items():
        setattr(live, k, v)
    return live


END_METHODS = {"_guarded": "guarded", "_die": "die", "_shutdown": "shutdown", "_cancel_jobs": "cancel_jobs"}


class CommandEpoch(threading.local):
    """The command thread-local a RealLive reads (`_cmd.epoch`, host/served/reallive.py): None on a thread that runs no command."""

    epoch: int | None = None


def stops_for(live: Any, run: Any = None, start: Any = None) -> Any:
    """The served machine's Stop admission (host/served/stopadmission.py) for a stub: its trim is the stub's own (TrimFreeze reads
    `live.session.host` and `live.vision`); its queue runs `run` (default: nothing) on `start`'s thread (default: none)."""
    from host.served.stopadmission import StopAdmission, TrimFreeze  # lazy: the served session's import is heavy

    return StopAdmission(TrimFreeze(live), run=run or (lambda msg: None), answer=lambda p, m, why: None, start=start or (lambda fn: None))


def snapshot_of(stub: Any) -> Any:
    """RealLive.snapshot() for a stub: the atomic (session, spec) read, of the stub's own `session` and `spec` (none when a test sets none) at each call."""
    return lambda: (stub.session, getattr(stub, "spec", None))


def runner_stub(**fields: Any) -> SimpleNamespace:
    """The served session's runner (host/served/realrun.py RealRunner) at rest: its lock (re-entrant, as the real one), not failed or
    tripped, no camera, 800 Hz, and the mark and since the verbs read. A test passes what it drives beside them."""
    base = {"lock": threading.RLock(), "failed": None, "tripped": None, "sensor": None, "sensor_fault": None, "rate": 800.0, "next": 0.0}
    base |= {"mark": lambda: 0, "since": lambda m: {"overruns": 0, "ticks": 1}, "attach": lambda host: None}
    return SimpleNamespace(**{**base, **fields})


def host_stub(**fields: Any) -> Any:
    """A real Host, built by its own constructor (so every attribute the product reads is there), whose tick and frame move nothing: what
    a recording taps. A test passes Host's own fields; a name Host does not have is refused."""
    import numpy as np  # lazy: the served host's import is heavy

    from core.rig import rig_of
    from host.session.host import Host

    class Still(Host):
        def tick(self, t, status):
            return np.zeros(6)

        def frame(self, f) -> None:
            return None

    host = Still(rig_of(), 500.0)
    for name, value in {"setpoint": np.zeros(6), "sync": SimpleNamespace(theta=0.0), **fields}.items():
        if not hasattr(host, name):
            raise AttributeError(f"host_stub: a Host has no {name!r}")
        setattr(host, name, value)
    return host


def session_stub(**fields: Any) -> SimpleNamespace:
    """The served session's teardown surface, as a real Session has it (host/served/realsession.py): `runner` (runner_stub), `log` (`add`),
    `machine` and `host` (none: no trim to bind), `calib` and `geom` (none), `waiting` (none: its drives read), `turns` (the whole-turn state
    a camera job marks: a new one), `applied` (no calibration applied), `clock` (`now`, `sleep`: the wall's). A test passes its own `close` beside it."""
    from host.rules.applied import Applied
    from host.served.realturn import Turns  # lazy: the served session's import is heavy

    base = {"runner": runner_stub(), "log": SimpleNamespace(add=lambda *a, **k: None), "machine": SimpleNamespace(), "host": None}
    base |= {
        "calib": None,
        "geom": None,
        "waiting": None,
        "keeper": None,
        "supply": None,
        "turns": Turns(),
        "applied": Applied(),
        "clock": SimpleNamespace(now=time.monotonic, sleep=time.sleep),
    }
    return SimpleNamespace(**{**base, **fields})  # (a test sets its own host, mode or close beside the shape)


def double_live(
    emit: Any,
    body: dict | None = None,
    stop: Any = None,
    cmd: Any = None,
    others: list | None = None,
    session: Any = None,
    lease: Any = None,
    kind: str = "real",
) -> Any:
    """A RealLive whose collaborators a test replaces (the test double the ratchet asks for: a subclass, so an override is a method, not a
    reach from outside). `body`: method name -> function taking self first (`_run`, `_guarded`, `_shutdown`, ...), set on the subclass;
    `stop`: the stop event the constructor's is replaced by (`is_set`, `wait`, `set`); `cmd`: the command thread-local (`epoch`), both set on the
    instance in the subclass's own init, so a test holds the object it drives."""
    from host.served.reallive import RealLive  # lazy: the served session's import is heavy

    spec = cast(Any, SimpleNamespace(kind=kind))

    # the session's end is a collaborator (host/served/realend.py): an override named for its method lands on that object, bound to the live
    end_overrides = {k: v for k, v in (body or {}).items() if k in END_METHODS}
    class_body = {k: v for k, v in (body or {}).items() if k not in END_METHODS}

    def __init__(self: Any) -> None:
        RealLive.__init__(self, session, spec, {}, emit, lease or LeaseStub(holder=None), 1.0)
        for k, fn in end_overrides.items():
            setattr(self.end, END_METHODS[k], partial(fn, self))
        if stop is not None:
            self._stop = stop
        if cmd is not None:
            self._cmd = cmd
        if others is not None:
            self._others = others  # (the loops the constructor made: none, for a test that starts nothing)

    double: Any = type("LiveDouble", (RealLive,), {**class_body, "__init__": __init__})
    return double()
