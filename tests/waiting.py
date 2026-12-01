"""The one polling helper for tests: wait for a condition, never sleep for a guessed duration.

Two forms: `holds_within` returns whether the condition came true, for a test that branches on it;
`wait_until` raises an AssertionError naming what it waited for, so a timeout reads as the failed
assertion it is (not a TypeError from a None result). Both take a `clock` with `now()` and `sleep()`
(the emulator's virtual clock); without one they use the monotonic wall clock.
"""

import asyncio
import time
from typing import Any, Callable

POLL_S = 0.01  # the default pause between looks: short, so a wait adds little to a test's runtime


class _WallClock:
    now = staticmethod(time.monotonic)
    sleep = staticmethod(time.sleep)


def holds_within(pred: Callable[[], Any], timeout: float = 5.0, *, clock: Any = None, interval: float = POLL_S) -> bool:
    """Whether `pred()` is truthy within `timeout` s on `clock`, polled every `interval` s."""
    c = clock or _WallClock
    end = c.now() + timeout
    while c.now() < end:
        if pred():
            return True
        c.sleep(interval)
    return False


def wait_until(pred: Callable[[], Any], timeout: float = 5.0, what: str = "the condition", *, clock: Any = None,
               interval: float = POLL_S) -> None:
    """Return once `pred()` is truthy; raise AssertionError naming `what` if it is not within `timeout` s."""
    if not holds_within(pred, timeout, clock=clock, interval=interval):
        raise AssertionError(f"{what} did not hold within {timeout:g} s")


def first_value(fetch: Callable[[], Any], timeout: float = 5.0, what: str = "a value", *, clock: Any = None,
                interval: float = POLL_S) -> Any:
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


async def wait_until_async(pred: Callable[[], Any], timeout: float = 5.0, what: str = "the condition", *,
                           interval: float = POLL_S) -> None:
    """The async `wait_until`: polls on the running event loop, so the work that makes `pred()` true keeps running."""
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout
    while not pred():
        if loop.time() >= end:
            raise AssertionError(f"{what} did not hold within {timeout:g} s")
        await asyncio.sleep(interval)
