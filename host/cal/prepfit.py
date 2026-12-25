"""The prepare motion's measurement: one 16 s waypoints run from home (yaw and tilt both ways, a still at every pose) read two ways.

- the level: each still's mean specific force through the stored mount (`imuid.level_from_stills`, halves = stills 0-4 and 5-9);
- the legs: between neighbouring stills the gyro's turn (bias interpolated from the stills' mean rates) against the encoders' turn, and the
  least-squares crank slip behind it per leg (a slipped belt is several teeth: ≥ 5° of crank, ≥ 1.5° of plate turn, against ≤ 0.47° seen sound).

Bars (each ~2x the sound machine's measured worst, all under the accepted 1°): halves ≤ 0.5°, a still's tilt ≤ 1° (in `level_from_stills`),
a move's turn error ≤ 1°. A continuous sweep instead of stops is biased ~0.5° (yaw acceleration reads as lean); the stills are the measurement.
"""

from __future__ import annotations

import numpy as np
from scipy.spatial.transform import Rotation

from host.cal import imudyn as D
from host.cal import imuid

YAW_DEG, TILT_DEG = 18.0, 6.0  # deg: the yaw telling level from bias, the tilts against it
MOVE_S, DWELL_S = 0.8, 0.8  # s per point: move, then dwell (10 points: 16.0 s)
POSES = np.array(
    [
        (0, 0, 0, 0, 0, 0),
        (0, 0, 0, 0, 0, YAW_DEG),
        (0, 0, 0, TILT_DEG, 0, 0),
        (0, 0, 0, 0, 0, -YAW_DEG),
        (0, 0, 0, -TILT_DEG, 0, 0),
        (0, 0, 0, 0, 0, YAW_DEG),
        (0, 0, 0, 0, TILT_DEG, 0),
        (0, 0, 0, 0, 0, -YAW_DEG),
        (0, 0, 0, 0, -TILT_DEG, 0),
        (0, 0, 0, 0, 0, 0),
    ],
    float,
)  # (mm, deg) about home: stills 0-4 turn with roll, 5-9 with pitch (the halves)
SPLIT = 5  # the halves boundary: stills 0-4 and 5-9
TURN_BAR_DEG = 1.0  # deg: a move's gyro-against-encoders turn error past this names its worst-gain leg a slip
STILL_SKIP_S = 0.3  # s at a dwell's head left out (the move's tail still settling)
STILL_MIN_S = 0.4  # s: a found still shorter than this is no dwell
GAP_S = 0.05  # s: a hole in the IMU stream past this (the stream runs at hundreds of Hz) is not measured, never a slip


def stills(run, stamp, arrive, f, w, ik, trim) -> dict:
    """One run's stills: (attitudes `R`, mean forces `F`, mean rates `W`, cranks `Q`, centres `C`) and the gyro samples
    (`t` host s mapped, `w` raw), through `ik` (its `forward(q, guess)` a pose) and the run's `trim` (rad, or None). `run` reads as
    `host/tapes/runlog.py` (tick_t, setpoint, reads(leg)). `why` non-empty: no IMU samples came (a silent stream)."""
    if len(f) == 0:
        return {"why": ["the IMU sent no samples during the motion"]}
    t = D.host_times(np.asarray(stamp, float), np.asarray(arrive, float))
    f, w = np.asarray(f, float), np.asarray(w, float)
    trim = np.zeros(6) if trim is None else np.asarray(trim, float)
    sp = np.asarray(run.setpoint, float)
    mv = np.abs(np.gradient(sp, axis=0)).sum(1) > 1e-7
    ed = np.flatnonzero(np.diff(np.r_[1, mv.astype(int), 1]))
    R, F, W, Q, C = [], [], [], [], []
    for a, b in zip(ed[::2], ed[1::2], strict=True):
        ta, tb = float(run.tick_t[a]), float(run.tick_t[min(b, len(mv) - 1)])
        if tb - ta <= STILL_MIN_S:
            continue
        lo = max(ta + STILL_SKIP_S, tb - 1.0)  # (the dwell's tail, past the settling head)
        m = (t > lo) & (t < tb)
        if m.sum() < 10:
            continue
        q = np.array([np.mean(v[(u > lo) & (u < tb)]) for u, v in (run.reads(i) for i in range(6))]) + trim
        if not np.isfinite(q).all():
            continue
        guess = sp[int(np.searchsorted(run.tick_t, (lo + tb) / 2))]
        R.append(D.rotations(np.asarray(ik.forward(q, guess), float)[None])[0])
        F.append(f[m].mean(0))
        W.append(w[m].mean(0))
        Q.append(q)
        C.append((lo + tb) / 2)
    if len(R) != len(POSES):
        return {
            "why": [f"{len(R)} stills found in the motion (want all {len(POSES)}: a missing dwell is not measured)"]
        }
    between = t[(t > C[0]) & (t < C[-1])]  # (with the centres themselves: a hole over one of them counts up to it)
    if (gap := float(np.diff(np.r_[C[0], between, C[-1]]).max())) > GAP_S:
        return {"why": [f"a {gap:.2f} s gap in the IMU stream during the motion (> {GAP_S:g} s): not measured"]}
    return {
        "R": np.array(R),
        "F": np.array(F),
        "W": np.array(W),
        "Q": np.array(Q),
        "C": np.array(C),
        "t": t,
        "w": w,
        "why": [],
    }


