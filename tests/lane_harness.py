"""The helpers the tests/test_lane*.py share: a lane's stderr, a poll for a file a job made, and the reaper of what a test's lane left."""

import os
import subprocess
from pathlib import Path

import pytest

# Every SP2_* variable is stripped from the inherited environment: the lane tests stripped three different
# prefix sets, and their union is all of SP2_*, so no knob of the developer's shell reaches a lane run.
def inherited_env() -> dict:
    return {k: v for k, v in os.environ.items() if not k.startswith("SP2_")}


def env(tmp: Path, slots: int | str | None = None, **extra: str) -> dict:
    """The environment of a lane.sh run under `tmp`, the base of every lane test (`extra` wins). It runs THIS lane.sh
    (MAIN), with its lane dir, old dir and legacy lock under `tmp`; the machine is not swapping (the real memory gate has
    its own tests); the guard looks every 0.1 s and does not ramp (tests count its passes, not wait for a ramp)."""
    e = inherited_env() | {"SP2_LANE_MAIN": "1", "SP2_LANE_DIR": str(tmp / "lane"), "SP2_LANE_OLD": str(tmp / "old"),
                           "SP2_LANE_LEGACY": str(tmp / "heavy.lock"), "SP2_PLAT_SWAPPING": "0",
                           "SP2_LANE_RAMP_S": "0", "SP2_LANE_GUARD_TICK": "0.1"}
    if slots is not None:
        e["SP2_LANE_SLOTS"] = str(slots)
    return e | extra


_OPEN: list = []  # the Box objects of the running test (objects with close()): closed, then swept, when it ends


def track(obj):
    """Register `obj` for the test's teardown (lane_place.Box: its holder is released and waited for)."""
    _OPEN.append(obj)
    return obj


@pytest.fixture(autouse=True)
def reaped(tmp_path):
    """Every lane job, holder, waiter, guard and watchdog a test starts under its tmp_path is gone when the test ends, pass or fail
    (a job left behind kept its lane slot and its guard for ~46 min, and failed the next test's lane)."""
    yield tmp_path
    while _OPEN:
        _OPEN.pop().close()
    reap(tmp_path)


def stderr(p: subprocess.Popen[str]) -> str:
    assert p.stderr is not None
    return p.stderr.read()


def reap(tmp: Path) -> list[int]:
    """SIGCONT then SIGKILL every process whose command names <tmp> (the test's lane jobs, waiters, guard and watchdog), and the whole group of
    each one that leads its own (guard_up/memguard_up setsid: the `sh lane.sh --guard` under the lockf does not name <tmp>). A failed watchdog
    test once left 8 processes, some stopped, alive for 20 min under a deleted worktree."""
    import os
    import signal

    rows = [ln.split(None, 3) for ln in subprocess.run(["ps", "-axo", "pid=,ppid=,pgid=,command="], capture_output=True, text=True).stdout.splitlines()]
    rows = [(int(p), int(pp), int(g), c) for p, pp, g, *rest in rows if p.isdigit() and pp.isdigit() and g.isdigit() for c in [rest[0] if rest else ""]]
    named = {p for p, _, _, c in rows if f"{tmp}/" in c}
    leaders = {p for p, _, g, _ in rows if p in named and p == g}
    victims = named | {p for p, _, g, _ in rows if g in leaders}
    while True:  # and every descendant: a job's `sleep 0.05` names no <tmp> and leads no group (11-30: 29 such, stopped, orphaned for an hour on felix)
        more = {p for p, pp, _, _ in rows if pp in victims} - victims
        if not more:
            break
        victims |= more
    victims -= {os.getpid(), os.getppid()}
    for sig in (signal.SIGCONT, signal.SIGKILL):
        for v in victims:
            try:
                os.kill(v, sig)
            except ProcessLookupError:
                pass
    return sorted(victims)
