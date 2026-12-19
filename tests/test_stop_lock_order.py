"""Stop admission takes the runner lock before the admission lock on a guarded write."""

from __future__ import annotations

import threading

from types import SimpleNamespace

from tests.livestub import stops_for
from tests.lockorder import Recorder

STOP = {"type": "power", "action": "stop"}


def test_the_admission_lock_is_never_held_over_any_lock_but_the_follow_lock():
    """#204 lock-order recorder: the locks taken by a guarded write and Stop admission are recorded. S (the admission lock) is held
    over nothing but V (the Follow lock); the runner's lock is taken before S, never after."""
    rec = Recorder()
    runner_lock = rec.wrap("R", threading.RLock())
    stops = stops_for(SimpleNamespace(vision=None, session=None))
    stops.lock = rec.wrap("S", stops.lock)
    assert stops.commit(stops.epoch, runner_lock, lambda: "wrote") == "wrote"
    stops.admit(2, "stop", True, STOP, frozenset())
    assert rec.violations("S", {"V"}) == set(), (
        f"a lock taken under the admission lock: {sorted(rec.violations('S', {'V'}))}"
    )
    assert ("R", "S") in rec.edges, f"the runner lock was not taken before S: {sorted(rec.edges)}"
