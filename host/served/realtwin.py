"""The twin's facts a real session plans on (host/served/realsession.py drives; this is what it plans with): the Plant and Safety Balance
needs. The real path loads MuJoCo models for planning (Plant), lazily, and steps no simulated machine: the ball lag is read from its
build product (host/machine/balllag.py), never fitted here."""

from __future__ import annotations
import logging
import threading
from hwc.ops import jsonlog
from host.machine.balllag import ball_lag


def twin_of(ball: str):
    """(Plant, Safety): the twin's facts (the ball, home, the motion space; no simulated machine is stepped), and a check that the ball's
    default lag is there to read (host/machine/balllag.py: the build product `npm run lag` wrote). Balance reads it at its start."""
    from plant.plant import Plant  # lazy: defers coal/mujoco/numba/scipy

    from ..safety.guard import Safety  # lazy: defers coal/numba/scipy

    plant = Plant(ball)
    safety = Safety(
        plant.signature, background=True
    )  # the stream walks and the sliders' ranges in the wall's child (host/served/realwall.py)
    try:
        ball_lag(ball)
    except RuntimeError as e:  # the product is missing or stale for these assets (`npm run lag` unfinished): moves do not need it; Balance reads it and is refused with this reason
        jsonlog.event(
            logging.getLogger(__name__),
            logging.WARNING,
            "ball_lag_not_fitted",
            f"ball lag not fitted ({e}): Balance is unavailable until it is",
        )
    except BaseException:  # (a file that does not parse: the wall's process is not left to the garbage collector, #398)
        safety.close()
        raise
    return plant, safety


def shared() -> None:
    """What every session of this process shares, built before its heap is frozen (host/base/heap.py, the first open): the twin's and the
    guard's modules and the motion space's collider (space/runtime.py server: the process's one)."""
    import plant.plant  # noqa: F401  # lazy: defers coal/mujoco/numba/scipy
    from space.runtime import server  # lazy: defers coal/numba

    from ..safety import guard  # noqa: F401  # lazy: defers coal/numba/scipy

    server()


class Twin:
    """The twin of one machine's ball, built once and kept: what a hub owns for its lifetime (host/served/reallive.py `RealLive.twin`), so the
    sessions it opens and drops (a device that comes and goes, an emulator opened again) share it. It does not depend on the power state or on
    the link: the Plant's models and the Safety's motion space and wall process cost ~17 s, and a relink that opened them on every try filled
    felix's memory overnight (#398). A session built without one owns its own (Session.close closes it).

    `get` builds at the first ask (the caller's thread: the frames' or the open's, whichever comes first; the other waits for the same one) and
    a failed build is not kept: the next ask builds again. `use(ball)`: another ball (sim.kind) drops what was built; the next `get` builds it.
    `close` ends it for good: the wall's process goes, and `get` refuses."""

    def __init__(self, ball: str):
        self.ball = ball
        self._lock = threading.Lock()
        self._built: tuple | None = None
        self._closed = False

    @property
    def built(self) -> tuple | None:
        """(Plant, Safety) if built and not closed, else None: what a reader that must not build looks at (the wall's poll, the mode gate)."""
        return self._built

    def get(self) -> tuple:
        with self._lock:
            if self._closed:
                raise RuntimeError("the twin is closed")
            if self._built is None:
                self._built = twin_of(self.ball)
            return self._built

    def use(self, ball: str) -> None:
        """The ball the twin is for (the emulated machine's: sim.kind): another one drops what was built."""
        with self._lock:
            if ball == self.ball:
                return
            old, self._built, self.ball = self._built, None, ball
        if old is not None:
            old[1].close()

    def close(self) -> None:
        with self._lock:
            old, self._built, self._closed = self._built, None, True
        if old is not None:
            old[1].close()
