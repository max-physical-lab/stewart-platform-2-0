"""Where MuJoCo's C library is: the one the bindings load (dlopen hands back the same image), for
kernels that call it by symbol (balance/stepper.py, balance/gate.py)."""

from __future__ import annotations

import glob
import os

import mujoco


def _find() -> str:
    here = os.path.dirname(mujoco.__file__)
    found = sorted(glob.glob(os.path.join(here, "libmujoco*.dylib")) + glob.glob(os.path.join(here, "libmujoco.so*")))
    if not found:
        raise RuntimeError(f"no libmujoco next to {mujoco.__file__}")
    return found[0]


LIBMUJOCO = _find()
