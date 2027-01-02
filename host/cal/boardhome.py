"""Re-home from one frame: the plate's true pose from the board, and from it what each crank truly is, with the machine still.

Computes what the judge does not: the absolute crank angles of one frame (plate pose, closed-form IK) with their σ from the covariance.

The plate's pose is the board's (host/cal/boardfit.py: the camera's pose and the board's placement), fitted through the rig's
refracting model (`marker.pose_from_pixels`, started from a PnP that needs no guess: a collapsed platform stands anywhere).
The crank angle of each leg is then its own closed-form IK (kin/crank.py CrankIK): one leg's error does not leak into
another's, and nothing has to move. What `host/calrun/rezero.py` takes as `truth` (crank rad, 0 at pose 0).

**Two branches.** A pose closes each leg on two crank angles (the crank either side of its rod); the camera cannot tell which.
A leg is on its pose-0 branch unless it was folded past its toggle (a collapse), so that one is taken unless the reading says
otherwise. The encoder reads the fraction of a 22.5° turn (the motor's turn through the 1:16 belt) right whatever the whole
turns, so on the true branch `frac` ≈ 0 (within FRAC_OK) unless the belt or gearbox moved the crank against the motor:
- pose-0 branch within FRAC_OK: taken (`ambiguous` if the other is too: confirm by eye that the leg is not folded);
- else the other within FRAC_OK while the pose-0 one is not: taken, `folded` (a coarse read, `COARSE`, needs more, see below);
- else neither: pose-0 branch, `slipped` (the crank moved against its motor: the calibration's fraction is void too, and
  `truth` is still the angle to set). Not "the smaller fraction": a 3.7° slip on the pose-0 branch would lose to a 1.8°
  coincidence on the other (88° wrong; tests/test_ident_board.py).
`tol` replaces FRAC_OK for a coarse read: the camera at its CAD place, before any reference (2–6° in the sim), takes
`CAD_TOL`; then a fold needs the pose-0 miss > FOLD_K × CAD_TOL (21°, past half a turn), so a 3° read error is not taken for one (it was: 157° wrong).

Precision: the pose's covariance through the IK's Jacobian (`sd`, rad). The whole turn needs |error| < 11.25°; the fraction is
as good as the camera's and the board's fit (boardfit's report, ×√2 for a board taken off and put back on its pins).
"""

from __future__ import annotations

import argparse
import json
import math
from dataclasses import asdict, dataclass
from pathlib import Path

import cv2
import numpy as np

from hw.camera import Camera
from kin.crank import CrankIK
from core.rig import rig_bytes
from host.link.calmodel import TURN  # one crank turn of the motor (host/link/calmodel.py has the one definition)
from vision.intrinsics import Intrinsics, to_model
from vision.target import Target, detect

from host.cal.boardfit import BoardCal
from host.sense.geometry import pnp_pose
from host.sense.marker import need_ids, pixels, pose_from_pixels
from host.cal.calstore import CalStore

FRAC_OK = math.radians(
    1.0
)  # a branch within this of a whole turn from the reading explains it: the calibrated fraction
# (~0.1–0.5°, by eye or §2) plus this read's own (≤ 0.25°); the other branch lands inside it by chance ~9 % of the time
FOLD_K = 3.0  # a coarse read takes a fold only when the pose-0 branch misses by this many tolerances
CAD_TOL = math.radians(
    7.0
)  # the read of a camera still at its CAD place (2–6.4° over 8 hidden offsets): whole turns only
COARSE = {"tol": CAD_TOL, "fold_past": FOLD_K * CAD_TOL}  # legs(ik, pose, q, **COARSE): the CAD-place read (boardcal)
MIN_CORNERS = 12


@dataclass
class LegRead:
    leg: int
    truth: float  # rad: the crank's true angle (host q frame, 0 at pose 0)
    q: float  # rad: what the machine reads
    turns: int  # whole 22.5° turns the reading is off (truth − q ≈ turns·TURN + frac)
    frac: float  # rad: what is left
    sd: float  # rad: 1σ of truth from the pose
    branch: int
    folded: bool  # on the branch it does not have at pose 0 (past its toggle)
    ambiguous: bool  # both branches explain the reading
    slipped: bool  # neither does: the crank moved against its motor
    other: float  # rad: the other branch's angle (NaN: does not close)


def plate_pose(
    cal: BoardCal, cam0: Camera, ids, px, sd_px: float = 0.3, min_corners: int = MIN_CORNERS
) -> tuple[np.ndarray, np.ndarray, float]:
    """(pose mm/deg, its covariance, rms px) of the plate from the corners `ids` seen at ideal pixels px. `cal` may be the stickers' (host/cal/stickerfit.py
    `sticker_cal`: two markers, 8 corners, are enough for a pose; the board wants a dozen)."""
    if len(ids) < min_corners:
        raise ValueError(f"{len(ids)} corners seen: ≥ {min_corners} are needed (is the board on, lit, in view?)")
    cam, every = cal.camera(cam0), cal.local(cam0)
    need_ids(ids, len(every))
    local = every[ids]
    pose, _ = pose_from_pixels(px, cam, local, pnp_pose(cam, local, px), sd_px, iters=10)
    rms = float(np.sqrt(np.mean((pixels(pose, cam, local) - px) ** 2)))
    _, cov = pose_from_pixels(px, cam, local, pose, max(sd_px, rms), iters=1)
    return pose, cov, rms


