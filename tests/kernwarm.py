"""`warm()`: every plant kernel, compiled
(or read from the cache) now, not at a first plant step or a first load window somewhere later (not the cache
itself: its freshness is source/jitcache.py's);
`ensure()` warms only when warm() never ran on these sources on this machine
(the cache is shared by every checkout: source/jitdir.py), one process at a time.

`ensure_hub()`: the same for the kernels a hub's start calls. On a computer that never ran them the first hub took 140 s to its first page
against 10 s after it (oscar, loaded, 12-24), past the wait of the tests that open one, and tests that started together each compiled them all."""

from __future__ import annotations

import contextlib
import fcntl
import json
import re
import subprocess
import sys
from pathlib import Path


ROOTS = ["plant/plant.py"]  # the plant's kernels
HUB = "host/served/realbuild.py"  # builds the session a hub serves
HUB_S = 900.0  # s its first page may wait here (6x the 140 s above)


def _key() -> str:
    """Every source ROOTS import, hashed (a kernel's own key covers a subset), and the Python."""
    from source.closure import fingerprint, imports  # stdlib only: no numba for a check

    return f"py{sys.version_info[0]}{sys.version_info[1]}-{fingerprint(sorted(imports(ROOTS)))}"


def _stamp() -> Path:
    from source.jitdir import stamp

    return stamp("plant", _key())


def compiled() -> bool:
    """warm() ran on these sources and every kernel directory it filled is still there (gc)."""
    s = _stamp()
    try:
        dirs = json.loads(s.read_text())
    except (OSError, ValueError):
        return False
    if not all(any(Path(d).glob("*.nbi")) for d in dirs):
        return False
    s.touch()  # in use: gc keeps it as long as the kernels
    return True


def warm() -> None:
    """A plant's kernels compiled into the cache: a fresh checkout's first step otherwise pays
    numba's compile (~8 s on a quiet laptop, a minute on a loaded felix) wherever it falls.
    Stamped (with the kernel directories) only if no source moved while it ran."""
    import numpy as np  # numpy and the plant only for this

    from source import jitcache
    from source.closure import imports, relative
    from source.jitdir import kernels

    s = _stamp()
    from plant.plant import Plant  # numba and the plant only when warming

    p = Plant("golf")
    p.f5(np.zeros(p.n), 3000, 0)  # a lumped command: the bank's queue
    p.step()  # plant/stepper.py steps, with the gate's update and the drives
    assert p.bank is not None  # the fast plant
    p.bank.step(p.t, np.zeros(p.n), np.zeros(p.n))  # the drives alone (a callback's resume)
    closure = imports(ROOTS)
    keys = {f: k for f, k in jitcache.keyed().items() if relative(f) in closure}
    good = {f: k for f, k in keys.items() if k is not None}
    if len(good) != len(keys) or _stamp() != s:  # private kernels, or the sources moved meanwhile
        return
    s.parent.mkdir(parents=True, exist_ok=True)
    s.write_text(json.dumps(sorted(str(kernels(relative(f), k)) for f, k in good.items())))


def admitted() -> bool:
    """Whether a Plant on the built stewart XML would load: plant/fresh.py admit() raises RuntimeError on each refusal, and missing assets
    are not admitted either."""
    from core.paths import ASSETS
    from plant.fresh import admit

    xml = ASSETS / "stewart.xml"
    if not xml.is_file():
        return False
    try:
        admit(xml)
    except RuntimeError:
        return False
    return True


def ensure() -> None:
    """warm() unless compiled(), and not when a Plant would refuse the built assets (admitted()): warm() builds a Plant, and that refusal
    would end the whole test session from pytest_configure. The tests that need a Plant refuse on their own, each with the command to
    run. Under a lock, so N processes starting cold compile once."""
    with _alone(_stamp(), "plant.lock"):
        if not compiled() and admitted():
            warm()


@contextlib.contextmanager
def _alone(stamp: Path, name: str):
    """One process of this computer at a time, by the lock `name` beside `stamp`."""
    stamp.parent.mkdir(parents=True, exist_ok=True)
    with open(stamp.parent / name, "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def hub_kernels() -> list[str]:
    """The kernel modules a hub's build reaches (each keys its cache by its imports: source/jitcache.py) and what those import. A change to any
    other file of the hub compiles nothing."""
    from source.closure import ROOT, imports

    keyed = re.compile(r"^ *(from|import) .*\bjitcache\b", re.M)
    return sorted(imports([f for f in imports([HUB]) if keyed.search((ROOT / f).read_text())]))


def hub_stamp() -> Path:
    from source.closure import fingerprint
    from source.jitdir import stamp

    return stamp("hub", f"py{sys.version_info[0]}{sys.version_info[1]}-{fingerprint(hub_kernels())}")


def ensure_hub() -> None:
    """A hub on the emulator started once on this computer for these kernels, in a process of its own (it leaves threads and a session
    behind), under a lock as ensure() is. Started, not started well: where no hub can start, the tests that open one say why, each on its
    own, and none waits here for it again."""
    s = hub_stamp()
    with _alone(s, "hub.lock"):
        if not s.exists() and admitted():
            start = [sys.executable, "-c", "from tests.kernwarm import start_hub; start_hub()"]
            r = subprocess.run(start, capture_output=True, text=True)
            if r.returncode:
                print(f"kernwarm: no hub started here, its kernels may be cold:\n{r.stderr[-1500:]}", file=sys.stderr)
            s.touch()
        elif s.exists():
            s.touch()  # in use: gc keeps it as long as the kernels


def start_hub() -> None:
    """A hub on the emulator, to its first page."""
    import asyncio

    from tests.realws import emu_server  # the whole hub only for this

    async def once() -> None:
        async with emu_server(booted=True, hello_s=HUB_S):
            pass

    asyncio.run(once())
