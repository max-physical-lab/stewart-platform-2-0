"""The identification core: every still's plate pose and the chosen parameter blocks, fitted to what the sources saw and (when the
mechanism takes part) to what the encoders read, by robust nonlinear least squares (scipy least_squares, trf, sparse Jacobian).

    unknowns  each free block (a source's: host/sense/; the mechanism's: `legs` 66 kin/mech.py, `zero` 6 (each crank's, on top of
              legs'), `lash` 6 kin/lash.py, `shift` 6 per encoder frame other than the start's) and each still's pose (6)
    frames    a still's encoders read in the frame of the calibration it was taken in (Still.frame: 0 the start's). A rezero relabels
              the drives' count (ORIGIN), so another frame's offset is not in the files: it is fitted, `shift` (q + shift is frame 0's)
    factors   a source's residuals at the still's pose (its own sigma); the crank factor IK(pose) - q_encoder (sd_q) per leg (the identified
              IK reads encoder angles: kin/mech.py ik_of, kin/lash.py LashIK);
              a prior per free entry (its block's sd) that also settles the frames the data cannot see
    loss      soft_l1 at f_scale sigmas: a leg that misreads in one still is an outlier on its own crank factor only. A source with
              `robust = False` (a manual reference: host/sense/ruler.py) is quadratic: it is a deliberate measurement, not one of many
              noisy ones, and an outlier loss would let hundreds of stills outvote it when it is the one thing the camera cannot see

Which blocks are free is the caller's: the vision-only fit (lens, map: poses free, no mechanism), the first full fit (camera,
mechanism, lens, map), a refit of the mechanism with the camera held (the camera does not move: it anchors the base), a new
placement (place only, a few stills). Blocks not free are held at `values`.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, cast
from dataclasses import dataclass, field

import numpy as np
from scipy.optimize import least_squares
from scipy.sparse import lil_matrix

from host.sense import NotPlaceable
from kin import lash as LA
from kin import mech as MK
from kin.crank import CrankIK
from space.scene import home_pose

BOX_LO = np.array(
    [-40.0, -40.0, 0.0, -15.0, -15.0, -30.0]
)  # mm, deg: the pose box sampled (the motion space certifies)
BOX_HI = np.array([40.0, 40.0, 80.0, 15.0, 15.0, 30.0])

MECH = "mech"
SHIFT_SD = 0.2  # rad: an encoder frame's offset prior (a rezero moves each crank's reading by less than half a turn of the motor; wide: the data settles it)
LOWER = {
    (MECH, "lash"): 0.0
}  # a block's lower bound: a backlash is a dead band's width (12-01: held zeros let it go negative to
# stand in for each crank's offset, nozero-anchored@all in ident/geomstudy)


@dataclass
class Still:
    obs: dict  # source name -> its observation
    q: np.ndarray | None = None  # encoder angles (rad, 6); None: a view the mechanism does not take part in
    pose: np.ndarray | None = None  # a start (mm, deg); None: the first source's estimate
    frame: int = 0  # the encoder frame q is in (0: the start's; k: values[MECH]["shift"][6(k-1):6k] is added)


def q_of(values: dict, s: Still) -> np.ndarray:
    """The still's encoder angles in frame 0 (its own frame's fitted shift added)."""
    if s.q is None:
        raise ValueError("ident: a still without encoder angles has no frame to shift")
    if not s.frame:
        return s.q
    return s.q + values[MECH]["shift"][6 * (s.frame - 1) : 6 * s.frame]


@dataclass
class Problem:
    sources: dict  # name -> source (host/sense/)
    values: dict  # owner (a source's name, or MECH) -> block -> value (np.ndarray)
    free: list  # (owner, block) fitted; the rest held at values
    ik0: CrankIK | None = (
        None  # the rig's legs: the mechanism takes part when given (values[MECH]: legs 66, and zero 6, lash 6 if any)
    )
    sd_q: float = float(
        np.radians(0.05)
    )  # rad: a crank factor's sigma (the camera's own crank-equivalent noise ~0.03 deg, 12-01)
    f_scale: float = 3.0
    widen: dict = field(
        default_factory=dict
    )  # (owner, block) -> factor on its prior's sd (a study of what the data alone settles)

    def sd(self, owner: str, block: str) -> np.ndarray:
        k = np.asarray(self.widen.get((owner, block), 1.0), float)  # (a scalar, or one factor per entry)
        if owner != MECH:
            return k * self.sources[owner].sd(block)
        if block == "shift":
            return k * np.full(len(self.values[MECH]["shift"]), SHIFT_SD)
        return (
            k
            * {"legs": np.tile(MK.SD, 6), "zero": np.full(6, MK.SD[MK.NAMES.index("z")]), "lash": np.full(6, LA.SD)}[
                block
            ]
        )

    def ik(self, values: dict):
        """The identified legs at `values` (the mechanism must take part): a CrankIK, a LashIK when the values have a `lash`."""
        if self.ik0 is None:
            raise ValueError("ident: the mechanism does not take part in this problem (no ik0)")
        return MK.identified(self.ik0, values[MECH])


@dataclass
class Fit:
    values: dict
    poses: np.ndarray  # (n, 6)
    cost: float
    nfev: int
    status: int
    px_rms: dict = field(
        default_factory=dict
    )  # source -> rms of its residuals (its own units: raw px for the board, g for the IMUs)
    crank_deg: np.ndarray | None = (
        None  # (n, 6) crank factor residuals (deg), NaN where a still has no q or a leg does not reach
    )


def _copy(values: dict) -> dict:
    return {o: {b: np.array(v, float) for b, v in bl.items()} for o, bl in values.items()}


def start_pose(prob: Problem, st: Still) -> np.ndarray:
    if st.pose is not None:
        return np.asarray(st.pose, float)
    for name, o in st.obs.items():
        try:
            return prob.sources[name].estimate(o, prob.values[name])[0]
        except (
            NotPlaceable
        ):  # (too few corners, an IMU: the next source, else the encoders through FK; any other error is a fault)
            continue
    if st.q is None or prob.ik0 is None:
        raise ValueError("ident: a still whose sources cannot place it and that has no encoder reading (drop it)")
    ik = prob.ik(prob.values)
    return ik.forward(q_of(prob.values, st), guess=home_pose())


def solve(
    prob: Problem,
    stills: list[Still],
    max_nfev: int = 300,
    ftol: float = 1e-6,
    log: Callable[[str], None] | None = None,
) -> Fit:
    free = list(prob.free)
    sizes = [len(prob.values[o][b]) for o, b in free]
    offs = np.r_[0, np.cumsum(sizes)].astype(int)
    nfree, N = int(offs[-1]), len(stills)
    mech = prob.ik0 is not None
    poses0 = np.array([start_pose(prob, s) for s in stills])
    x0 = np.r_[np.concatenate([prob.values[o][b] for o, b in free]) if free else np.zeros(0), poses0.ravel()]
    lb = np.full(len(x0), -np.inf)
    for (o, b), a, c in zip(free, offs[:-1], offs[1:], strict=True):
        lb[a:c] = LOWER.get((o, b), -np.inf)
    x0 = np.maximum(x0, lb)
    prior_sd = np.concatenate([prob.sd(o, b) for o, b in free]) if free else np.zeros(0)
    prior_mu = x0[:nfree].copy()

    def unpack(x) -> tuple[dict, np.ndarray]:
        vals = _copy(prob.values)
        for (o, b), a, c in zip(free, offs[:-1], offs[1:], strict=True):
            vals[o][b] = x[a:c]
        return vals, x[nfree:].reshape(N, 6)

    def resid(x) -> np.ndarray:
        vals, P = unpack(x)
        ik = prob.ik(vals) if mech else None
        out = []
        for s, p in zip(stills, P, strict=True):
            for name in sorted(s.obs):
                out.append(prob.sources[name].residual(p, vals[name], s.obs[name]))
            if ik is not None and s.q is not None:
                q, ok = ik.reach(p)
                out.append(np.where(ok, (q - q_of(vals, s)) / prob.sd_q, 1e3))
        out.append((x[:nfree] - prior_mu) / prior_sd)
        return np.concatenate(out)

    # the Jacobian's sparsity: a block moves the rows its source says (a corner's map entry: that corner's two rows), a pose its still's
    blocks: list[tuple[np.ndarray, np.ndarray]] = []  # (row indices, col indices) pairs
    exact: list[np.ndarray] = []  # the rows of the sources that are not robust
    r = 0
    for k, s in enumerate(stills):
        pc = nfree + 6 * k + np.arange(6)
        for name in sorted(s.obs):
            o = s.obs[name]
            n = len(prob.sources[name].residual(poses0[k], prob.values[name], o))
            rows = r + np.arange(n)
            blocks.append((rows, pc))
            if not prob.sources[name].robust:
                exact.append(rows)
            for (ow, b), a in zip(free, offs[:-1], strict=True):
                if ow == name:
                    t = prob.sources[name].touch(b, o)
                    for j in range(t.shape[1]):
                        blocks.append((rows[t[:, j]], np.array([a + j])))
            r += n
        if mech and s.q is not None:
            rows = r + np.arange(6)
            blocks.append((rows, pc))
            for (ow, blk), a in zip(free, offs[:-1], strict=True):
                if ow == MECH:
                    if blk == "shift":  # (its frame's six: each leg's own crank; frame 0 has none)
                        if s.frame:
                            blocks += [(rows[[j]], np.array([a + 6 * (s.frame - 1) + j])) for j in range(6)]
                        continue
                    t = MK.touch() if blk == "legs" else np.eye(6, dtype=bool)  # (zero, lash: each leg's own crank)
                    for j in range(t.shape[1]):
                        blocks.append((rows[t[:, j]], np.array([a + j])))
            r += 6
    A = lil_matrix((r + nfree, nfree + 6 * N), dtype=np.int8)
    for rows, cols in blocks:
        if len(rows):
            A[np.ix_(rows, cols)] = 1
    for j in range(nfree):
        A[r + j, j] = 1
    scale = np.r_[prior_sd, np.tile([1.0, 1.0, 1.0, 0.1, 0.1, 0.1], N)]
    quad = np.zeros(r + nfree, bool)
    quad[np.concatenate(exact) if exact else np.zeros(0, int)] = True

    def loss(
        z: np.ndarray,
    ) -> (
        np.ndarray
    ):  # (scipy: rho(z) with z = (f / f_scale)^2; soft_l1, and rho(z) = z on the rows that are not robust)
        u = np.sqrt(1.0 + z)
        out = np.stack([2.0 * (u - 1.0), 1.0 / u, -0.5 / u**3])
        out[:, quad] = np.stack([z[quad], np.ones(int(quad.sum())), np.zeros(int(quad.sum()))])
        return out

    sol = least_squares(
        resid,
        x0,
        jac_sparsity=A.tocsr(),
        method="trf",
        loss=cast(Any, loss if exact else "soft_l1"),
        f_scale=prob.f_scale,
        x_scale=scale,
        bounds=(lb, np.inf),
        ftol=ftol,
        xtol=1e-10,
        max_nfev=max_nfev,
        verbose=0,
    )
    vals, P = unpack(sol.x)
    fit = Fit(vals, P.copy(), float(sol.cost), int(sol.nfev), int(sol.status))
    _summarise(prob, stills, fit)
    if log:
        log(
            f"ident: {N} stills, {nfree} free, nfev {fit.nfev}, status {fit.status}, cost {fit.cost:.1f}, px rms {fit.px_rms}"
        )
    return fit


def _summarise(prob: Problem, stills: list[Still], fit: Fit) -> None:
    ik = prob.ik(fit.values) if prob.ik0 is not None else None
    acc: dict = {}
    crank = np.full((len(stills), 6), np.nan)
    for k, (s, p) in enumerate(zip(stills, fit.poses, strict=True)):
        for name in s.obs:
            o = s.obs[name]
            r = prob.sources[name].residual(p, fit.values[name], o) * o.sd  # (the observation's own unit)
            acc.setdefault(name, []).append(r)
        if ik is not None and s.q is not None:
            crank[k] = np.degrees(ik.reach(p)[0] - q_of(fit.values, s))
    fit.px_rms = {n: round(float(np.sqrt(np.mean(np.concatenate(v) ** 2))), 4) for n, v in acc.items()}
    fit.crank_deg = crank if ik is not None else None


def camera_cranks(prob: Problem, values: dict, source: str, obs, guess=None) -> np.ndarray:
    """The encoder angles (rad) the camera implies for one observation: the pose it sees, through the identified mechanism's IK.
    A still's crank error (Follow's, the skip watch's) is this less the encoders' reading."""
    return camera_view(prob, values, source, obs, guess)[0]


def camera_view(prob: Problem, values: dict, source: str, obs, guess=None) -> tuple[np.ndarray, np.ndarray]:
    """(encoder angles rad, pose mm deg): camera_cranks and the pose it is of."""
    pose, _ = prob.sources[source].estimate(obs, values[source], guess)
    return prob.ik(values).reach(pose)[0], pose
