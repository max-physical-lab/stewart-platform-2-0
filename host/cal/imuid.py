"""How crooked the plate IMU sits, measured by the system itself, with what is and is not pinned said.

Input is one IMU stream and the encoders' motions beside it (each motion one run: a routine's tape), the stills inside them (a hop's dwell) and no
person: no level, no eye. `identify` returns one JSON-safe document:

- `lean`: the board against the CAD's frame as three turns about the PLATE's axes (x, y: the board's lean; z: its twist), the angle the board's
  normal leans from the plate's, and the base's level (gravity against the encoders' frame). Each turn with its sd.
- `runs`: each run alone (the same fits on one tape), their scatter, and the leave-one-run-out prediction: the mount the other runs give against
  this run's gyro, and the gravity direction the other runs' stills give against this run's stills.
- `pinned`: which turns the data fixes (a turn is pinned when its posterior sd is under the prior's quarter, host/cal/imudyn.py GAIN_TURN_SD) and
  which combinations of the static parameters it does not (the singular directions of the stills' design, named).
- `gate`: whether the whole is fit to store, with the reasons it is not.

Why the gyro gives the mount and the accelerometer does not (measured, 12-12, records sweep6-1207 and imu-1211j/k/l): at rest the board reads
f = k ⊙ Aᵀ Rᵀ v + b. The plate's attitude R varies only a few degrees from level, so the board's lean about a horizontal axis moves f by a vector that
is the same at every attitude: it is exactly a bias on that axis (a lean of 1° is 17 mg). The stills can tell a bias (fixed in the board's frame) from
the base's level (fixed in the base's frame) only as the plate yaws; they cannot tell the lean from the bias at all. The gyro can: it reads the plate's
rotation, whose axes the board's lean turns. So the mount comes from the rates, and the accelerometer's bias and the level are fitted given it (their
sds carry the mount's own: `static.sd_with_mount`). Also not pinned: the bias along gravity against the sensitivity along it (the stills' gravity
vector is one length, so only their sum is seen, `weak`)."""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np
from scipy.spatial.transform import Rotation

from . import imudyn as D

STILL_S = 0.4  # s: a still at least this long (a hop's dwell is 0.8 s, less the smoothing window at both ends)
MIN_STILLS = 8  # the static fit's least (its eight unknowns)
DRAWS = 24  # draws of the mount from its posterior: what its sd does to the level and the bias
SYSTEMATIC_DEG = 0.3  # deg: what the mount moves between records the formal sd does not say (12-12: sweep6-1207, imu-1211j/k/l, each turn's sd 0.25–0.33°)
LEVEL_SYSTEMATIC_DEG = 0.5  # deg: what the level moves between records the formal sd does not say (12-12: sweep6 (0.18, -0.85), 1205g (0.76, -0.80), 1211j/k/l (1.29/1.07/1.80, -0.56/-0.73/-0.33)
# (the level is the encoders' frame against gravity: it carries the cranks' zero state of the day)
GATE_TURN_SD_DEG = 0.5  # deg: a turn the data pins to better than this (the prior's sd is ROT_TOL 5°)
GATE_RUN_SCATTER_DEG = 1.0  # deg: the runs' own mounts agree to this (the largest turn's sd over runs)
GATE_PREDICT_MG = 8.0  # mg: a run's stills predicted from the others' fit to this rms (≈ 0.46°; the in-sample rms of the real records: 1.1–2.6 mg)
GATE_LEAN_DEG = float(
    np.degrees(D.ROT_TOL)
)  # deg: a board further from the CAD's than its prior says is a different board or a wrong frame
AXES = ("x", "y", "z")


def _plate_turns(A_cad: np.ndarray, rv_sensor: np.ndarray) -> np.ndarray:
    """A turn of the board about the CAD board's axes (rad) as the same turn about the plate's axes: the board's frame is A_cad's columns."""
    return A_cad @ np.asarray(rv_sensor, float)


