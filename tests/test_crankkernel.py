"""kin/crankkernel.py is kin/crank.py's numpy, bit for bit where it mirrors Accelerate's sums (class b,
tests/floatcmp.py; on another BLAS: within NEAR of it, structure and failure paths identical): the crank solve and the forward Newton
(chord, Newton, folded) of the kernels against the numpy they replaced (kept here as `Numpy`), on
poses and encoder reads inside and far outside the workspace; and the three numpy sums the kernel
reproduces by hand, one by one (when one fails, numpy changed how it sums)."""

import numpy as np
import pytest

from kin import crank as kin, crankkernel as kinkernel
from kin.crank import ZERO, CrankIK, pose_rotation
from core.angle import wrap as _wrap
from source.float_env import mirrors_accelerate
from tests.floatcmp import EPS, same

# off Accelerate's order: sum-order noise (1e-16 relative) through a Newton solve that stops at its tolerance;
# the box measured a largest gap of 6.82e-10 (linux-aarch64-openblas, 2026-10-20, all 7 tests): ~7x headroom
NEAR = 5e-9


class Numpy(CrankIK):
    """CrankIK as it was before the kernels: candidates, reach and _newton in numpy."""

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

    def _newton(self, q, guess, tol, iters, J, branch=None):
        x, last = np.array(guess, float), np.inf
        for _ in range(iters):
            try:
                err = _wrap(q - self.solve(x, q, branch))
            except ValueError:
                return None
            e = np.abs(err).max()
            if e < tol:
                return x
            if J is not None and e > 0.5 * last:
                return None
            last = e
            if J is None:
                Jx = self.jacobian(x, q, branch)
                if branch is None:
                    self.fk_jacobian = Jx
            x = x + np.linalg.solve(J if J is not None else Jx, err)
        return None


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


WORST = [0.0]  # off Accelerate's order: the largest gap _same saw (relative past 1, absolute under)


def _same_chord(out, a, b) -> bool:
    """The chord forward leaves (_fk_J): the last Jacobian Newton computed. Off Accelerate's order, after a
    forward that failed both ways (out an exception) it is a diverging Newton's last, where the iterates'
    rounding grows without bound (on the box, 7 of 64 seeds: up to 1.3e-7, where converged ones keep
    within 6.8e-10): only its presence and shape are the behavior then (the next call starts synced)."""
    if mirrors_accelerate() or not isinstance(out, tuple):
        return _same(a, b)
    return (a is None) == (b is None) and (a is None or np.shape(a) == np.shape(b))


def _is_fold(ik, q, out) -> bool:
    """`out` = (pose, the legs off their pose-0 branch) is a fold of q: every leg's crank on its nearest branch at
    the pose reaches q within NEAR, and the legs off pose 0's branch are the ones listed."""
    x, off = out
    cands, ok = ik.candidates(x)
    if not ok.all():
        return False
    branch = np.abs(_wrap(cands - q)).argmin(0)
    return bool(np.abs(_wrap(q - cands[branch, np.arange(ik.n)])).max() < NEAR) and [int(i) for i in np.flatnonzero(branch != ik.branch)] == off


def _found(out) -> bool:
    return isinstance(out, tuple) and len(out) == 2 and not isinstance(out[0], type)


def _same_fold(ik, q, a, b) -> bool:
    """`folded` on both sides. Off Accelerate's order, a q far off the path has several folds, and the damped
    Newton picks each step's branch by the nearest candidate: a last-bit tie sends the two sides to different
    folds (linux-aarch64-openblas, seed 5: one leg off vs two), or one side converges within its steps and the
    other does not. Then every fold found must be a fold of q (_is_fold); a fold found on one side only is
    counted (FOLD_SPLIT, bounded in the test). Elsewhere bit for bit."""
    if mirrors_accelerate() or _same(a, b) or not (_found(a) or _found(b)) or not (_found(a) or a is None) or not (_found(b) or b is None):
        return _same(a, b)
    if not (_found(a) and _found(b)):
        FOLD_SPLIT[0] += 1
    return all(_is_fold(ik, q, o) for o in (a, b) if _found(o))


def _same_fold_chord(fa, fb, a, b) -> bool:
    """The chord `folded` leaves: bit for bit when the folds are; after two different folds, each side's chord is
    present exactly when its own fold is."""
    if mirrors_accelerate() or _same(fa, fb):
        return _same(a, b)
    return (a is not None) == _found(fa) and (b is not None) == _found(fb)


FOLD_SPLIT = [0]  # off Accelerate's order: folds found on one side only (_same_fold)


