"""The served session's admission surface, stood in for a test that calls a verb with a fake live (host/served/reallive.py RealLive):
`admitted_epoch` (the Stop count the command was admitted under: 0, no Stop in the test) and `check_stop` (a Stop since that count:
none here). A test passes its own fields beside them; a test that needs a Stop builds its own check_stop."""

from types import SimpleNamespace
from typing import Any, cast


def live_stub(**fields: Any) -> SimpleNamespace:
    return SimpleNamespace(admitted_epoch=lambda: 0, check_stop=lambda epoch: None, **fields)


def real_live(session: Any, emit: Any, lease: Any = None, kind: str = "real") -> Any:
    """A RealLive built by its own constructor (never object.__new__): a field the constructor adds (`_finishers`, the Stop counts) is then
    there for every test that uses this, so a fixture cannot lag the class. A test sets the fields it needs after this, as it always did."""
    from host.served.reallive import RealLive  # lazy: the served session's import is heavy

    spec = cast(Any, SimpleNamespace(kind=kind))  # (a MachineSpec for the constructor's one read: its kind)
    return RealLive(session, spec, {}, emit, lease or SimpleNamespace(holder=None), 1.0)


def power_live(crank: Any, **fields: Any) -> Any:
    """A RealLive for powerverb.power: the constructor's own fields, the crank engine, and the session's guard as a pass-through (a test
    reads the handler's effect, not the guard's)."""
    live = real_live(None, lambda msg: None)
    live.crank, live._guarded = crank, (lambda fn, name: fn)
    for k, v in fields.items():
        setattr(live, k, v)
    return live


def stops_for(live: Any, run: Any = None, start: Any = None) -> Any:
    """The served machine's Stop admission (host/served/stopadmission.py) for a stub: its trim is the stub's own (TrimFreeze reads
    `live.session.host` and `live.vision`); its queue runs `run` (default: nothing) on `start`'s thread (default: none)."""
    from host.served.stopadmission import StopAdmission, TrimFreeze  # lazy: the served session's import is heavy

    return StopAdmission(TrimFreeze(live), run=run or (lambda msg: None), answer=lambda p, m, why: None, start=start or (lambda fn: None))


def session_stub(**fields: Any) -> SimpleNamespace:
    """The served session's teardown surface, as a real Session has it (host/served/realsession.py): `runner` (its lock, `failed`, the
    mark and since the verbs read), `log` (`add`), `machine` and `host` (none: no trim to bind). A test passes its own `close` beside it."""
    import threading

    runner = SimpleNamespace(lock=threading.RLock(), failed=None, mark=lambda: 0, since=lambda m: {"overruns": 0, "ticks": 1})
    base = {"runner": runner, "log": SimpleNamespace(add=lambda *a, **k: None), "machine": SimpleNamespace(), "host": None}
    base.update(fields)  # (a test sets its own host, mode or close beside the shape)
    return SimpleNamespace(**base)
