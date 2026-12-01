"""`warm()`: every plant kernel, and the live Balance path's (the load test's, control/load.py), compiled
(or read from the cache) now, not at a first plant step or a first load window somewhere later (not the cache
itself: its freshness is source/jitcache.py's);
`ensure()` warms only when warm() never ran on these sources on this machine
(the cache is shared by every checkout: source/jitdir.py), one process at a time."""

from __future__ import annotations

import fcntl
import json
import sys
from pathlib import Path


ROOTS = ["plant/plant.py", "control/load.py"]  # the plant's kernels, and the live Balance path's (the load test's)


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
    from host.base.rate import HOST_HZ
    from host.session.modectx import KF
    from control.load import Load
    from plant.plant import Plant  # numba and the plant only when warming
    p = Plant("golf")
    p.f5(np.zeros(p.n), 3000, 0)  # a lumped command: the bank's queue
    p.step()  # plant/stepper.py steps, with the gate's update and the drives
    assert p.bank is not None  # the fast plant
    p.bank.step(p.t, np.zeros(p.n), np.zeros(p.n))  # the drives alone (a callback's resume)
    ld = Load(KF)  # the live Balance path's: the load test's tick, c2_at and fit (to the hinge scan, a load taken)
    for i in range(1200):
        ld.tick(i / HOST_HZ, np.zeros(2))
        if i % 7 == 0:
            ld.frame(i / HOST_HZ, np.array([0.0, 450.0 * (i / HOST_HZ) ** 2]), np.zeros(2), 0.25)
    assert ld.on
    closure = imports(ROOTS)
    keys = {f: k for f, k in jitcache.keyed().items() if relative(f) in closure}
    good = {f: k for f, k in keys.items() if k is not None}
    if len(good) != len(keys) or _stamp() != s:  # private kernels, or the sources moved meanwhile
        return
    s.parent.mkdir(parents=True, exist_ok=True)
    s.write_text(json.dumps(sorted(str(kernels(relative(f), k)) for f, k in good.items())))


def admitted() -> bool:
    """Whether a Plant on the built stewart.xml would load: plant/fresh.py admit() raises RuntimeError on each refusal, and missing assets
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
    s = _stamp()
    s.parent.mkdir(parents=True, exist_ok=True)
    with open(s.parent / "plant.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not compiled() and admitted():
            warm()

