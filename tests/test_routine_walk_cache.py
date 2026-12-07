"""#419: a routine's walk is remembered by the certify worker (host/served/certjobs.py Walks.judged): the same table about the same home
at the same rate and ceiling is walked once, whatever routine name or amp it came under; a walk that refused or was cancelled is walked again.
The compile's walk at amp 1 is remembered too, so the first run at amp 1 is not walked again."""

from collections import OrderedDict
from types import SimpleNamespace

import numpy as np
import pytest

from host.served import certjobs


@pytest.fixture
def walks(monkeypatch):
    """The worker's script_check and routine_compile on a Walks made without its __init__ (no collider); the walk is counted instead."""
    w = certjobs.Walks.__new__(certjobs.Walks)
    vars(w).update(safety=SimpleNamespace(mover=None), judged=OrderedDict())
    spy = SimpleNamespace(w=w, walked=[], verdict={"bad": None})

    def script(mover, scr, home, rate, params, cancelled=lambda: False, progress=None):
        spy.walked.append(scr.label)
        return {"bad": spy.verdict["bad"], "peak": 10.0, "cap": 100.0, "k": 1.0, "accel": 5.0}

    monkeypatch.setattr(certjobs.admission, "script", script)
    return spy


CALL = SimpleNamespace(cancelled=lambda: False, progress=lambda *a: None)


def _table(k: int = 1) -> np.ndarray:
    """A routine's table (int32 µm/µrad rows): home at both ends, `k` scales the middle."""
    t = np.zeros((10, 6), "<i4")
    t[1:-1] = k * np.arange(48, dtype="<i4").reshape(8, 6)
    return t


TABLE = _table()
HOME = [0, 0, 30.0, 0, 0, 0]


def _params(name="a", amp=1.0):
    return {"routine": name, "id": "x", "n": 10, "dt_us": 10000, "amp": amp}


def test_the_same_table_home_and_rate_is_walked_once_under_any_name(walks):
    a = walks.w.script_check(CALL, "routine", _params("a"), HOME, 800.0, TABLE)
    b = walks.w.script_check(CALL, "routine", _params("b"), HOME, 800.0, TABLE.copy())
    assert a == b and len(walks.walked) == 1


@pytest.mark.parametrize(
    "change",
    [
        lambda t, h, r, p: (t * 2, h, r, p),  # another amp: another table
        lambda t, h, r, p: (t, [0, 0, 31.0, 0, 0, 0], r, p),
        lambda t, h, r, p: (t, h, 400.0, p),
        lambda t, h, r, p: (t, h, r, {**p, "vmax": 50.0}),
        lambda t, h, r, p: (t, h, r, {**p, "dt_us": 5000}),
    ],
    ids=["table", "home", "rate", "ceiling", "dt"],
)
def test_anything_the_walk_depends_on_walks_it_again(walks, change):
    walks.w.script_check(CALL, "routine", _params(), HOME, 800.0, TABLE)
    t, h, r, p = change(TABLE, HOME, 800.0, _params())
    walks.w.script_check(CALL, "routine", p, h, r, t)
    assert len(walks.walked) == 2


def test_a_refused_walk_is_not_remembered(walks):
    walks.verdict["bad"] = (1.0, [0] * 6)
    walks.w.script_check(CALL, "routine", _params(), HOME, 800.0, TABLE)
    walks.w.script_check(CALL, "routine", _params(), HOME, 800.0, TABLE)
    assert len(walks.walked) == 2 and not walks.w.judged


def test_the_compile_walk_is_the_first_run_at_amp_1(walks, monkeypatch):
    from host.routines import compile as routine_compile
    from host.routines.model import Routine

    monkeypatch.setattr(routine_compile, "compile_routine", lambda gen, params: SimpleNamespace(routine=Routine(TABLE, 10000), recipe={}, roundtrip=None))
    walks.w.routine_compile(CALL, "g", {}, HOME, 800.0)
    walks.w.script_check(CALL, "routine", _params(), HOME, 800.0, TABLE)
    assert len(walks.walked) == 1


def test_a_rebuilt_served_rig_is_walked_again(walks, monkeypatch):
    """scriptmath.speed reads the drive's ceiling from the served rig at every walk: another rig's bytes are another key (#419 review r1)."""
    walks.w.script_check(CALL, "routine", _params(), HOME, 800.0, TABLE)
    monkeypatch.setattr(certjobs, "rig_bytes", lambda: b'{"rebuilt": true}')
    walks.w.script_check(CALL, "routine", _params(), HOME, 800.0, TABLE)
    assert len(walks.walked) == 2


def test_the_worker_keeps_a_bounded_number(walks):
    for k in range(certjobs.JUDGED_KEEP + 3):
        walks.w.script_check(CALL, "routine", _params(), HOME, 800.0, _table(k + 1))
    assert len(walks.w.judged) == certjobs.JUDGED_KEEP
