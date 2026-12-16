"""Where MuJoCo's C library is: the one the bindings load (dlopen hands back the same image), for
kernels that call it by symbol (plant/stepper.py, plant/gate.py), and the loader of a MuJoCo binary model from a mapping of its file
(`load_binary`: plant/mjb.py, plant/visual.py)."""

from __future__ import annotations

import ctypes
import glob
import mmap
import os
from collections.abc import Callable

import mujoco
import numpy as np


def _find() -> str:
    here = os.path.dirname(mujoco.__file__)
    found = sorted(glob.glob(os.path.join(here, "libmujoco*.dylib")) + glob.glob(os.path.join(here, "libmujoco.so*")))
    if not found:
        raise RuntimeError(f"no libmujoco next to {mujoco.__file__}")
    return found[0]


LIBMUJOCO = _find()
_load_fn: Callable[[int, int], int | None] | None = None  # mj_loadModelBuffer, bound once (_load_buffer)


def _load_buffer() -> Callable[[int, int], int | None]:
    global _load_fn
    if _load_fn is None:
        fn = ctypes.CDLL(LIBMUJOCO).mj_loadModelBuffer
        fn.restype, fn.argtypes = ctypes.c_void_p, [ctypes.c_void_p, ctypes.c_int]
        _load_fn = fn
    return _load_fn


def load_binary(fd: int) -> mujoco.MjModel:
    """The MjModel of the MuJoCo binary (.mjb) open at `fd`, made by MuJoCo's own loader (mj_loadModelBuffer: what
    MjModel.from_binary_path runs on the bytes it reads) from a read-only mapping of the file, not from a buffer of its own.

    from_binary_path reads the whole file into a buffer first, and that buffer is freed after the load but its pages stay counted
    in the process's footprint until the allocator returns them, some seconds later or not at all: a physics model (49 MB file)
    held 47 MB of it, the visual model (240 MB) 228 MB (12-11, phys_footprint: 27 -> 485 MB for the visual model, 256 MB as a
    mapping). A mapping is file-backed and clean: the footprint does not count it, and nothing is copied. Same bytes, same loader:
    the model is the same bit for bit (tests/test_mjb.py)."""
    size = os.fstat(fd).st_size
    mm = mmap.mmap(fd, size, access=mmap.ACCESS_READ)  # (read-only, shared: the same clean file pages either way)
    try:
        buf = np.frombuffer(mm, dtype=np.uint8)
        try:
            ptr = _load_buffer()(buf.ctypes.data, size)
        finally:
            del buf  # (the view holds the mapping: it closes below)
    finally:
        mm.close()
    if not ptr:
        raise ValueError(f"MuJoCo could not load the binary model open at fd {fd} ({size} bytes)")
    return mujoco.MjModel._from_model_ptr(
        ptr
    )  # (the model owns the pointer: MuJoCo frees it with the model; 4 loads and drops, flat, 12-11)
