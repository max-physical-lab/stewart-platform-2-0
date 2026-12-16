"""kin/crankkernel.py is kin/crank.py's numpy, bit for bit where it mirrors Accelerate's sums (class b,
tests/floatcmp.py; on another BLAS: within NEAR of it, structure and failure paths identical): the crank solve
against the numpy it replaced (kept here as `Numpy`), on poses and encoder reads inside and far outside the
workspace; the forward Newton and folded against the same numpy, within NEAR (the Jacobian is the analytic
formula, its rounding not numpy's sum order). The Jacobian is checked against central differences of the
crank solve, and forward against its own call history (it has no state: the same inputs, the same bits)."""

import numpy as np
import pytest

from kin import crankkernel as kinkernel
from kin.crank import ZERO, CrankIK, pose_rotation
from kin.crankkernel import DEG
from core.angle import wrap as _wrap
from source.float_env import mirrors_accelerate
from tests.floatcmp import EPS, same

# off Accelerate's order: sum-order noise (1e-16 relative) through a Newton solve that stops at its tolerance;
# the box measured a largest gap of 6.82e-10 (linux-aarch64-openblas, 2026-10-20, all 7 tests): ~7x headroom
NEAR = 5e-9
FD_STEP = 1e-4  # pose units (mm, deg): the central difference the analytic Jacobian is checked against
JAC_RTOL = 1e-7  # analytic vs central difference, relative to the largest entry of the matrix


class Numpy(CrankIK):
    """CrankIK as it was before the kernels: candidates, reach and the Newton in numpy; the Jacobian is the
    closed form of kin/crankkernel.py fill_jacobian, written out in numpy."""

    def candidates(self, pose):
        R = pose_rotation(*pose[3:])
        t = self.center - R @ self.center + np.asarray(pose[:3], float)
        u = self.upper @ R.T + t - self.pivot
        a, b = np.einsum("ij,ij->i", u, self.e1), np.einsum("ij,ij->i", u, self.e2)
        h = np.hypot(a, b)
        k = (np.einsum("ij,ij->i", u, u) + self.c**2 - self.rod**2) / (2 * self.c)
        ok = np.abs(k) <= h
        base, d = np.arctan2(b, a), np.arccos(np.clip(k / h, -1, 1))
        return _wrap(np.stack([base - d, base + d])), ok

    def reach(self, pose, prev=None, branch=None):
        cands, ok = self.candidates(pose)
        keep = np.full(self.n, np.nan) if prev is None else np.asarray(prev, float)
        return np.where(ok, cands[self.branch if branch is None else branch, np.arange(self.n)], keep), ok

    def jacobian(self, pose, branch=None):
        """dθ/dx = −(g·u_x) / G_θ per leg (the derivation in kin/crankkernel.py fill_jacobian), vectorised."""
        pose = np.asarray(pose, float)
        sel = self.branch if branch is None else np.asarray(branch)
        cands, ok = self.candidates(pose)
        if not ok.all():
            raise ValueError(f"pose {list(pose)} out of reach")
        th = cands[sel, np.arange(self.n)]
        R = pose_rotation(*pose[3:])
        D = self.upper - self.center
        U = D @ R.T + self.center + pose[:3] - self.pivot
        a, b = np.einsum("ij,ij->i", U, self.e1), np.einsum("ij,ij->i", U, self.e2)
        st, ct = np.sin(th)[:, None], np.cos(th)[:, None]
        g = ct * self.e1 + st * self.e2 - U / self.c[:, None]
        gth = -a * st[:, 0] + b * ct[:, 0]
        sr, cr, sp, cp, sy, cy = _trig(pose)
        Rx_r = np.array([[0, 0, 0], [0, -sr, -cr], [0, cr, -sr]], float)  # d/droll of Rx
        Ry_p = np.array([[-sp, 0, cp], [0, 0, 0], [-cp, 0, -sp]], float)  # d/dpitch of Ry
        Rz_y = np.array([[-sy, -cy, 0], [cy, -sy, 0], [0, 0, 0]], float)  # d/dyaw of Rz
        Rx, Ry, Rz = _rot(sr, cr, 0), _rot(sp, cp, 1), _rot(sy, cy, 2)
        dRs = [Rz @ Ry @ Rx_r, Rz @ Ry_p @ Rx, Rz_y @ Ry @ Rx]
        cols = [np.einsum("ij,ij->i", g, D @ dM.T) * DEG for dM in dRs]
        return -np.column_stack([g, *cols]) / gth[:, None]

    def _newton(self, q, guess, tol, iters, branch=None):
        x = np.array(guess, float)
        for _ in range(iters):
            try:
                err = _wrap(q - self.solve(x, q, branch))
                Jx = self.jacobian(x, branch)
            except ValueError:
                return None
            if np.abs(err).max() < tol:
                return x
            x = x + np.linalg.solve(Jx, err)
        return None


