"""Gauss–Newton with a forward-difference Jacobian: the one solver of the host's small fits (poses, cameras, boards, cranks)."""

from __future__ import annotations

import numpy as np


def gauss_newton(f, y, x0, steps, iters: int, tol: float = 1e-2, on_step=None) -> tuple[np.ndarray, np.ndarray]:
    """(x, J): the x whose f(x) best matches y (least squares), from `x0`, and the Jacobian of the last iteration (at the x before its step).

    `steps` are the finite-difference steps, one per entry; the loop ends once no entry moves by `tol` of its step (tol 0: all `iters`
    iterations run). `on_step(k, r)`: called after iteration k with the residual y − f(x) it started from."""
    if iters < 1:
        raise ValueError(f"gauss_newton: {iters} iterations")
    x, steps = np.array(x0, float), np.asarray(steps, float)
    for k in range(iters):
        f0 = f(x)
        J = np.stack([(f(x + h * e) - f0) / h for e, h in zip(np.eye(len(x)), steps, strict=True)], 1)
        r = y - f0
        step = np.linalg.lstsq(J, r, rcond=None)[0]
        x = x + step
        if on_step is not None:
            on_step(k, r)
        if np.abs(step / steps).max() < tol:
            break
    return x, J