def _plate_sd(A_cad: np.ndarray, sd_sensor: np.ndarray) -> np.ndarray:
    """The sds of `_plate_turns` for independent sensor-axis turns."""
    return np.sqrt((A_cad**2) @ np.asarray(sd_sensor, float) ** 2)


def _rotvec(A_cad: np.ndarray, A: np.ndarray) -> np.ndarray:
    """The board's turn from the CAD's, about the CAD board's own axes (rad): A = A_cad · Rot(rv)."""
    return Rotation.from_matrix(A_cad.T @ A).as_rotvec()


def stills(
    motions: Sequence[D.Motion], t: np.ndarray, f: np.ndarray, tau: float
) -> list[tuple[np.ndarray, np.ndarray]]:
    """Per motion: (attitudes (n, 3, 3), the IMU's mean specific force at each (n, 3)) over its stills."""
    out = []
    for m in motions:
        R, fm = D.hold_means(m, t, f, tau, D.holds(m, least=STILL_S))
        out.append((R, fm))
    return out


def _gyro_rms(m: D.Motion, t: np.ndarray, w: np.ndarray, g: D.GyroFit, A: np.ndarray) -> float:
    """rad/s: the rms of the board's rate against the encoders' through `A` with `g`'s gains and τ, the bias refitted (a mean: the bias is a sensor
    state of the run, not of the mount)."""
    keep = D._inner(m, t, 0.5)
    fw = m.filt(m.w)[keep]
    seen = m.data(t, w, g.tau)[keep]
    e = g.k * (fw @ A) - seen
    return float(np.sqrt(np.mean((e - e.mean(axis=0)) ** 2)))


def static_design(R: np.ndarray, A: np.ndarray, level, k, b, rms: float) -> dict:
    """What the stills can and cannot tell: the singular values of the Jacobian of the readings (g) against the unit of each parameter (level 1°, k 1%,
    b 10 mg). A direction whose singular value is under the fit's rms `rms` (g) has a posterior sd over one unit: not told (`weak`). `weakest` is the
    least-told direction whatever the rms: the combination the stills pin worst, with the sd (in those units) the fit's rms leaves it."""
    p0 = np.concatenate([np.asarray(level, float), np.asarray(k, float), np.asarray(b, float)])
    scale = np.array([np.radians(1.0)] * 2 + [0.01] * 3 + [0.01] * 3)
    names = ["level_x", "level_y", "k_x", "k_y", "k_z", "b_x", "b_y", "b_z"]

    def model(p):
        up = np.einsum("nji,j->ni", R, Rotation.from_rotvec([p[0], p[1], 0.0]).apply(D.EZ))
        return (p[2:5] * (up @ A) + p[5:8]).ravel()

    J = np.empty((3 * len(R), 8))
    for i in range(8):
        h = np.zeros(8)
        h[i] = 1e-6
        J[:, i] = (model(p0 + h) - model(p0 - h)) / 2e-6 * scale[i]
    _, s, vt = np.linalg.svd(J, full_matrices=False)

    def direction(sv, v):
        terms = [f"{v[i]:+.2f} {names[i]}" for i in np.argsort(-np.abs(v)) if abs(v[i]) > 0.3]
        return {"sv_g_per_unit": float(sv), "sd_units": float(rms / max(sv, 1e-12)), "combination": " ".join(terms)}

    weak = [direction(sv, v) for sv, v in zip(s[::-1], vt[::-1], strict=True) if sv < rms]
    return {"sv": s.tolist(), "names": names, "weak": weak, "weakest": direction(s[-1], vt[-1])}