def _trig(pose):
    s = [np.sin(np.radians(v)) for v in pose[3:]]
    c = [np.cos(np.radians(v)) for v in pose[3:]]
    return s[0], c[0], s[1], c[1], s[2], c[2]


def _rot(s, c, axis):
    """Rx (0), Ry (1), Rz (2) of angle (sin s, cos c)."""
    if axis == 0:
        return np.array([[1, 0, 0], [0, c, -s], [0, s, c]], float)
    if axis == 1:
        return np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]], float)
    return np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]], float)


SCALE = np.array([25, 25, 20, 12, 12, 20.0])


def _same(a, b):
    if isinstance(a, (type, str)):
        return a == b
    if isinstance(a, tuple):
        return isinstance(b, tuple) and len(a) == len(b) and all(_same(x, y) for x, y in zip(a, b, strict=True))
    if a is None or b is None:
        return a is b
    a, b = np.asarray(a), np.asarray(b)
    if a.dtype != b.dtype or a.shape != b.shape:
        return False
    if mirrors_accelerate() or a.dtype.kind not in "f":
        return np.array_equal(a, b, equal_nan=True)
    if not np.array_equal(np.isnan(a), np.isnan(b)):
        return False
    gap = float(np.nanmax(np.abs(a - b) / np.maximum(1.0, np.abs(b)), initial=0.0))
    WORST[0] = max(WORST[0], gap)
    return gap <= NEAR


def _near(a, b) -> bool:
    """Forward's and the Jacobian's comparison: the analytic formula rounds differently from numpy's sum order, so
    within NEAR on every arithmetic result (exceptions and None compare as _same does)."""
    if isinstance(a, np.ndarray) and isinstance(b, np.ndarray):
        return a.shape == b.shape and bool(np.allclose(a, b, rtol=NEAR, atol=NEAR, equal_nan=True))
    return _same(a, b)


WORST = [0.0]  # off Accelerate's order: the largest gap _same saw (relative past 1, absolute under)


def _is_fold(ik, q, out) -> bool:
    """`out` = (pose, the legs off their pose-0 branch) is a fold of q: every leg's crank on its nearest branch at
    the pose reaches q within NEAR, and the legs off pose 0's branch are the ones listed."""
    x, off = out
    cands, ok = ik.candidates(x)
    if not ok.all():
        return False
    branch = np.abs(_wrap(cands - q)).argmin(0)
    return (
        bool(np.abs(_wrap(q - cands[branch, np.arange(ik.n)])).max() < NEAR)
        and [int(i) for i in np.flatnonzero(branch != ik.branch)] == off
    )


def _found(out) -> bool:
    return isinstance(out, tuple) and len(out) == 2 and not isinstance(out[0], type)


def _same_fold(ik, q, a, b) -> bool:
    """`folded` on both sides, within NEAR. A q far off the path has several folds, and the damped Newton picks each
    step's branch by the nearest candidate: a last-bit tie (the Jacobian's rounding) sends the two sides to different
    folds (linux-aarch64-openblas, seed 5: one leg off vs two), or one side converges within its steps and the other
    does not. Then every fold found must be a fold of q (_is_fold); a fold found on one side only is counted
    (FOLD_SPLIT, bounded in the test)."""
    if _found(a) and _found(b) and a[1] == b[1] and _near(a[0], b[0]):
        return True
    if not (_found(a) or _found(b)):
        return _same(a, b)
    if not (_found(a) and _found(b)):
        FOLD_SPLIT[0] += 1
    return all(_is_fold(ik, q, o) for o in (a, b) if _found(o))


FOLD_SPLIT = [0]  # off Accelerate's order: folds found on one side only (_same_fold)


def _call(ik, name, *a):
    try:
        return getattr(ik, name)(*a)
    except Exception as e:  # the type and the message are part of the behavior
        return type(e), str(e)


def _fd_jacobian_on(ik, pose, sel, h=FD_STEP):
    """Central differences of the crank solve on the branches sel, pose units: the Jacobian the analytic one replaces."""
    cols = []
    for k in range(6):
        dx = np.zeros(6)
        dx[k] = h
        cols.append(_wrap(ik.solve(pose + dx, None, sel) - ik.solve(pose - dx, None, sel)) / (2 * h))
    return np.array(cols).T


