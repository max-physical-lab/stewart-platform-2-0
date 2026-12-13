"""#434 error-model Monte Carlo for host/calrun/imuturn.py's probe gate (analysis only; no repo change).

Truth machine: nominal rig with leg geometry deviations drawn from kin/mech SD (× scale). The host model is the nominal rig.
For a pose and a gravity-ambiguous three-leg mislabel (whole turns ±1), the probes' gravity changes are read from the truth machine
(IMU noise, step made k of the step asked) and scored exactly as choose_probed does. Records per trial: the truth's combined misfit,
the best wrong choice's, whether the gate would pick the truth; then grid the gate (D_OK, D_APART) by wrong-accepts.
The poses per draw: the fixed poses (home = the test's zero pose; REAL 12-05's; REAL's rest pose from rest_last_pose.json) and n_poses
random rest-region poses. The sweep block grids D_APART at D_OK 0.30 over all poses and over the fixed ones.
Usage: uv run python -I probe_mc.py <repo> <seed> <n_poses> <n_draws> <scales,comma>
"""

import itertools
import json
import math
import sys
from pathlib import Path

import numpy as np

REPO = Path(sys.argv[1])
sys.path.insert(0, str(REPO))

import kin.mech as MK
from core.rig import rig_of
from host.base.refused import Refused
from host.calrun import imuturn as T
from host.sense import imumount as IM
from kin.crank import CrankIK

seed, n_poses, n_draws = int(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4])
scales = [float(s) for s in sys.argv[5].split(",")]
rng = np.random.default_rng(seed)
rig = rig_of()
ik_nom = CrankIK(rig)
axes = IM.sensor_axes(rig)
NOISE = math.radians(0.02)  # the IMU's per-component noise of one reading (100 samples' mean, #340)
SD_ALL = np.tile(MK.SD, 6).reshape(6, MK.NL)
SD_ALL[:, MK.NAMES.index("z")] = 0.0  # z is the camera's, not the machine's (kin/mech: no z in the geometry fit)
REST_Q = np.array(json.loads((REPO / "bench" / "results" / "2026-12-13-imu434" / "rest_last_pose.json").read_text())["q_rad"])
FIXED = {"home": np.zeros(6), "real-1205": np.array([-0.21, -0.29, 31.98, 3.46, 0.10, 0.0]), "real-rest": ik_nom.forward(REST_Q)}
SWEEP = [0.20, 0.22, 0.25, 0.28, 0.30]  # D_APART at D_OK 0.30


def vert(ik, q):
    return T.vertical(ik, q, axes)


def draw_pose():
    return np.array([rng.uniform(-3, 3), rng.uniform(-3, 3), rng.uniform(28, 36), rng.uniform(-5, 5), rng.uniform(-5, 5), rng.uniform(-2, 2)])


def _probe_changes(ik_t, theta, probes):
    """The noisy gravity change each probe reads on the truth machine, or None when the truth cannot take a probe's path."""
    df = []
    for leg, d in probes:
        k = rng.uniform(0.9, 1.0)  # the step made k of the step asked (backlash, the drive's own error)
        a = theta.copy()
        a[leg] += d * math.radians(T.TAKEUP_DEG)
        b = a.copy()
        b[leg] += d * math.radians(T.PROBE_DEG) * k
        try:
            dv = vert(ik_t, b) - vert(ik_t, a)
        except ValueError:
            return None
        df.append(dv + rng.normal(0, NOISE, 3) - rng.normal(0, NOISE, 3))
    return df


def _rank(q_host, legs, cands, probes, df):
    """Each candidate turn set scored by its combined misfit to the probe readings, best first: [(misfit deg, ks)]."""
    tab = []
    for ks_c in cands:
        qq = T.turned(q_host, legs, ks_c)
        e2 = sum(T._misfit(T.change(ik_nom, qq, leg, d, axes), fm) for (leg, d), fm in zip(probes, df, strict=True))
        tab.append((math.degrees(math.sqrt(e2)), tuple(ks_c)))
    tab.sort()
    return tab