def _runs(ms: list[D.Motion], t: np.ndarray, w: np.ndarray, A_cad: np.ndarray) -> list[dict]:
    """Each run's gyro fit alone and against the mount the other runs give."""
    runs = []
    for i, m in enumerate(ms):
        gi = D.fit_gyro([m], t, w, A_cad)
        others = [x for j, x in enumerate(ms) if j != i]
        go = D.fit_gyro(others, t, w, A_cad) if others else None
        runs.append(
            {
                "i": i,
                "turns_deg": np.degrees(_plate_turns(A_cad, _rotvec(A_cad, gi.A))).tolist(),
                "sd_deg": np.degrees(_plate_sd(A_cad, gi.sd["rot"])).tolist(),
                "left_out_mount_vs_run_deg": None if go is None else float(np.degrees(D.angle(go.A, gi.A))),
                "gyro_rms_dps": float(np.degrees(gi.rms)),
                # this run's rates through the mount the other runs give: the held-out misfit against the one its own mount gives
                "gyro_rms_left_out_dps": None if go is None else float(np.degrees(_gyro_rms(m, t, w, go, go.A))),
                "gyro_rms_own_dps": float(np.degrees(_gyro_rms(m, t, w, gi, gi.A))),
            }
        )
    return runs


def _gyro_doc(g: D.GyroFit) -> dict:
    return {
        "tau_ms": g.tau * 1e3,
        "k": g.k.tolist(),
        "k_sd": np.asarray(g.sd["k"]).tolist(),
        "bias_dps": np.degrees(g.b).tolist(),
        "rms_dps": float(np.degrees(g.rms)),
        "gains_held": bool(g.gains_held),
        "n": g.n,
        "A": g.A.tolist(),
        "turn_sd_sensor_deg": np.degrees(np.asarray(g.sd["rot"], float)).tolist(),
    }


def _lean(turns: np.ndarray, sd_formal: np.ndarray, scatter: np.ndarray, n_runs: int) -> dict:
    sd = np.sqrt(np.degrees(sd_formal) ** 2 + np.nan_to_num(scatter) ** 2 / max(1, n_runs) + SYSTEMATIC_DEG**2)
    return {
        "board_deg": {
            "about_plate_x": float(np.degrees(turns[0])),
            "about_plate_y": float(np.degrees(turns[1])),
            "about_plate_z": float(np.degrees(turns[2])),
        },
        "board_sd_deg": sd.tolist(),
        "board_sd_formal_deg": np.degrees(sd_formal).tolist(),
        "board_scatter_deg": scatter.tolist(),
        "normal_lean_deg": float(np.degrees(np.hypot(turns[0], turns[1]))),
        "total_deg": float(np.degrees(np.linalg.norm(turns))),
        "systematic_deg": SYSTEMATIC_DEG,
    }


def _motion_reasons(rot_sd: np.ndarray, scatter: np.ndarray, n_runs: int, turns: np.ndarray) -> list[str]:
    """Why the gyro side is not fit to store: a turn the motion does not pin, runs that disagree or are one, a board too far from the CAD's."""
    reasons = []
    if not np.all(np.degrees(rot_sd) < GATE_TURN_SD_DEG):
        sd = np.round(np.degrees(rot_sd), 2).tolist()
        reasons.append(
            f"a turn of the mount is not pinned by the motion (sd {sd}° ≥ {GATE_TURN_SD_DEG}°): the runs do not turn the plate about every axis"
        )
    if n_runs < 2:
        reasons.append("one run: no run-to-run check")
    elif float(np.nanmax(scatter)) > GATE_RUN_SCATTER_DEG:
        reasons.append(
            f"the runs' mounts disagree by {np.round(scatter, 2).tolist()}° (sd over runs) > {GATE_RUN_SCATTER_DEG}°"
        )
    total = float(np.degrees(np.linalg.norm(turns)))
    if total > GATE_LEAN_DEG:
        reasons.append(
            f"the board is {total:.1f}° from the CAD's frame (> {GATE_LEAN_DEG:.0f}°, the prior): another board or frame"
        )
    return reasons


