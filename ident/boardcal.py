"""The board calibration from camd's recordings (vision/camd.py): the lens, then the cranks' zero, with nothing trusted.

**What is the reference?** Neither the current pose (the encoders are what is being calibrated) nor the simulation alone (the
camera sits a few mm and tenths of a degree off its CAD place). It is solved, not assumed: at every still pose the encoders
read q and the camera sees the board, and the rig's kinematics (balance/kin.py CrankIK, `rig.json`) ties them through the
unknowns: the cranks' zero error z (6, rad: the plate stands at FK(q + z)), the camera's pose (6) and the board's placement on
the plate (4). 16 numbers from ~20 stills × ~70 corners; in the sim (hidden camera 1.7 mm / 0.6°, z 1.5° rms, 0.1 px) z comes
back to 0.01° (σ 0.008°) at the full CAM_POSES spread and 0.05–0.08° at a quarter of it: small hand-made motions are enough.
What it cannot see: a kinematic model that is wrong (a rod or crank length, a joint off its CAD place) shows as a residual
above the pixel noise (`rms`, the per-still table), not as a wrong z without a trace.

Steps (each prints what it found; `--rig` the build the machine runs, felix's ~/tmp/sp2/z-wt/web/assets/rig.json):
    lens    <rec>                    hand-held views -> <rec>/intrinsics.json (OpenCV; the corners' rms)
    turns   <rec> --intr I           each still read with the camera at its CAD place: the whole turns only (±2–6°)
    selfcal <rec> --intr I           all stills: z, the camera, the board; `lg zero` commands for the legs as they stand now
"""

from __future__ import annotations

import argparse
import json
import math
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from balance.camera import Camera
from balance.kin import CrankIK
from balance.plant import ASSETS
from host.crankrig.crankmap import q_th, th_q  # the one definition of the crank map
from vision.intrinsics import Intrinsics, calibrate, to_model
from vision.target import Target, nominal, placed

from . import boardhome as BH
from .boardfit import STEP as FIT_STEP
from .boardfit import BoardCal, initial_place, lens, pnp_pose
from .extrinsics import moved
from .marker import pixels

# a still: this long (s), every leg within STILL_DEG of its first frame (0.05° of crank ≈ 0.1 mm of plate: the real gate), the
# corners' median shift within STILL_PX (a median: one frame's 0.1–0.2 px noise peaks past 0.5 px over 140 coordinates)
STILL_S, STILL_DEG, STILL_PX = 0.4, 0.05, 1.0
MIN_IDS = 12
STEP = np.r_[FIT_STEP, [1e-5] * 6]


@dataclass
class Still:
    t: tuple[float, float]
    q: np.ndarray  # (6,) rad: the host's crank angle (host/crankrig/crankmap.th_q of legsd's theta)
    ids: np.ndarray
    px: np.ndarray  # (k, 2) raw OpenCV pixels, the median over the still
    frames: int


def load(rec: Path) -> list[dict]:
    return [json.loads(ln) for ln in (Path(rec) / "rows.jsonl").read_text().splitlines() if ln.strip()]


def ticks(files) -> tuple[np.ndarray, np.ndarray]:
    """legsd's run files (~/tmp/sp2/runs/run-*.jsonl) -> (wall s, theta_read deg (n, 6)), every 5 ms tick, in time order."""
    w, th = [], []
    for f in files:
        for ln in Path(f).read_text().splitlines():
            r = json.loads(ln)
            if r.get("kind") == "tick" and r.get("theta_read") is not None:
                w.append(r["wall"])
                th.append(r["theta_read"])
    o = np.argsort(w)
    return np.asarray(w, float)[o], np.asarray(th, float).reshape(-1, 6)[o]


def retime(rows: list[dict], wall: np.ndarray, theta: np.ndarray, gap: float = 0.02) -> list[dict]:
    """Each camd row's theta from the run ticks at its wall time (status.txt's is a 0.1°, 0.2 s snapshot); a row no tick
    brackets within `gap` s loses its theta (between runs: not a still)."""
    out = []
    for r in rows:
        r = {k: v for k, v in r.items() if k != "theta"}
        t = r.get("wall")
        if t is not None and len(wall):
            k = int(np.searchsorted(wall, t))
            if 0 < k < len(wall) and wall[k] - wall[k - 1] <= gap:
                a = (t - wall[k - 1]) / (wall[k] - wall[k - 1])
                r["theta"] = (theta[k - 1] + a * (theta[k] - theta[k - 1])).tolist()
        out.append(r)
    return out


def rows_q(rows: list[dict]) -> list[dict]:
    """Each row's crank angle q (rad): a row carrying legsd's theta (deg) is converted with th_q; one carrying q (the hub) keeps it;
    a row with neither is not a still (stills() skips it)."""
    out = []
    for r in rows:
        if "q" not in r and "theta" in r:
            r = {**r, "q": np.radians([th_q(i, th) for i, th in enumerate(r["theta"])]).tolist()}
        out.append(r)
    return out