def _exact(a, b) -> bool:
    """The same bits (arrays by their bytes), or the same exception type and message."""
    if isinstance(a, np.ndarray) and isinstance(b, np.ndarray):
        return a.dtype == b.dtype and a.shape == b.shape and a.tobytes() == b.tobytes()
    return type(a) is type(b) and a == b


def test_the_crank_solve_is_numpy_bit_for_bit(rig_json):
    new, ref = CrankIK(rig_json), Numpy(rig_json)
    rng = np.random.default_rng(11)
    assert np.array_equal(new.branch, ref.branch)
    for scale in (0.05, 0.3, 1.0, 3.0):  # inside the workspace, at its edge, far outside
        for _ in range(500):
            pose, prev = rng.normal(size=6) * SCALE * scale, rng.normal(size=6)
            branch = rng.integers(0, 2, 6)
            assert _same(new.candidates(pose), ref.candidates(pose))
            for args in ((pose,), (pose, prev), (pose, prev, branch), (list(pose), None, list(branch))):
                assert _same(new.reach(*args), ref.reach(*args)), args
            assert _same(_call(new, "solve", pose, prev), _call(ref, "solve", pose, prev))


def test_the_analytic_jacobian_is_the_central_difference_across_the_motion_space(rig_json):
    """The exact Jacobian against central differences of the crank solve, at poses from home to the edge of the
    workspace and past it where the legs still close, on each leg's pose-0 branch and the others."""
    ik = CrankIK(rig_json)
    rng = np.random.default_rng(7)
    checked, worst = 0, 0.0
    for scale in (0.05, 0.3, 0.7, 1.0):
        for _ in range(150):
            pose = rng.normal(size=6) * SCALE * scale
            branch = None if rng.random() < 0.5 else rng.integers(0, 2, 6)
            try:
                J = ik.jacobian(pose, branch)
                sel = ik.branch if branch is None else branch
                Jfd = _fd_jacobian_on(ik, pose, sel)
            except ValueError:
                continue
            worst = max(worst, float(np.abs(J - Jfd).max() / np.abs(Jfd).max()))
            checked += 1
    print(f"analytic vs central difference: {checked} poses, largest relative error {worst:.3g}")  # (pytest -s)
    assert checked > 300
    assert worst < JAC_RTOL


def test_forward_is_a_function_of_q_and_guess_only(rig_json):
    """The same (q, guess) gives the same bits after any prior calls: a fresh instance, the same instance after a
    walk of forward, folded and jacobian calls at other poses, and forward again: all bit for bit equal."""
    rng = np.random.default_rng(4)
    cases = []
    for _ in range(40):
        pose = rng.normal(size=6) * SCALE * 0.3
        cases.append((CrankIK(rig_json).solve(pose), pose + rng.normal(size=6) * 2))
    cases.append((CrankIK(rig_json).solve(np.zeros(6)), ZERO))
    fresh = [_call(CrankIK(rig_json), "forward", q, g) for q, g in cases]
    ik = CrankIK(rig_json)
    first = [_call(ik, "forward", q, g) for q, g in cases]
    for _ in range(60):  # other poses, other guesses: the walk that a cached Jacobian would have remembered
        pose = rng.normal(size=6) * SCALE * rng.choice([0.2, 1.0, 2.5])
        q = _call(ik, "solve", pose)
        if isinstance(q, np.ndarray):
            _call(ik, "forward", q + rng.normal(size=6) * 0.05, pose)
            _call(ik, "folded", q, [pose, ZERO])
            _call(ik, "jacobian", pose)
    again = [_call(ik, "forward", q, g) for q, g in cases]
    assert all(_exact(f, a) and _exact(a, b) for f, a, b in zip(fresh, first, again, strict=True))
    assert sum(isinstance(f, np.ndarray) for f in fresh) > 30  # most guesses converge: the check is not vacuous