TILT_GATE_DEG = 1.0  # deg: a still's tilt (IMU against encoders) past this keeps the level out (prepare motion, real machine: ≤ 0.53°)
HALVES_GATE_DEG = (
    0.5  # deg: the two halves' levels differ past this (the same motion repeats to 0.05° sd, halves within 0.17°)
)


def level_from_stills(R: np.ndarray, f: np.ndarray, A: np.ndarray, k: np.ndarray, split: int | None = None) -> dict:
    """The base's level from stills alone, through the identified mount `A` and sensitivity `k` (both the sensor's: wide motion gave them);
    fitted here: the level (with the cranks' zeros of the day) and the accelerometer's bias (it drifts), told apart by the plate's yaw.
    The halves whose levels must agree: stills `0:split` and `split:` when `split` is given (a motion designed in two halves), else the even
    and odd stills. `why`: what keeps the result out of the store (empty: fit to store)."""
    f = np.asarray(f, float) / k  # (the fit's sensitivity is then about the identified one: its prior is about 1)
    if len(R) < MIN_STILLS:
        return {"stills": len(R), "why": [f"{len(R)} stills (< {MIN_STILLS})"]}
    given = 1e-6  # the sensitivity stays as identified: at these tilts it cannot be told from the bias
    st = D.fit_static(R, f, A, given)
    if split is None:
        halves = [D.fit_static(R[i::2], f[i::2], A, given).level for i in (0, 1)]
    else:
        halves = [
            D.fit_static(R[:split], f[:split], A, given).level,
            D.fit_static(R[split:], f[split:], A, given).level,
        ]
    tilt, gap = float(np.degrees(st.tilt.max())), float(np.degrees(np.abs(halves[0] - halves[1]).max()))
    why = [
        f"{what} {value:.2f}° (> {gate}°)"
        for what, value, gate in (
            ("a still's tilt, IMU against encoders:", tilt, TILT_GATE_DEG),
            ("the two halves' levels differ by", gap, HALVES_GATE_DEG),
        )
        if not value <= gate
    ]
    return {
        "level_deg": np.degrees(st.level).tolist(),
        "level_sd_deg": np.degrees(st.sd["level"]).tolist(),
        "k": (st.k * k).tolist(),
        "bias_g": (st.b * k).tolist(),
        "tilt_max_deg": tilt,
        "halves_deg": gap,
        "stills": len(R),
        "why": why,
    }


def identify(motions: Sequence[D.Motion], t: np.ndarray, w: np.ndarray, f: np.ndarray, A_cad: np.ndarray) -> dict:
    """The document above, from `motions` (one per run, the encoders' poses on a grid), the IMU's mapped times `t`, rates `w` (rad/s) and specific
    forces `f` (g), and the CAD's board frame `A_cad` (the gyro fit's prior)."""
    ms = list(motions)
    A_cad = np.asarray(A_cad, float)
    g = D.fit_gyro(ms, t, w, A_cad)
    runs = _runs(ms, t, w, A_cad)
    per = stills(ms, t, f, g.tau)
    R = np.concatenate([p[0] for p in per]) if per else np.zeros((0, 3, 3))
    fm = np.concatenate([p[1] for p in per]) if per else np.zeros((0, 3))
    rot_sd = np.asarray(g.sd["rot"], float)
    turns = _plate_turns(A_cad, _rotvec(A_cad, g.A))
    scatter = np.std([r["turns_deg"] for r in runs], axis=0, ddof=1) if len(runs) > 1 else np.full(3, np.nan)
    reasons = _motion_reasons(rot_sd, scatter, len(runs), turns)
    doc: dict = {
        "gyro": _gyro_doc(g),
        "runs": runs,
        "stills": int(len(R)),
        "lean": _lean(turns, _plate_sd(A_cad, rot_sd), scatter, len(runs)),
    }
    if len(R) >= MIN_STILLS:
        doc["static"] = _static(per, R, fm, g, A_cad, reasons)
        doc["lean"]["base_level_deg"] = doc["static"]["level_deg"]
        doc["lean"]["base_level_total_deg"] = float(np.linalg.norm(doc["static"]["level_deg"]))
    else:
        reasons.append(f"{len(R)} stills (< {MIN_STILLS}): no accelerometer bias or level")
    kg = np.asarray(g.k, float)
    doc["notes"] = [
        f"gyro sensitivity {AXES[i]}: {kg[i]:.3f}, past the datasheet's ±{D.KG_TOL:.0%}: the sensor's, or the FK's scale on that rate (the encoders' yaw, if it is the plate's normal)"
        for i in range(3)
        if abs(kg[i] - 1.0) > D.KG_TOL
    ]
    doc["gate"] = {"pass": not reasons, "why": reasons}
    return doc


