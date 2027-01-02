"""The shared stand-ins of the served classes: each built from the product class it stands for, which is the one source of its fields and
methods (tests/test_stub_conformance.py keeps it so)."""

from host.session.holding import HOLDS
from functools import partial
from types import SimpleNamespace
import time
from typing import Any, cast

import numpy as np
from hwc.serve.control.lease import Lease

from host.contract.verbtable import VERBS


def live_stub(**fields: Any) -> Any:
    """A RealLive built by its own constructor (double_live), so every field the product reads is there, camd down (`vision` None). A test passes
    its own fields and methods beside them; a test that needs a Stop passes its own `stops`. It is constructed with no session (as before one is up) and the test's is assigned after: the constructor's Stop trim would
    otherwise bind to the fake's host."""
    live = double_live(lambda msg: None)
    for name, value in {"vision": None, **fields}.items():
        setattr(live, name, value)
    return live


class LeaseStub(Lease):
    """The hub's Lease (hwc.serve.control.lease), for the real machine's commands, with the fields a test passes."""

    def __init__(self, **fields: Any) -> None:
        super().__init__(VERBS.policy_for("real"), table=VERBS, holds=HOLDS)
        self.__dict__.update(fields)


def real_live(session: Any, emit: Any, lease: Any = None, kind: str = "real") -> Any:
    """A RealLive built by its own constructor (never object.__new__): a field the constructor adds (`trials`, the Stop counts) is then
    there for every test that uses this, so a fixture cannot lag the class. A test sets the fields it needs after this, as it always did.
    The machine has no past: a park record another test of this worker left behind would pin it (hwc/serve/machine/idlepark.py)."""
    from core import paths
    from host.served import idlepark
    from host.served.reallive import RealLive  # lazy: the served session's import is heavy

    (paths.state_dir() / f"{idlepark.FILE}.json").unlink(missing_ok=True)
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


def admitted(live: Any, msg: dict, page: Any = 1) -> Any:
    """`page` sends `msg` now; within what it returns, the calling thread runs it as the command thread would (RealLive.command, run_command)."""
    from hwc.serve.control import admission  # lazy: the served session's import is heavy

    admission.stamp(live, msg, page)
    return live.under(msg.pop(admission.WORK))


def stops_for(live: Any, run: Any = None, start: Any = None) -> Any:
    """The served machine's Stop admission (host/served/stopadmission.py) for a stub: its trim is the stub's own (TrimFreeze reads
    `live.session.host` and `live.vision`); its queue runs `run` (default: nothing) on `start`'s thread (default: none)."""
    from host.served.stopadmission import StopAdmission, TrimFreeze  # lazy: the served session's import is heavy

    return StopAdmission(
        TrimFreeze(live), run=run or (lambda msg: None), answer=lambda p, m, why: None, start=start or (lambda fn: None)
    )


def started(runner: Any, mode: Any, go_in: Any = lambda: None) -> None:
    """`mode` started on `runner` as host/served/realstart.py starts it, with no check of the caller's; `go_in`: what goes in with it."""
    ready = runner.orders.ready(mode)
    with runner.lock:
        start = runner.orders.install(ready, go_in)
    runner.orders.started(mode, start)


def snapshot_of(stub: Any) -> Any:
    """RealLive.snapshot() for a stub: the atomic (session, spec) read, of the stub's own `session` and `spec` (none when a test sets none) at each call."""
    return lambda: (stub.session, getattr(stub, "spec", None))


def runner_stub(**fields: Any) -> Any:
    """The served session's runner, at rest (#1303: the rtcore daemon's RtRunner, the only runner): not failed or tripped, no camera, 800 Hz,
    and a mark and since a test reads without a tick. A test passes what it drives beside them."""
    return rt_runner_stub(**fields)


def rt_runner_stub(**fields: Any) -> Any:
    """The daemon's runner (host/served/rtrun.py RtRunner), built by its own constructor, no host, not started: its daemon takes every order
    (tests/machinestub.py DaemonStub). A test passes what it drives."""
    from host.served.rtrun import RtRunner  # lazy: the served session's import is heavy
    from tests.machinestub import DaemonStub  # lazy: the link's import is heavy

    runner = RtRunner(None, cast(Any, None), cast(Any, SimpleNamespace(now=lambda: 0.0)), 400.0)
    # A runner always has its machine: its tape count reads `machine.tape_dropped` (RtRunner._counters, #1528), so a mark without one fails.
    runner.machine = resting_machine(tape_dropped=0, client=DaemonStub())
    for name, value in fields.items():
        setattr(runner, name, value)
    return runner


def host_stub(**fields: Any) -> Any:
    """A real Host, built by its own constructor (so every attribute the product reads is there), whose tick and frame move nothing: what
    a recording taps. A test passes Host's own fields; a name Host does not have is refused."""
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


def resting_machine(**fields: Any) -> Any:
    """An RtMachine with nothing wrong and no daemon (tests/machinestub.py MachineStub), the test's own fields and methods beside it."""
    from tests.machinestub import MachineStub  # lazy: the link's import is heavy

    machine = MachineStub()
    for name, value in fields.items():
        setattr(machine, name, value)
    return machine


def session_stub(**fields: Any) -> Any:
    """A served Session (host/served/realsession.py), built by its own constructor, so every field the product reads is there, at rest:
    `runner` (runner_stub, on the test's `host`), `log` (`add`), `machine`, `host`, `calib`, `geom`, `waiting`, `keeper`, `supply` (none), `clock` (the wall's).
    A test passes its own fields and methods beside them. The constructor builds no host and reads no rig file: a test that needs one passes it."""
    from unittest import mock  # lazy: only the stub needs it

    from host.served import realsession  # lazy: the served session's import is heavy

    # where the class computes a field from its machine or host, a test's own value stands instead
    own = {"calib": None, "mode": None} | {k: None for k in ("_twin",) if k in fields}
    cls = type("SessionStub", (realsession.Session,), own)
    clock = SimpleNamespace(now=time.monotonic, sleep=time.sleep)
    log = SimpleNamespace(add=lambda *a, **k: None)
    with (
        mock.patch.object(realsession, "rig_of", lambda: {}),
        mock.patch.object(realsession, "Host", lambda rig, rate: SimpleNamespace(cal=None)),
    ):
        session = cls(SimpleNamespace(), SimpleNamespace(zero_error=np.zeros(6)), cast(Any, clock), cast(Any, log))
    base = {"runner": runner_stub(), "machine": resting_machine(), "host": None, "calib": None}
    for name, value in {**base, **fields}.items():  # (a test sets its own host, mode or close beside the shape)
        setattr(session, name, value)
    if getattr(session.runner, "host", session.host) is None:  # (a runner stand-in with no host takes no orders)
        session.runner.host = session.host
    return session


def double_live(
    emit: Any,
    body: dict | None = None,
    stop: Any = None,
    others: list | None = None,
    session: Any = None,
    lease: Any = None,
    kind: str = "real",
) -> Any:
    """A RealLive whose collaborators a test replaces (the test double the ratchet asks for: a subclass, so an override is a method, not a
    reach from outside). `body`: method name -> function taking self first (`_run`, `_guarded`, `_shutdown`, ...), set on the subclass;
    `stop`: the stop event the constructor's is replaced by (`is_set`, `wait`, `set`), set on the instance in the subclass's own init, so a test
    holds the object it drives."""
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
        if others is not None:
            self._others = others  # (the loops the constructor made: none, for a test that starts nothing)

    double: Any = type("LiveDouble", (RealLive,), {**class_body, "__init__": __init__})
    return double()