@pytest.mark.parametrize("seed", [5, 8])
def test_forward_folded_and_the_jacobian_match_the_numpy_formula(rig_json, seed):
    """Both sides take the same sequence: encoder reads along a path, off it, wild, jumps."""
    new, ref = CrankIK(rig_json), Numpy(rig_json)
    rng = np.random.default_rng(seed)
    pose, x, errors, folded = np.zeros(6), ZERO.copy(), 0, 0
    for _ in range(1500):
        pose = (
            np.clip(pose + rng.normal(size=6) * SCALE * 0.05, -SCALE, SCALE)
            if rng.random() < 0.7
            else rng.normal(size=6) * SCALE * rng.choice([0.5, 1.0, 2.5])
        )
        q = _call(ref, "solve", pose, np.zeros(6))
        q = np.zeros(6) if isinstance(q, tuple) else q
        q = q + rng.normal(size=6) * rng.choice([0, 0, 0, 0.05, 0.8])
        guess = x if rng.random() < 0.8 else ZERO
        a, b = _call(ref, "forward", q, guess), _call(new, "forward", q, guess)
        assert _near(a, b), (q, guess, a, b)
        errors += isinstance(a, tuple)
        x = x if isinstance(a, tuple) else a
        if rng.random() < 0.3:
            fa, fb = _call(ref, "folded", q, (x, ZERO)), _call(new, "folded", q, (x, ZERO))
            assert _same_fold(ref, q, fa, fb), (q, fa, fb)
            folded += fa is not None and not isinstance(fa, type)
        if rng.random() < 0.1:
            assert _near(_call(ref, "jacobian", pose), _call(new, "jacobian", pose)), pose
    assert errors > 100 and folded > 3  # the failure paths (out of reach, no pose) and a fold were exercised
    print(f"folds found on one side only: {FOLD_SPLIT[0]} of {folded}")  # (pytest -s)
    assert FOLD_SPLIT[0] <= max(1, folded // 10), (
        FOLD_SPLIT
    )  # provisional: rare, not the rule (measured on the hosted runner)
    print(f"kin kernel vs numpy, largest gap off Accelerate's order: {WORST[0]:.3g}")  # (pytest -s)


def test_read_only_inputs_are_accepted_as_numpy_accepted_them(rig_json):
    new, ref = CrankIK(rig_json), Numpy(rig_json)
    pose = np.array([3.0, -2, 5, 1, -2, 3])
    q = ref.solve(pose)
    frozen = [a.copy() for a in (pose, q, ZERO)]
    for a in frozen:
        a.flags.writeable = False
    assert _same(new.reach(frozen[0], frozen[1]), ref.reach(pose, q))
    assert _near(new.forward(frozen[1], frozen[2]), ref.forward(q, ZERO))
    assert _near(new.jacobian(frozen[0]), ref.jacobian(pose))


def test_numpy_sums_the_way_the_kernel_reproduces(rig_json):
    """R·c plain; upper·Rᵀ a fused multiply-add chain along k; einsum fma(a2, b2, a0·b0) + a1·b1: Accelerate's
    orders, exact where mirrors_accelerate(); elsewhere the kernel's sums are within the forward-error bound."""
    import math

    rng = np.random.default_rng(2)
    fma = math.fma
    for _ in range(300):
        R, U, c, B = (
            rng.normal(size=(3, 3)),
            rng.normal(size=(6, 3)) * 100,
            rng.normal(size=3) * 100,
            rng.normal(size=(6, 3)),
        )
        Rc = [(R[i, 0] * c[0] + R[i, 1] * c[1]) + R[i, 2] * c[2] for i in range(3)]
        UR = [[fma(U[i, 2], R[j, 2], fma(U[i, 1], R[j, 1], U[i, 0] * R[j, 0])) for j in range(3)] for i in range(6)]
        es = [fma(U[i, 2], B[i, 2], U[i, 0] * B[i, 0]) + U[i, 1] * B[i, 1] for i in range(6)]
        A = np.abs
        same(R @ c, Rc, 4 * EPS * (A(R) @ A(c)), "R @ c")  # forward error of a 3-term sum: <= 2 eps · Σ|terms|
        same(U @ R.T, UR, 4 * EPS * (A(U) @ A(R).T), "U @ R.T")
        same(np.einsum("ij,ij->i", U, B), es, 4 * EPS * np.einsum("ij,ij->i", A(U), A(B)), "einsum")


def test_sin_and_cos_stay_two_libm_calls():
    """LLVM fuses sin(x), cos(x) into Darwin's __sincos_stret, 1 ulp off in sin (0.35 % of the arguments):
    not in the solve (compiled afresh here: a cached kernel cannot be inspected)."""
    from numba import njit

    core = njit(error_model="numpy")(kinkernel.fill_candidates.py_func)
    core.compile("(float64[::1], float64[::1], float64[:, ::1], float64[:, ::1], boolean[::1])")
    asm = core.inspect_asm(core.signatures[0])
    assert "atan2" in asm and "sincos" not in asm


def test_the_kernels_are_compiled_at_import_not_at_a_first_call_in_the_hosts_tick():
    for kernel in (kinkernel.candidates, kinkernel.reach, kinkernel.jacobian, kinkernel.newton):
        assert kernel.signatures, kernel.__name__


def test_the_degree_is_the_kernels():
    assert kinkernel.DEG == DEG