def _turns(got: dict, A: np.ndarray, kg: np.ndarray, ik, home: np.ndarray) -> dict:
    """Per move: the gyro's turn error against the encoders' (deg, end frame), the per-leg gain behind all moves (least squares),
    and the worst move's per-leg slips (rad of crank: each leg alone against that move's error, the naming a slip needs since a
    one-move slip is not a gain)."""
    R, Q, C, W = got["R"], got["Q"], got["C"], got["W"]
    t, w = got["t"], got["w"]
    bias = np.column_stack([np.interp(t, C, W[:, j]) for j in range(3)])
    plate = ((w - bias) / kg) @ A.T  # (sensor -> plate, the mount's columns)
    X, Y, err = [], [], []
    for n in range(len(C) - 1):
        m = (t > C[n]) & (t < C[n + 1])
        tt, ww = t[m], plate[m]
        turn = Rotation.identity()
        for k in range(len(tt) - 1):
            turn = turn * Rotation.from_rotvec((ww[k] + ww[k + 1]) / 2 * (tt[k + 1] - tt[k]))
        e = (Rotation.from_matrix(R[n].T @ R[n + 1]).inv() * turn).as_rotvec()
        err.append(np.degrees(e))
        Y.append(e)
        g = np.asarray(ik.forward(Q[n + 1], home), float)
        J = np.empty((3, 6))
        for i in range(6):
            q = Q[n + 1].copy()
            q[i] += 1e-3
            J[:, i] = (
                Rotation.from_matrix(R[n + 1].T @ D.rotations(np.asarray(ik.forward(q, g), float)[None])[0]).as_rotvec()
                / 1e-3
            )
        X.append(J * (Q[n + 1] - Q[n]))
    sol, *_ = np.linalg.lstsq(np.concatenate(X), np.concatenate(Y), rcond=None)
    err = np.array(err)
    worst = int(np.argmax(np.linalg.norm(err, axis=1)))
    dq = Q[worst + 1] - Q[worst]
    J = np.divide(
        X[worst], dq, out=np.zeros_like(X[worst]), where=dq != 0
    )  # (per rad of crank; a leg that did not turn explains nothing)
    slip = np.divide(
        J.T @ Y[worst], np.einsum("ij,ij->j", J, J), out=np.zeros(6), where=np.einsum("ij,ij->j", J, J) > 0
    )
    return {"err_deg": err, "gains": 1.0 + sol, "slip_rad": slip}


def fit(got: dict, A: np.ndarray, ka: np.ndarray, kg: np.ndarray, ik, home: np.ndarray) -> dict:
    """The level and the legs from one motion's stills (`stills`' output): `level_from_stills`' doc ({level_deg, level_sd_deg, k, bias_g,
    tilt_max_deg, halves_deg, why}) plus `turn_err_deg` (per move, deg), `gains` (per leg), `worst_leg` (0-based: the leg whose slip at
    the worst move is largest) and `slipped` (a move past `TURN_BAR_DEG`). `why` carries the level's bars and the slip's naming."""
    lev = imuid.level_from_stills(got["R"], got["F"], A, ka, split=SPLIT)
    if "level_deg" not in lev:
        return {**lev, "slipped": False}
    tr = _turns(got, A, kg, ik, home)
    norms = np.linalg.norm(tr["err_deg"], axis=1)
    worst_leg = int(np.argmax(np.abs(tr["slip_rad"])))
    slipped = bool(norms.max() > TURN_BAR_DEG)
    why = list(lev["why"])
    if slipped:
        why.append(
            f"a move's turn, gyro against encoders, {norms.max():.2f}° (> {TURN_BAR_DEG:g}°): motor {worst_leg + 1} slipped"
            f" ({np.degrees(tr['slip_rad'][worst_leg]):+.1f}° of crank at that move)"
        )
    return {
        **lev,
        "turn_err_deg": norms.tolist(),
        "gains": tr["gains"].tolist(),
        "worst_leg": worst_leg,
        "slipped": slipped,
        "why": why,
    }
