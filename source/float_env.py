"""Which floating-point environment this process runs in.

The project has no dependency on macOS: what differs between machines is the last bit of a float
(Accelerate vs OpenBLAS summation order, Darwin libm / `__sincos_stret` vs glibc, LLVM codegen).
Tests are of three kinds, and this module is what the second and the third use:

  (a) correctness: tolerances (assert_allclose, assert_array_max_ulp with a justified bound), everywhere;
  (b) "behaviour unchanged": same-process A/B (kernel vs reference, before vs after) bit for bit; a
      kernel that mirrors Accelerate's order asserts exact where `mirrors_accelerate()` and <= N ulp
      elsewhere;
  (c) golden regressions (trace digests): tests/goldens.py, stored under tests/goldens/<key()>/;
  (c') the same, one record for every platform (tests/goldens/shared/, golden(..., shared=True)): only for a kernel that calls
      no libm, BLAS or LAPACK, on inputs built from IEEE + - * / sqrt (tests/kernel_inputs.py). The numpy twin that proves the
      record is true runs only where `mirrors_accelerate()`.

`key()` is also recorded in every generated asset's provenance (source/provenance.py); staleness
checks keep hashing inputs only.
"""

from __future__ import annotations

import platform as _py
import re
import sys
from functools import cache

EXACT_ACCELERATE = "darwin-arm64-accelerate"


@cache
def _blas() -> str:
    import numpy as np

    try:
        name = np.show_config(mode="dicts")["Build Dependencies"]["blas"]["name"]
    except (AttributeError, KeyError, TypeError):  # an exotic numpy build: the key still has to exist (a missing key, or a shape it does not have)
        name = "unknown"
    name = str(name).lower()
    return "openblas" if "openblas" in name else re.sub(r"[^a-z0-9]+", "", name) or "unknown"


@cache
def fingerprint() -> dict:
    """{os, arch, blas, numpy, numba, llvmlite, mujoco, python}: versions are those of the running process."""
    import llvmlite
    import mujoco
    import numba
    import numpy as np

    return {
        "os": sys.platform,
        "arch": _py.machine().lower(),
        "blas": _blas(),
        "numpy": np.__version__,
        "numba": numba.__version__,
        "llvmlite": llvmlite.__version__,
        "mujoco": mujoco.__version__,
        "python": _py.python_version(),
    }


def key() -> str:
    """A short slug of the float environment: darwin-arm64-accelerate, linux-aarch64-openblas."""
    f = fingerprint()
    return f"{f['os']}-{f['arch']}-{f['blas']}"


def mirrors_accelerate() -> bool:
    """True where a kernel written to follow Accelerate's summation order is bit-exact with numpy."""
    return key() == EXACT_ACCELERATE


if __name__ == "__main__":
    import json

    print(key())
    print(json.dumps(fingerprint(), indent=1))
