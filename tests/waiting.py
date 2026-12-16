"""The one polling helper for tests: wait for a condition, never sleep for a guessed duration.

Two forms: `holds_within` returns whether the condition came true, for a test that branches on it;
`wait_until` raises an AssertionError naming what it waited for, so a timeout reads as the failed
assertion it is (not a TypeError from a None result). Both take a `clock` with `now()` and `sleep()`
(the emulator's virtual clock); without one they use an awake wall clock (`Awake`).

A wait for something to happen is a hang guard: it fires when nothing moves, not when the computer did not run the test. The job queue (jobdesk)
SIGSTOPs a job's whole process tree under memory pressure, for 30 s and more, and a loaded computer starves it for seconds:
a plain wall deadline ran out in both (#378, #411). `Awake` is spent by the wall time between two looks, a gap longer than STEP counting as
STEP: a pause or a starved process is not a hung system. A hang (nothing happens, the looks come at their own pace) spends it in full.
`Budget` is the same for a loop that keeps its own state; `patient` is `asyncio.wait_for` on it.
"""

import asyncio
import time
from collections.abc import Awaitable
from typing import Any, Callable, TypeVar

POLL_S = 0.01  # the default pause between looks: short, so a wait adds little to a test's runtime
STEP = 1.0  # s: the longest wall gap between two looks that is spent in full (the guards look every 0.005-0.25 s)
T = TypeVar("T")


class Awake:
    """A clock of awake wall time: `now()` advances by the wall time since the last look, at most STEP per look."""

    def __init__(self, mono: Callable[[], float] = time.monotonic) -> None:
        self._mono = mono
        self._t, self._last = 0.0, mono()

    def now(self) -> float:
        n = self._mono()
        self._t += min(n - self._last, STEP)
        self._last = n
        return self._t

    sleep = staticmethod(time.sleep)


class Budget:
    """`seconds` of awake wall time; `out()` is called at each look and says whether it is spent."""

    def __init__(self, seconds: float):
        self._clock, self._end = Awake(), seconds

    def out(self) -> bool:
        return self._clock.now() >= self._end


async def patient(aw: Awaitable[T], seconds: float) -> T:
    """`aw` (a coroutine or a task) to its end, or TimeoutError once `seconds` of awake wall time have passed."""
    task = asyncio.ensure_future(aw)
    budget = Budget(seconds)
    try:
        while True:
            done, _ = await asyncio.wait({task}, timeout=0.25)
            if done:
                return task.result()
            if budget.out():
                raise TimeoutError
    finally:
        if not task.done():
            task.cancel()


def holds_within(pred: Callable[[], Any], timeout: float = 5.0, *, clock: Any = None, interval: float = POLL_S) -> bool:
    """Whether `pred()` is truthy within `timeout` s on `clock`, polled every `interval` s."""
    c = clock or Awake()
    end = c.now() + timeout
    while c.now() < end:
        if pred():
            return True
        c.sleep(interval)
    return False


def wait_until(
    pred: Callable[[], Any],
    timeout: float = 5.0,
    what: str = "the condition",
    *,
    clock: Any = None,
    interval: float = POLL_S,
) -> None:
    """Return once `pred()` is truthy; raise AssertionError naming `what` if it is not within `timeout` s."""
    if not holds_within(pred, timeout, clock=clock, interval=interval):
        raise AssertionError(f"{what} did not hold within {timeout:g} s")


def first_value(
    fetch: Callable[[], Any],
    timeout: float = 5.0,
    what: str = "a value",
    *,
    clock: Any = None,
    interval: float = POLL_S,
) -> Any:
    """The first non-None result of `fetch()` within `timeout` s; raise AssertionError naming `what` otherwise."""
    found: list[Any] = []

    def got() -> bool:
        v = fetch()
        if v is not None:
            found.append(v)
        return v is not None

    wait_until(got, timeout, what, clock=clock, interval=interval)
    return found[0]


def path_appears(p: Any, timeout: float = 10.0, *, interval: float = POLL_S) -> None:
    """Return once the path `p` exists; raise AssertionError naming it if it does not within `timeout` s."""
    wait_until(p.exists, timeout, f"{p.name} to appear", interval=interval)


async def wait_until_async(
    pred: Callable[[], Any], timeout: float = 5.0, what: str = "the condition", *, interval: float = POLL_S
) -> None:
    """The async `wait_until`: polls on the running event loop, so the work that makes `pred()` true keeps running."""
    budget = Budget(timeout)
    while not pred():
        if budget.out():
            raise AssertionError(f"{what} did not hold within {timeout:g} s")
        await asyncio.sleep(interval)