def stills(rows: list[dict]) -> list[Still]:
    """Runs of frames (rows_q's q) where every leg stays within STILL_DEG and the corners' median shift within STILL_PX, ≥ STILL_S."""
    out, run = [], []

    def close(run):
        if len(run) < 3 or run[-1]["t"] - run[0]["t"] < STILL_S:
            return
        common = set(run[0]["ids"]).intersection(*[r["ids"] for r in run[1:]])
        ids = np.array(sorted(common), int)
        if len(ids) < MIN_IDS:
            return
        px = np.median([np.array(r["px"])[[r["ids"].index(i) for i in ids]] for r in run], 0)
        out.append(Still((run[0]["t"], run[-1]["t"]), np.mean([r["q"] for r in run], 0), ids, px, len(run)))

    for r in rows:
        if "q" not in r or len(r["ids"]) < MIN_IDS:
            close(run)
            run = []
            continue
        if run:
            a = run[0]
            moved_deg = np.degrees(np.abs(np.subtract(r["q"], a["q"]))).max()
            both = sorted(set(r["ids"]) & set(a["ids"]))
            d = np.array(r["px"])[[r["ids"].index(i) for i in both]] - np.array(a["px"])[[a["ids"].index(i) for i in both]]
            moved_px = float(np.median(np.hypot(*d.T))) if both else np.inf
            if moved_deg > STILL_DEG or moved_px > STILL_PX:
                close(run)
                run = []
        run.append(r)
    close(run)
    return out


def lens_cal(rec: Path, target: Target, through_cover: bool = True, cam: Camera | None = None) -> Intrinsics:
    """From the recording's images; `cam`: hold f and the center at the model's (the board on the plate: calibrate K0)."""
    frames = [cv2.imread(str(p), cv2.IMREAD_GRAYSCALE) for p in sorted(Path(rec).glob("*.png"))]
    pick = np.linspace(0, len(frames) - 1, min(len(frames), 40)).round().astype(int) if frames else []
    K0 = None if cam is None else [[cam.f, 0, (cam.w - 1) / 2], [0, cam.f, (cam.h - 1) / 2], [0, 0, 1]]  # OpenCV: pixel i at i
    return calibrate(target, [frames[i] for i in pick], through_cover, K0=K0)


def first_guess(cam0: Camera, ik: CrankIK, target: Target, st: Still, intr: Intrinsics) -> np.ndarray:
    """The 16 parameters' start from one still: the camera turned about the vertical by the turn the board shows at pose 0,
    the board at its design place, then each leg's whole turns read through that (±2–6°, BH.CAD_TOL): Gauss–Newton only
    fixes what is left. The camera's own turn about its axis is not known (felix, 2026-11-28: the board shows −120°), and
    Gauss–Newton does not walk that far. The board takes none of it: it is located on the seats (vision/backing.py), and
    the platform is 3-fold symmetric, so the camera and the board both turned 120° explain the views as well with the legs'
    zeros moved round by two (plate1: the fit went there, board yaw 241°, from a start with the turn in the board)."""
    p = np.zeros(16)
    px = to_model(intr, st.px, cam0)
    cam1, base = lens(cam0, target, intr.through_cover), nominal(target, cam0.plate_top, cam0.plate_t)
    yaw = initial_place(cam1, base, np.zeros(6), st.ids, px)[2]
    fits = []
    for s in (1.0, -1.0):  # the camera turned by ± the board's seen turn: the one that puts this still (pose 0) at yaw ≈ 0
        cad = BoardCal(np.r_[0, 0, 0, 0, 0, s * yaw, 0, 0, 0, 0], np.zeros(10), 0.0, 0, target, intr.through_cover)
        fits.append((abs(BH.plate_pose(cad, cam0, st.ids, px)[0][5]), s))  # both fit alike (the pose's yaw is free)
    p[5] = min(fits)[1] * yaw
    cad = BoardCal(p[:10].copy(), np.zeros(10), 0.0, 0, target, intr.through_cover)
    pose0, _, _ = BH.plate_pose(cad, cam0, st.ids, px)
    p[10:] = [r.turns * BH.TURN for r in BH.legs(ik, pose0, st.q, tol=BH.CAD_TOL)]
    return p


