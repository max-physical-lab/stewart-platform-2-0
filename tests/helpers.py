"""Light test helpers (no plant, no host): bit-for-bit array equality, a tilt about x or y, and a subprocess's stderr."""

import math
import subprocess
from pathlib import Path

import numpy as np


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


def routine_cmd(gen: str = "excite", params: dict | None = None, amp: float = 0.25, label: str = "t", **extra) -> dict:
    """The `script` command that runs a saved routine: the routine of generator `gen` (default: the excite multisine, 6 s) is compiled and saved into the test's
    routines folder (conftest sets the state folder per test: core.paths.routines_dir), then named at dry-run multiplier `amp` (host/served/routinerun.py)."""
    from host.calrun import calroutine

    p = {"secs": 6.0, "taper": 1.0} if params is None and gen == "excite" else (params or {})
    return {"type": "script", "name": "routine", "routine": calroutine.saved(label, gen, p), "amp": amp, **extra}