def _static(per, R, fm, g: D.GyroFit, A_cad: np.ndarray, reasons: list) -> dict:
    st = D.fit_static(R, fm, g.A)
    rng = np.random.default_rng(0)
    sd = np.asarray(g.sd["rot"], float)
    draws = []
    for _ in range(DRAWS):  # (the mount's own sd: the level and bias it leaves)
        Ad = g.A @ Rotation.from_rotvec(rng.normal(0.0, sd)).as_matrix()
        s = D.fit_static(R, fm, Ad)
        draws.append(np.concatenate([np.degrees(s.level), s.b * 1e3, s.k]))
    spread = np.std(draws, axis=0)
    formal = np.concatenate([np.degrees(st.sd["level"]), st.sd["b"] * 1e3, st.sd["k"]])
    sd_with = np.sqrt(formal**2 + spread**2)
    out = {
        "level_deg": np.degrees(st.level).tolist(),
        "bias_g": st.b.tolist(),
        "k": st.k.tolist(),
        "rms_mg": float(st.rms * 1e3),
        "tilt_vs_encoders_rms_deg": float(np.degrees(np.sqrt(np.mean(st.tilt**2)))),
        "sd_with_mount": {
            "level_deg": np.sqrt(sd_with[0:2] ** 2 + LEVEL_SYSTEMATIC_DEG**2).tolist(),
            "level_formal_deg": sd_with[0:2].tolist(),
            "bias_mg": sd_with[2:5].tolist(),
            "k": sd_with[5:8].tolist(),
        },
        "design": static_design(R, g.A, st.level, st.k, st.b, st.rms),
        "stills": len(R),
    }
    runs = []
    for i, (Ri, fi) in enumerate(per):
        rest = [p for j, p in enumerate(per) if j != i and len(p[0])]
        if len(Ri) == 0 or not rest or sum(len(p[0]) for p in rest) < MIN_STILLS:
            continue
        so = D.fit_static(np.concatenate([p[0] for p in rest]), np.concatenate([p[1] for p in rest]), g.A)
        up = np.einsum("nji,j->ni", Ri, Rotation.from_rotvec([so.level[0], so.level[1], 0.0]).apply(D.EZ))
        pred = so.k * (up @ g.A) + so.b
        runs.append(float(np.sqrt(np.mean((pred - fi) ** 2)) * 1e3))
    out["left_out_rms_mg"] = runs
    if runs and max(runs) > GATE_PREDICT_MG:
        reasons.append(
            f"a run's stills are predicted from the others' fit to {max(runs):.1f} mg rms (> {GATE_PREDICT_MG} mg)"
        )
    return out


OWN = ("slip", "imu")  # write sources whose zeros the IMU itself derived: they agree with what it measured
DEPENDS = (
    "zero",
    "turns",
    "legmap",
    "sign",
    "geom",
)  # the file's keys the identification was fitted through (its FK reads the cranks' zero, turns, map, sign, the legs' geometry)