def selfcal(cam0: Camera, ik: CrankIK, target: Target, sts: list[Still], intr: Intrinsics, iters: int = 12):
    """(params (16: camera 6, placement 4, z 6 rad), their covariance at the residual's rms, rms px, per-still rms px)."""
    cam1, base = lens(cam0, target, intr.through_cover), nominal(target, cam0.plate_top, cam0.plate_t)
    obs = [(s.q, s.ids, to_model(intr, s.px, cam0)) for s in sts]
    p = first_guess(cam0, ik, target, sts[0], intr)
    L0, c0 = placed(base, p[6:10]), moved(cam1, [*p[:6], 0.0])
    guess = [pnp_pose(c0, L0[ids], px) for _, ids, px in obs]  # each still's FK starts from what the camera sees
    y = np.concatenate([px.ravel() for _, _, px in obs])

    def f(p):
        c, L = moved(cam1, [*p[:6], 0.0]), placed(base, p[6:10])
        return np.concatenate([pixels(ik.forward(q + p[10:], guess=g, chord=False), c, L[ids]).ravel()
                               for (q, ids, _), g in zip(obs, guess)])

    J = np.zeros((len(y), 16))
    for _ in range(iters):
        r0 = f(p)
        J = np.stack([(f(p + h * e) - r0) / h for e, h in zip(np.eye(16), STEP)], 1)
        step = np.linalg.lstsq(J, y - r0, rcond=None)[0]
        p = p + step
        if np.abs(step / STEP).max() < 1e-2:
            break
    r = y - f(p)
    rms = float(np.sqrt(np.mean(r ** 2)))
    sizes = np.cumsum([0] + [2 * len(ids) for _, ids, _ in obs])
    per = [float(np.sqrt(np.mean(r[a:b] ** 2))) for a, b in zip(sizes[:-1], sizes[1:])]
    return p, np.linalg.inv(J.T @ J) * max(rms, 0.05) ** 2, rms, per


def zero_commands(z_deg: np.ndarray, theta_now: np.ndarray) -> list[str]:
    """`lg zero` for each leg as it stands now: the theta it truly is (z: true − read, host degrees; legsd's sign per leg)."""
    sign = np.array([-1.0 if i % 2 == 0 else 1.0 for i in range(6)])  # d theta / d q (th_q)
    return [f"lg zero {i} {theta_now[i] + sign[i] * z_deg[i]:.3f}" for i in range(6)]


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    ap.add_argument("step", choices=("lens", "turns", "selfcal"))
    ap.add_argument("rec", type=Path, help="a camd recording directory")
    ap.add_argument("--intr", type=Path, help="intrinsics.json (from `lens`)")
    ap.add_argument("--rig", type=Path, default=ASSETS / "rig.json")
    ap.add_argument("--square", type=float, default=Target.square)
    ap.add_argument("--runs", type=Path, nargs="*", default=[], help="legsd run files: the legs' theta at each frame's time")
    ap.add_argument("--fix-f", action="store_true", help="lens: f and the center at the model's (the board on the plate)")
    a = ap.parse_args()
    target = Target(square=a.square)
    if a.step == "lens":
        intr = lens_cal(a.rec, target, cam=Camera(json.loads(a.rig.read_text())) if a.fix_f else None)
        intr.save(a.rec / "intrinsics.json")
        print(f"{a.rec}/intrinsics.json: {intr.views} views, rms {intr.rms:.3f} px, K diag {np.diag(intr.K)[:2].round(1)}")
        return
    rig = json.loads(a.rig.read_text())
    cam0, ik = Camera(rig), CrankIK(rig)
    if not a.intr:
        ap.error("--intr: the lens first (`lens`)")
    intr = Intrinsics.load(a.intr)
    rows = load(a.rec)
    if a.runs:
        rows = retime(rows, *ticks(a.runs))
    sts = stills(rows_q(rows))
    print(f"{len(sts)} stills ({sum(s.frames for s in sts)} frames) in {a.rec}")
    if a.step == "turns":
        cad = BoardCal(first_guess(cam0, ik, target, sts[0], intr)[:10], np.zeros(10), 0.0, 0, target, intr.through_cover)
        for s in sts:
            pose, _, rms = BH.plate_pose(cad, cam0, s.ids, to_model(intr, s.px, cam0))
            print(BH.report(BH.legs(ik, pose, s.q, tol=BH.CAD_TOL), pose, rms))
        return
    p, cov, rms, per = selfcal(cam0, ik, target, sts, intr)
    z, sd = np.degrees(p[10:]), np.degrees(np.sqrt(np.diag(cov)[10:]))
    print(f"rms {rms:.3f} px (per still {np.round(per, 2).tolist()})\ncamera eye {p[:3].round(2)} mm, turn {p[3:6].round(3)} deg; "
          f"board {p[6:8].round(2)} mm, yaw {p[8]:.3f} deg, scale {p[9]:+.5f}")
    for i in range(6):
        print(f"leg {i}: zero error {z[i]:+.3f} ± {sd[i]:.3f} deg ({round(math.radians(z[i]) / BH.TURN):+d} turns)")
    cal = BoardCal(p[:10], np.sqrt(np.diag(cov)[:10]), rms, len(sts), target, intr.through_cover)
    cal.save(a.rec / "boardcal.json")
    (a.rec / "zero.json").write_text(json.dumps({"z_deg": z.tolist(), "sd_deg": sd.tolist(), "rms_px": rms}, indent=1))
    print("for the legs as they stand at the last still (do not move them before):\n  " + "\n  ".join(zero_commands(z, np.array([q_th(i, math.degrees(q)) for i, q in enumerate(sts[-1].q)]))))


if __name__ == "__main__":
    main()