def _sync(new, ref) -> None:
    """Off Accelerate's order, the kernel's state set to the reference's before each call: one solve from the
    same state per comparison. Else two Newton exits a tolerance apart become the next guesses, and the
    chords (_fk_J, _fold) the next solves', and the sequences drift apart: not a kernel's error."""
    if mirrors_accelerate():
        return
    new.fk_jacobian = None if ref.fk_jacobian is None else ref.fk_jacobian.copy()
    new.fold_chord = None if ref.fold_chord is None else (np.array(ref.fold_chord[0]), ref.fold_chord[1].copy())


def _call(ik, name, *a):
    try:
        return getattr(ik, name)(*a)
    except Exception as e:  # the type and the message are part of the behavior
        return type(e), str(e)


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


@pytest.mark.parametrize("seed", [5, 8])  # 8: the widest diverging-Newton chord gap on the box (_same_chord)
def test_forward_folded_and_the_jacobian_are_numpy_bit_for_bit(rig_json, seed):
    """Both sides take the same stateful sequence: encoder reads along a path, off it, wild, jumps."""
    new, ref = CrankIK(rig_json), Numpy(rig_json)
    rng = np.random.default_rng(seed)
    pose, x, errors, folded = np.zeros(6), ZERO.copy(), 0, 0
    for _ in range(1500):
        pose = np.clip(pose + rng.normal(size=6) * SCALE * 0.05, -SCALE, SCALE) if rng.random() < 0.7 else rng.normal(size=6) * SCALE * rng.choice([0.5, 1.0, 2.5])
        q = _call(ref, "solve", pose, np.zeros(6))
        q = np.zeros(6) if isinstance(q, tuple) else q
        q = q + rng.normal(size=6) * rng.choice([0, 0, 0, 0.05, 0.8])
        guess = x if rng.random() < 0.8 else ZERO
        _sync(new, ref)
        a, b = _call(ref, "forward", q, guess), _call(new, "forward", q, guess)
        assert _same(a, b), (q, guess, a, b)
        assert _same_chord(a, ref.fk_jacobian, new.fk_jacobian)
        errors += isinstance(a, tuple)
        x = x if isinstance(a, tuple) else a
        if rng.random() < 0.3:
            _sync(new, ref)
            fa, fb = _call(ref, "folded", q, (x, ZERO)), _call(new, "folded", q, (x, ZERO))
            assert _same_fold(ref, q, fa, fb) and _same_fold_chord(fa, fb, ref.fold_chord, new.fold_chord), (q, fa, fb)
            folded += fa is not None and not isinstance(fa, type)
        if rng.random() < 0.1:
            assert _same(_call(ref, "jacobian", pose, q), _call(new, "jacobian", pose, q))
    assert errors > 100 and folded > 3  # the failure paths (out of reach, no pose) and a fold were exercised
    print(f"folds found on one side only: {FOLD_SPLIT[0]} of {folded}")  # (pytest -s)
    assert FOLD_SPLIT[0] <= max(1, folded // 10), FOLD_SPLIT  # provisional: rare, not the rule (measured on the hosted runner)
    print(f"kin kernel vs numpy, largest gap off Accelerate's order: {WORST[0]:.3g}")  # (pytest -s)


def test_read_only_inputs_are_accepted_as_numpy_accepted_them(rig_json):
    new, ref = CrankIK(rig_json), Numpy(rig_json)
    pose = np.array([3.0, -2, 5, 1, -2, 3])
    q = ref.solve(pose)
    frozen = [a.copy() for a in (pose, q, ZERO)]
    for a in frozen:
        a.flags.writeable = False
    assert _same(new.reach(frozen[0], frozen[1]), ref.reach(pose, q))
    assert _same(new.forward(frozen[1], frozen[2]), ref.forward(q, ZERO))
    assert new.fk_jacobian is not None
    new.fk_jacobian.flags.writeable = False
    assert _same(new.forward(frozen[1], frozen[2]), ref.forward(q, ZERO))  # the chord on a frozen Jacobian


def test_numpy_sums_the_way_the_kernel_reproduces(rig_json):
    """R·c plain; upper·Rᵀ a fused multiply-add chain along k; einsum fma(a2, b2, a0·b0) + a1·b1: Accelerate's
    orders, exact where mirrors_accelerate(); elsewhere the kernel's sums are within the forward-error bound."""
    import math

    rng = np.random.default_rng(2)
    fma = math.fma
    for _ in range(300):
        R, U, c, B = rng.normal(size=(3, 3)), rng.normal(size=(6, 3)) * 100, rng.normal(size=3) * 100, rng.normal(size=(6, 3))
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
    for kernel in (kinkernel.candidates, kinkernel.reach, kinkernel.newton):
        assert kernel.signatures, kernel.__name__


def test_the_jacobian_step_is_the_kernels():
    assert kin.FK_STEP == [kinkernel.FD_STEP] * 6 and kin.DEG == kinkernel.DEG