def freshness(entries: Sequence, since_s: float | None = None) -> dict:
    """Whether a stored `imu` section still stands: `entries` are the calibration file's history (rev, actor, keys; oldest first). The section is
    stale when a later rev changed a key it was fitted through (`DEPENDS`: the base level carries the cranks' zero state of the day, 12-12), unless
    the IMU itself derived that write (`OWN`). `since_s`
    is the section's age in seconds, if known."""
    last = max((e.rev for e in entries if "imu" in e.keys), default=None)
    later = [
        {"rev": e.rev, "actor": e.actor, "keys": [k for k in e.keys if k in DEPENDS]}
        for e in entries
        if last is not None and e.rev > last and e.source not in OWN and set(e.keys) & set(DEPENDS)
    ]
    return {"fitted_at_rev": last, "stale": bool(later), "changed_after": later, "age_s": since_s}


def summary(section: dict, A_cad: np.ndarray) -> dict:
    """What the page shows of a stored `imu` section: the board's turns about the plate's axes against the CAD's frame (from the stored mount `A`, so a
    section saved before the identification shows it too), the normal's lean, the base's level (from `level_rad`); the sds and the record it rests on
    are the section's `lean` (None for a section saved before it)."""
    A_cad = np.asarray(A_cad, float)
    turns = np.degrees(_plate_turns(A_cad, _rotvec(A_cad, np.asarray(section["A"], float))))
    lean = section.get("lean") or {}
    level = np.degrees(np.asarray(section["level_rad"], float))
    return {
        "board_deg": turns.tolist(),
        "board_sd_deg": lean.get("board_sd_deg"),
        "normal_lean_deg": float(np.hypot(turns[0], turns[1])),
        "total_deg": float(np.linalg.norm(turns)),
        "base_level_deg": level.tolist(),
        "base_level_sd_deg": lean.get("base_level_sd_deg"),
        "runs": lean.get("runs"),
        "source": section.get("source"),
        "at": section.get("at"),
    }


def lines(doc: dict) -> list[str]:
    """The result in words: the lean, what it rests on, what is not pinned, whether it is stored."""
    L = doc["lean"]
    b, sd = L["board_deg"], L["board_sd_deg"]
    out = [
        f"IMU board against the CAD's frame (turns about the plate's axes): x {b['about_plate_x']:+.2f}° ± {sd[0]:.2f}, y {b['about_plate_y']:+.2f}° ± {sd[1]:.2f}, "
        f"z (twist) {b['about_plate_z']:+.2f}° ± {sd[2]:.2f}; normal leans {L['normal_lean_deg']:.2f}°, total {L['total_deg']:.2f}°",
        f"  rests on {len(doc['runs'])} runs, {doc['stills']} stills; runs' scatter {np.round(L['board_scatter_deg'], 2).tolist()}°; "
        f"formal sd {np.round(L['board_sd_formal_deg'], 2).tolist()}°; plus {L['systematic_deg']}° the formal sd does not say (between records)",
    ]
    if "static" in doc:
        s = doc["static"]
        out.append(
            f"base level (gravity against the encoders' frame): {np.round(s['level_deg'], 2).tolist()}° ± {np.round(s['sd_with_mount']['level_deg'], 2).tolist()} "
            f"(formal {np.round(s['sd_with_mount']['level_formal_deg'], 2).tolist()}, plus {LEVEL_SYSTEMATIC_DEG}° between records); "
            f"accelerometer bias {np.round(np.array(s['bias_g']) * 1e3, 1).tolist()} mg ± {np.round(s['sd_with_mount']['bias_mg'], 1).tolist()}; "
            f"stills rms {s['rms_mg']:.2f} mg, left-out runs {np.round(s['left_out_rms_mg'], 2).tolist()} mg"
        )
        wk = s["design"]["weakest"]
        out.append(f"  not pinned by the stills (sd {wk['sd_units']:.1f} units of 1°, 1 %, 10 mg): {wk['combination']}")
    out.extend("  note: " + n for n in doc.get("notes", []))
    out.append("  gate: " + ("pass" if doc["gate"]["pass"] else "FAIL: " + "; ".join(doc["gate"]["why"])))
    return out
