"""The thread guard: a thread the host's safety depends on reports its own death, whatever raised it.

`guarded(fn, on_death)` runs `fn`; when it raises anything (a bug, an error in the thread's setup, a BaseException), `on_death(e)` is called
on the dying thread and the exception is re-raised, so the thread's exception hook still prints the traceback. The owner's `on_death` ends what
it owns: the host's tick (host/served/realrun.py), the link's reader (host/machine/realmachine.py), the served session's threads
(host/served/reallive.py). `on_death` must not raise: nothing would be told after it.
"""

from __future__ import annotations

from collections.abc import Callable


def guarded(fn: Callable[[], None], on_death: Callable[[BaseException], None]) -> Callable[[], None]:
    """The thread target that runs `fn` under the guard (see the module docstring)."""

    def run() -> None:
        try:
            fn()
        except BaseException as e:
            on_death(e)
            raise

    return run
