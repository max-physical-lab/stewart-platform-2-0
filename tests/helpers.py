"""Light test helpers (no plant, no host): bit-for-bit array equality, a tilt about x or y, and a subprocess's stderr."""

import functools
import math
import subprocess
from pathlib import Path

import numpy as np
from hwc.serve.routines import model
from hwc.serve.routines.store import NameTaken, Shelf

from core import paths
from host import routines


def bits(a, b) -> bool:
    return np.array_equal(np.asarray(a).view(np.int64), np.asarray(b).view(np.int64))


def tilt(a_deg: float, axis=0) -> np.ndarray:
    a = math.radians(a_deg)
    c, s = math.cos(a), math.sin(a)
    return np.array([[1, 0, 0], [0, c, -s], [0, s, c]]) if axis == 0 else np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]])


def stderr(p: subprocess.Popen[str]) -> str:
    assert p.stderr is not None
    return p.stderr.read()


ROOT = Path(__file__).resolve().parent.parent
VENDORED = "web/vendor/"  # third-party code copied verbatim (tools/vendor-three.sh, hashed in SHA256SUMS): not ours to split or scan


def tracked(*suffixes: str) -> list[str]:
    """The repo's own tracked files with these suffixes (vendored code excluded), that exist in the working tree."""
    out = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    return [f for f in out.splitlines() if f.endswith(suffixes) and not f.startswith(VENDORED) and (ROOT / f).is_file()]


@functools.lru_cache(maxsize=1)
def _judge_here():
    """(the assets' motion space as a certify worker walks it, its signature, the plant's home): built once per process, the judge a hub's compile asks."""
    from host.safety.guard import Safety
    from plant.fresh import admit

    signature, home, _ = admit(paths.ASSETS / "stewart.xml")
    return Safety(signature, walks=True), signature, home


def compile_here(gen: str, params: dict):
    """The compile a hub makes (host/served/realroutines.py build), made in this process on this checkout's assets: (the Routine, its recipe, its stamp)."""
    from hwc.motor.rate import HOST_HZ

    from host import routines
    from host.routines import compiled
    from host.safety import admission

    safety, signature, home = _judge_here()
    c = routines.compile_routine(gen, params)
    check = admission.script(safety.mover, c.routine.script(), home, HOST_HZ, {})
    return c.routine, c.recipe, compiled.stamp_of(compiled.conditions(signature, HOST_HZ, home), dict(check))


def routine_cmd(gen: str = "excite", params: dict | None = None, label: str = "t", **extra) -> dict:
    """The `script` command that runs a saved routine: the compiled routine of generator `gen` (default: the excite multisine, 6 s, at its dry-run scale 0.25) is
    compiled here as a hub compiles it and saved into the test's routines folder (conftest sets the state folder per test: core.paths.routines_dir), then named."""

    p = {"secs": 6.0, "taper": 1.0} if params is None and gen == "excite" else dict(params or {})
    if gen == "excite":
        p.setdefault("scale", 0.25)
    r, recipe, stamp = compile_here(gen, p)
    name = f"{label}-{model.id_of(r.id, stamp)[:10]}"
    try:
        Shelf(paths.routines_dir(), routines.kind()).save(name, r, recipe, stamp)
    except NameTaken as e:
        name = e.existing
    return {"type": "script", "name": "routine", "routine": name, **extra}


def stamp(space: str = "s" * 16, rate: float = 800.0, home=None, **check):
    """A stamp (host/routines/compiled.py) made by hand, for the layers below a hub (the store, the catalogue, the run's checks): the conditions are what is
    given (the others are fixed), the check passes unless `check` says otherwise."""
    from host.routines import compiled
    from space.scene import home_pose

    home = [float(x) for x in home_pose()] if home is None else home  # the built home unless given
    cond = {"space": space, "rig": "r" * 64, "rate": rate, "home": list(home), "accel_cap": 4943.0, "judge": "j" * 64}
    return compiled.stamp_of(cond, {"bad": None, "peak": 50.0, "cap": 200.0, "k": 1.0, "accel": 100.0, **check})