def trial(ik_t, pose, legs, ks):
    """One mislabel on one truth machine at one pose: (truth err, wrong best err, truth picked, best, next) or a reason string."""
    try:
        theta = ik_t.solve(pose)
    except ValueError:
        return "no-close"
    q_host = T.turned(theta, legs, [-k for k in ks])  # the reads the host holds: the truth less the mislabel's turns
    f = vert(ik_t, theta) + rng.normal(0, NOISE, 3)
    f = f / np.linalg.norm(f)
    table = T.fits(ik_nom, q_host, legs, axes, f)
    if not table:
        return "no-close-host"
    if table[0][0] > T.OK_DEG:
        return "gravity-refused"
    cands = T.candidates(table)
    if len(cands) == 1:
        return "gravity-alone"
    try:
        probes = T.plan(ik_nom, q_host, legs, cands, axes)
    except Refused:
        return "plan-refused"
    df = _probe_changes(ik_t, theta, probes)
    if df is None:
        return "truth-path"
    tab = _rank(q_host, legs, cands, probes, df)
    truth_key = tuple(ks)
    truth_err = next((a for a, c in tab if c == truth_key), None)
    wrong = [a for a, c in tab if c != truth_key]
    return (truth_err, min(wrong) if wrong else math.inf, tab[0][1] == truth_key, tab[0][0], tab[1][0] if len(tab) > 1 else math.inf)


def grid_pass(best, nxt, best_truth, dok, dap):
    ok = (best <= dok) & (nxt >= dap)
    return int(np.count_nonzero(ok & ~best_truth)), int(np.count_nonzero(ok & best_truth))


combos = [(list(l), ks) for l in itertools.combinations(range(6), 3) for ks in itertools.product((-1, 1), repeat=3)]
out = {}
for scale in scales:
    rows, why = [], {}
    for _ in range(n_draws):
        dev = rng.normal(0, 1.0, (6, MK.NL)) * SD_ALL * scale
        ik_t = MK.identified(ik_nom, {"legs": dev.ravel(), "lash": None})
        poses = [(name, p) for name, p in FIXED.items()] + [("random", draw_pose()) for _ in range(n_poses)]
        for tag, pose in poses:
            for idx in rng.choice(len(combos), size=3, replace=False):
                legs, ks = combos[idx]
                r = trial(ik_t, pose, legs, ks)
                if isinstance(r, str):
                    why[r] = why.get(r, 0) + 1
                else:
                    rows.append((*r, tag))
    te = np.array([r[0] for r in rows if r[0] is not None], float)
    wr = np.array([r[1] for r in rows], float)
    best_truth = np.array([r[2] for r in rows])
    best = np.array([r[3] for r in rows], float)
    nxt = np.array([r[4] for r in rows], float)
    tag = np.array([r[5] for r in rows])
    pct = lambda a, q: round(float(np.percentile(a, q)), 3) if a.size else None
    out[scale] = {
        "n": len(rows),
        "n_fixed": {name: int(np.count_nonzero(tag == name)) for name in FIXED},
        "why": why,
        "truth_err_pct": {q: pct(te, q) for q in (50, 90, 99, 99.9)},
        "truth_err_max": round(float(te.max()), 3) if te.size else None,
        "wrong_min_pct": {q: pct(wr[np.isfinite(wr)], q) for q in (0.1, 1, 10, 50)},
        "truth_is_best": round(float(best_truth.mean()), 4) if rows else None,
    }
    fixed_mask = tag != "random"
    sweep = {}
    for dap in SWEEP:
        w, t = grid_pass(best, nxt, best_truth, 0.30, dap)
        wf, tf = grid_pass(best[fixed_mask], nxt[fixed_mask], best_truth[fixed_mask], 0.30, dap)
        sweep[f"0.30/{dap:.2f}"] = {"wrong_pass": w, "truth_pass": t, "fixed_wrong_pass": wf, "fixed_truth_pass": tf}
    out[scale]["sweep"] = sweep
    fixed = {}
    for dok, dap in [(0.17, 0.20), (0.25, 0.25), (0.30, 0.20), (0.30, 0.25), (0.30, 0.30), (0.30, 0.35), (0.35, 0.20), (0.35, 0.35)]:
        w, t = grid_pass(best, nxt, best_truth, dok, dap)
        fixed[f"{dok}/{dap}"] = {"truth_pass": t, "wrong_pass": w}
    out[scale]["pairs"] = fixed
    out[scale]["n_truth_best"] = int(np.count_nonzero(best_truth))
    print(json.dumps({scale: out[scale]}, default=str), flush=True)
