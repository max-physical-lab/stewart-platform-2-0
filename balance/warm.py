"""`warm()`: every plant kernel, and the live Balance path's (the load test's, balance/load.py), compiled
(or read from the cache) now, not at a first plant step or a first load window somewhere later (not the cache
itself: its freshness is source/jitcache.py's);
`ensure()` warms only when warm() never ran on these sources on this machine
(the cache is shared by every checkout: source/jitdir.py), one process at a time."""

from __future__ import annotations

import fcntl
import json
import sys
from pathlib import Path


ROOTS = ["balance/plant.py", "balance/load.py"]  # the plant's kernels, and the live Balance path's (the load test's)


def _key() -> str:
    """Every source ROOTS import, hashed (a kernel's own key covers a subset), and the Python."""
    from source.closure import fingerprint, imports  # noqa: PLC0415 — stdlib only: no numba for a check

    return f"py{sys.version_info[0]}{sys.version_info[1]}-{fingerprint(sorted(imports(ROOTS)))}"


def _stamp() -> Path:
    from source.jitdir import stamp  # noqa: PLC0415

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
    import numpy as np  # noqa: PLC0415 — numpy and the plant only for this

    from source import jitcache  # noqa: PLC0415
    from source.closure import imports, relative  # noqa: PLC0415
    from source.jitdir import kernels  # noqa: PLC0415

    s = _stamp()
    from .estimator import KFSpec  # noqa: PLC0415
    from .load import Load  # noqa: PLC0415
    from .plant import Plant  # noqa: PLC0415 — numba and the plant only when warming
    p = Plant("golf")
    p.f5(np.zeros(p.n), 3000, 0)  # a lumped command: the bank's queue
    p.step()  # balance/stepper.py steps, with the gate's update and the drives
    assert p.bank is not None  # the fast plant
    p.bank.step(p.t, np.zeros(p.n), np.zeros(p.n))  # the drives alone (a callback's resume)
    ld = Load(KFSpec())  # the live Balance path's: the load test's tick, c2_at and fit (to the hinge scan, a load taken)
    for i in range(1200):
        ld.tick(i / 800, np.zeros(2))
        if i % 7 == 0:
            ld.frame(i / 800, np.array([0.0, 450.0 * (i / 800) ** 2]), np.zeros(2), 0.25)
    assert ld.on
    closure = imports(ROOTS)
    keys = {f: k for f, k in jitcache._KEYS.items() if relative(f) in closure}
    good = {f: k for f, k in keys.items() if k is not None}
    if len(good) != len(keys) or _stamp() != s:  # private kernels, or the sources moved meanwhile
        return
    s.parent.mkdir(parents=True, exist_ok=True)
    s.write_text(json.dumps(sorted(str(kernels(relative(f), k)) for f, k in good.items())))


def ensure() -> None:
    """warm() unless compiled(): under a lock, so N processes starting cold compile once."""
    s = _stamp()
    s.parent.mkdir(parents=True, exist_ok=True)
    with open(s.parent / "plant.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not compiled():
            warm()


EVERY = 1 / 120  # s between the camera frames a warm-up shows


def balance_for(ball: str, rig: dict, cam):
    """-> (Balance, Host): a throwaway Balance mode at home on a Host with no machine: only the mode's own kernels run on it."""
    import json  # noqa: PLC0415
    from dataclasses import replace  # noqa: PLC0415

    import numpy as np  # noqa: PLC0415

    from balance.ball import BALLS  # noqa: PLC0415
    from balance.control import Balancer, ControlSpec  # noqa: PLC0415
    from balance.estimator import KFSpec  # noqa: PLC0415
    from balance.plant import ASSETS  # noqa: PLC0415
    from balance.scenarios import lag  # noqa: PLC0415
    from host.host import Host  # noqa: PLC0415
    from host.modes import Balance  # noqa: PLC0415

    space = json.loads((ASSETS / "motion_space.json").read_text())
    nominal = BALLS[ball]
    home = np.asarray(space["home"]["pose"], float)
    cap = float(space["home"]["balance"]["balls"][ball]["cap"])
    control = replace(ControlSpec(), tilt_max=min(ControlSpec().tilt_max, cap))
    pivot = np.array([0.0, 0.0, cam.plate_top + (1 + nominal.k) * nominal.radius * 1e3])  # balance/control.py pivot
    bal = Balance(Balancer(nominal.k, pivot, control), nominal.k, nominal.radius * 1e3, cam, KFSpec(), lag(ball), base=home)
    host = Host(rig)
    host.mode, host.setpoint = bal, home.copy()
    return bal, host


def warm_balance_kernels(rig: dict, ball: str = "golf") -> None:
    """Balance's filter, controller and camera kernels (balance/kfkernel.py, ctlkernel.py, camkernel.py) loaded from the cache on a
    throwaway Balance reading a ball on the plate, so the live tick's first frame (budget 1.25 ms) does not load them."""
    import numpy as np  # noqa: PLC0415

    from balance.ball import BALLS  # noqa: PLC0415
    from balance.camera import Camera  # noqa: PLC0415
    from balance.sensor import Frame  # noqa: PLC0415

    cam = Camera(rig)
    bal, host = balance_for(ball, rig, cam)
    bal.log = False
    R, _ = host.belief(host.t)
    r = BALLS[ball].radius * 1e3
    top = np.asarray(cam.center, float) + [0.0, 0.0, cam.plate_top + r]
    bal.take(0.0, host, {"pos": top, "vel": np.zeros(3), "seen": 0.0})
    for k in range(4):
        t = k * EVERY
        px = cam.project(top, R)
        bal.frame(Frame(t, t, px, np.zeros(2), d_px=cam.diameter(top, R, r, px)), host)
        bal.pose(t, host)
