"""The helpers the tests/test_lane*.py share: a poll for a file a job made, and the reaper of what a test's lane left."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
LANE_LIB = ROOT / "tools" / "lane-lib.sh"
FAKE_JOBDESK = ROOT / "tests" / "fake_jobdesk.sh"
PLAT = ROOT / "tools" / "plat.sh"
LOCKF = ROOT / "tools" / "lockf.sh"


def lockf_shim(bin_dir: Path) -> None:
    """Puts a lockf(1) in `bin_dir` when the host has none (the Linux runner): tools/lockf.sh's Linux branch, the lock every tool takes
    where it names lockf. A host with its own lockf(1) keeps it: nothing is written there. The tests that fake a Darwin host
    (SP2_PLAT_OS=darwin) or a remote felix need it; the Linux branch is forced here so the shim cannot call itself."""
    if shutil.which("lockf") is not None:
        return
    shim = bin_dir / "lockf"
    shim.write_text(f'#!/bin/sh\nSP2_PLAT_OS=linux exec sh "{LOCKF}" "$@"\n')
    shim.chmod(0o755)


def run_marker() -> str:
    """The path mark of every run worktree on felix, read from its owner (tools/lane-lib.sh): a test that fakes a lane job names it."""
    return subprocess.run(
        ["sh", "-c", f'. "{LANE_LIB}"; printf %s "$run_marker"'], capture_output=True, text=True, check=True
    ).stdout


# Every SP2_* variable is stripped from the inherited environment: the lane tests stripped three different
# prefix sets, and their union is all of SP2_*, so no knob of the developer's shell reaches a lane run.
def inherited_env() -> dict:
    return {k: v for k, v in os.environ.items() if not k.startswith("SP2_")}


def env(tmp: Path, **extra: str) -> dict:
    """The environment of a lane.sh run under `tmp`, the base of every lane test (`extra` wins). It runs THIS lane.sh
    (MAIN), against the fake jobdesk (its files under `tmp`), its job mark under `tmp`."""
    fake = {"SP2_JOBDESK": str(FAKE_JOBDESK), "FAKE_JOBDESK": str(tmp)}
    return inherited_env() | {"SP2_LANE_MAIN": "1"} | fake | extra


def jobdesk_calls(tmp: Path) -> list[str]:
    calls = tmp / "calls"
    return calls.read_text().splitlines() if calls.exists() else []


_OPEN: list = []  # the Box objects of the running test (objects with close()): closed, then swept, when it ends


def track(obj):
    """Register `obj` for the test's teardown (lane_place.Box: its holder is released and waited for)."""
    _OPEN.append(obj)
    return obj


@pytest.fixture(autouse=True)
def reaped(tmp_path):
    """Every lane job, holder, waiter and watchdog a test starts under its tmp_path is gone when the test ends, pass or fail
    (a job left behind kept its lane slot for ~46 min, and failed the next test's lane)."""
    yield tmp_path
    while _OPEN:
        _OPEN.pop().close()
    reap(tmp_path)


def reap(tmp: Path) -> list[int]:
    """SIGCONT then SIGKILL every process whose command names <tmp> (the test's lane jobs, waiters, guard and watchdog), and the whole group of
    each one that leads its own (memguard_up setsid: the `sh lane.sh --memguard` under the lockf does not name <tmp>). A failed watchdog
    test once left 8 processes, some stopped, alive for 20 min under a deleted worktree."""
    import os
    import signal

    rows = [
        ln.split(None, 3)
        for ln in subprocess.run(
            ["ps", "-axo", "pid=,ppid=,pgid=,command="], capture_output=True, text=True
        ).stdout.splitlines()
    ]
    rows = [
        (int(p), int(pp), int(g), c)
        for p, pp, g, *rest in rows
        if p.isdigit() and pp.isdigit() and g.isdigit()
        for c in [rest[0] if rest else ""]
    ]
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
