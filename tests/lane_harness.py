"""The helpers the tests/test_lane*.py share: a lane's stderr, a poll for a file a job made, and the reaper of what a test's lane left."""

import subprocess
import time
from pathlib import Path


def stderr(p: subprocess.Popen[str]) -> str:
    assert p.stderr is not None
    return p.stderr.read()


def until(p: Path, timeout: float) -> None:
    end = time.monotonic() + timeout
    while not p.exists():
        assert time.monotonic() < end, f"{p.name} never appeared"
        time.sleep(0.05)


def reap(tmp: Path) -> list[int]:
    """SIGCONT then SIGKILL every process whose command names <tmp> (the test's lane jobs, waiters, guard and watchdog), and the whole group of
    each one that leads its own (guard_up/memguard_up setsid: the `sh lane.sh --guard` under the lockf does not name <tmp>). A failed watchdog
    test once left 8 processes, some stopped, alive for 20 min under a deleted worktree."""
    import os
    import signal

    rows = [ln.split(None, 2) for ln in subprocess.run(["ps", "-axo", "pid=,pgid=,command="], capture_output=True, text=True).stdout.splitlines()]
    rows = [(int(p), int(g), c) for p, g, *rest in rows if p.isdigit() and g.isdigit() for c in [rest[0] if rest else ""]]
    named = {p for p, _, c in rows if f"{tmp}/" in c}
    leaders = {p for p, g, _ in rows if p in named and p == g}
    victims = (named | {p for p, g, _ in rows if g in leaders}) - {os.getpid(), os.getppid()}
    for sig in (signal.SIGCONT, signal.SIGKILL):
        for v in victims:
            try:
                os.kill(v, sig)
            except ProcessLookupError:
                pass
    return sorted(victims)