def legs(ik: CrankIK, pose, q, cov=None, tol: float = FRAC_OK, fold_past: float | None = None) -> list[LegRead]:
    """Each leg's true crank angle at `pose`, against its reading q (rad, 6); `tol` (rad) what this read's error may be;
    `fold_past` (rad) the pose-0 miss beyond which the other branch is taken (default: `tol`, so a fine read folds on any miss)."""
    pose, q = np.asarray(pose, float), np.asarray(q, float)
    fold_past = tol if fold_past is None else fold_past
    cand = np.stack(
        [ik.reach(pose, branch=np.full(ik.n, b))[0] for b in (0, 1)]
    )  # (2, n), NaN where a leg cannot close
    out = []
    for i in range(ik.n):
        err = cand[:, i] - q[i]
        k = np.round(err / TURN)
        frac = np.where(np.isfinite(err), err - k * TURN, np.inf)
        if not np.isfinite(frac).any():
            raise ValueError(f"leg {i}: the pose {pose.round(2).tolist()} does not close it on either branch")
        b0 = int(ik.branch[i])
        ok0, ok1 = bool(abs(frac[b0]) < tol), bool(abs(frac[1 - b0]) < tol)
        fold = ok1 and abs(frac[b0]) > fold_past
        b = 1 - b0 if fold or not np.isfinite(cand[b0, i]) else b0
        sd = math.nan
        if cov is not None:
            sel = np.array(ik.branch)
            sel[i] = b
            J = ik.jacobian(pose, sel)[i]
            sd = float(np.sqrt(J @ cov @ J))
        out.append(
            LegRead(
                i,
                float(cand[b, i]),
                float(q[i]),
                int(k[b]),
                float(frac[b]),
                sd,
                b,
                b != b0,
                ok0 and ok1,
                not ok0 and b == b0,
                float(cand[1 - b, i]),
            )
        )
    return out


def report(reads: list[LegRead], pose, rms: float) -> str:
    lines = [
        f"plate pose {np.round(pose, 2).tolist()} (mm, deg), fit rms {rms:.2f} px",
        "leg   truth°     read°   turns  frac°    ±°   branch",
    ]
    for r in reads:
        flag = (
            (" folded" if r.folded else "") + (" AMBIGUOUS" if r.ambiguous else "") + (" SLIPPED" if r.slipped else "")
        )
        lines.append(
            f"{r.leg:3d} {math.degrees(r.truth):8.2f} {math.degrees(r.q):9.2f} {r.turns:+5d} {math.degrees(r.frac):+6.2f} {math.degrees(r.sd):5.2f}   {r.branch}{flag}"
        )
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser(
        description="Read each crank's true angle from one frame of the board (host/cal/boardhome.py)."
    )
    ap.add_argument("image", help="a still frame of the board (the machine at rest)")
    ap.add_argument(
        "--calib",
        type=Path,
        default=None,
        help="the calibration store (default: the host's): board.selfcal and the lens",
    )
    ap.add_argument("--rig", type=Path, default=None, help="a rig.json (default: the served rig)")
    ap.add_argument(
        "--cal",
        type=Path,
        default=None,
        help="offline: a BoardCal json (boardfit's to_json) instead of the store's board",
    )
    ap.add_argument(
        "--intrinsics",
        type=Path,
        default=None,
        help="offline: a lens json (Intrinsics.to_json) instead of the store's lens",
    )
    ap.add_argument("--q", required=True, help="the six crank readings, deg, comma separated")
    a = ap.parse_args()
    rig = json.loads(rig_bytes(a.rig))
    cam0, ik = Camera(rig), CrankIK(rig)
    if a.cal or a.intrinsics:
        if not (a.cal and a.intrinsics):
            ap.error("--cal and --intrinsics go together (offline), or neither (the store)")
        cal, intr = (
            BoardCal.from_json(json.loads(a.cal.read_text())),
            Intrinsics.from_json(json.loads(a.intrinsics.read_text())),
        )
    else:
        from . import boardstore as BS  # lazy: defers cv2

        doc = CalStore(a.calib).read()
        sc = doc.get("board", {}).get("selfcal")
        if not isinstance(sc, dict):
            raise SystemExit(
                "boardhome: no board.selfcal in the calibration store: run `boardcal selfcal <recs>` first"
            )
        try:
            intr = BS.lens_of(doc)
        except ValueError as e:
            raise SystemExit(f"boardhome: {e}") from None
        tg = dict(doc["board"]["target"])
        tg["squares"] = tuple(tg["squares"])
        cal = BoardCal(
            np.array([sc["params"][k] for k in BS.PARAMS]),
            np.array([sc["sd"][k] for k in BS.PARAMS]),
            float(sc["rms_px"]),
            int(sc["stills"]),
            Target(**tg),
            intr.through_cover,
        )
    gray = cv2.imread(a.image, cv2.IMREAD_GRAYSCALE)
    if gray is None:
        raise SystemExit(f"cannot read {a.image}")
    ids, px = detect(cal.target, gray)
    pose, cov, rms = plate_pose(cal, cam0, ids, to_model(intr, px, cam0))
    reads = legs(ik, pose, np.radians([float(v) for v in a.q.split(",")]), cov)
    print(report(reads, pose, rms))
    print(json.dumps({"truth_rad": [r.truth for r in reads], "reads": [asdict(r) for r in reads]}))


if __name__ == "__main__":
    main()
