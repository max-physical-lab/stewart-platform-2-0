"""Board-model baseline fit: `skipwatch baseline` fits the camera's pose (6), the board's placement (4) and each leg's effective rod
length (6) from camd's recordings, with the cranks at their calibration, and writes the result to the store's board.model.

A length, not a zero, takes up the geometry's error: on felix's two recordings (2026-11-28, 38 stills) zeros alone left 0.78 px, lengths
0.65 px. The skip judge that read single stills against this baseline is retired (phase 3); the fit moves to the vision calibration side.

    uv run python -m host.calrun.skipwatch baseline <rec dir>... [--calib STORE] [--rig R] [--square MM]   each dir: rows.jsonl, intrinsics JSON, runs/
"""

from __future__ import annotations

import argparse
import copy
import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np

from hw.camera import Camera
from kin.crank import CrankIK
from core.gaussnewton import gauss_newton
from core.rig import rig_bytes
from vision.intrinsics import Intrinsics, to_model
from vision.plate import plate_target
from vision.target import PAPER_BOARD, Target, nominal, placed

from host.calrun import boardcal as BC
from host.sense.geometry import lens, pnp_pose
from host.sense.geometry import moved
from host.sense.marker import BOARD, pixels
from host.cal.calstore import CalStore, Conflict
from host.tapes import tapename

ROD_STEP = 1e-3  # mm


@dataclass
class Baseline:
    cam: list[float]  # boardfit's camera offset (eye mm, turn deg): `moved`
    board: list[float]  # the board on the plate: x, y mm, yaw deg, scale − 1
    rod_mm: list[float]  # each leg's rod length − the rig's
    intr: dict  # the lens (Intrinsics.to_json) frames are read through
    rms_px: float
    stills: int
    target: dict = field(
        default_factory=lambda: asdict(PAPER_BOARD)
    )  # the board the fit assumed (a file without it: the paper board)


def with_rods(ik: CrankIK, d_mm) -> CrankIK:
    """A copy of `ik` whose legs' rods are d_mm longer (the numba kernels read the rods from `_K`)."""
    out = copy.copy(ik)
    out.rod = ik.rod + np.asarray(d_mm, float)
    out._K = np.ascontiguousarray(np.column_stack([out.upper, out.pivot, out.e1, out.e2, out.c, out.rod]))
    return out


def fit_baseline(
    rig: dict,
    recs: list[tuple[list[BC.Still], Intrinsics]],
    target: Target | None = None,
    iters: int = 15,
    report=lambda s, f: None,
) -> Baseline:
    """Pooled fit: camera 6 + board 4 + rods 6, the cranks at their calibration (the recordings' q); started from selfcal. `report(stage, f)`:
    the fraction of the iteration budget used (1.0 when the loop is over)."""
    target = target or BOARD
    cam0, ik, t = Camera(rig), CrankIK(rig), target
    p0 = BC.selfcal(cam0, ik, t, recs[0][0], recs[0][1])[0]
    cam1 = lens(cam0, t, recs[0][1].through_cover)
    base = nominal(t, cam0.plate_top, cam0.plate_t)
    obs = [(s.q, s.ids, to_model(intr, s.px, cam0)) for sts, intr in recs for s in sts]
    c0, L0 = moved(cam1, [*p0[:6], 0.0]), placed(base, p0[6:10])
    guess = [pnp_pose(c0, L0[ids], px) for _, ids, px in obs]
    y = np.concatenate([px.ravel() for _, _, px in obs])
    step = np.r_[BC.STEP[:10], [ROD_STEP] * 6]
    p = np.r_[p0[:10], np.zeros(6)]

    def f(p):
        k, c, L = with_rods(ik, p[10:]), moved(cam1, [*p[:6], 0.0]), placed(base, p[6:10])
        return np.concatenate(
            [pixels(k.forward(q, guess=g), c, L[ids]).ravel() for (q, ids, _), g in zip(obs, guess, strict=True)]
        )

    p = gauss_newton(f, y, p, step, iters, on_step=lambda k, _: report("baseline", (k + 1) / iters))[0]
    report("baseline", 1.0)
    rms = float(np.sqrt(np.mean((y - f(p)) ** 2)))
    return Baseline(
        p[:6].tolist(), p[6:10].tolist(), p[10:].tolist(), recs[-1][1].to_json(), rms, len(obs), asdict(target)
    )


def recording(d: Path) -> list[BC.Still]:
    """A camd recording's stills: <d>/rows.jsonl, with the run files (<d>/runs/run-*, tapename.run_files) when there are any. The lens is the
    calibration store's, not the recording's."""
    rows = BC.load(d)
    runs = tapename.run_files(d / "runs")
    if runs:
        rows = BC.retime(rows, *BC.ticks(runs))
    return [s for s in BC.stills(BC.rows_q(rows)) if s.frames >= 8]


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    sub = ap.add_subparsers(dest="step", required=True)
    b = sub.add_parser("baseline")
    b.add_argument("recs", type=Path, nargs="+")
    b.add_argument(
        "--calib", type=Path, default=None, help="the calibration store (default: the host's calibration file)"
    )
    b.add_argument("--rig", type=Path, default=None, help="a rig.json (default: the served rig)")
    b.add_argument(
        "--square", type=float, default=BOARD.square, help="mm: the printed square (the board the fit assumes)"
    )
    a = ap.parse_args()
    rig_raw = rig_bytes(a.rig)
    rig = json.loads(rig_raw)
    if a.step == "baseline":
        import hashlib
        import time

        from host.cal import boardstore as BS  # lazy: defers cv2

        store = CalStore(a.calib)
        doc = store.read()
        try:
            intr = BS.lens_of(doc)
        except ValueError as e:
            raise SystemExit(f"skipwatch: {e}") from None
        basis = BS.basis_of(doc)
        bl = fit_baseline(
            rig,
            [(recording(d), intr) for d in a.recs],
            BC.checked_board(plate_target(a.square), a.recs),
            report=BC.progress,
        )
        now = time.strftime("%Y-%m-%dT%H:%M:%S")
        model = {
            "cam": bl.cam,
            "board": bl.board,
            "rod_mm": bl.rod_mm,
            "rms_px": bl.rms_px,
            "stills": bl.stills,
            "recs": [d.name for d in a.recs],
            "lens_sha": BS.lens_sha(intr),
            "rig_sha": hashlib.sha256(rig_raw).hexdigest(),
            "basis": basis,
            "target": bl.target,
            "twin_suspect": BS.twin_suspect(bl.board[2]),
            "stale": None,
            "at": now,
        }
        try:
            store.update(
                BS.ACTOR["model"],
                f"baseline over {len(a.recs)} recording(s)",
                lambda d: BS.set_model(d, model, {"status": "done", "at": now, "recs": model["recs"]}),
                expect_rev=basis["rev"],
            )
        except Conflict as e:
            hint = (
                f"the calibration changed since it was read (rev {basis['rev']}): run baseline again; "
                if e.kind == "rev"
                else ""
            )
            raise SystemExit(f"skipwatch: {hint}{e}") from None
        print(
            f"{store.path} rev {store.rev()}: board.model from {bl.stills} stills, rms {bl.rms_px:.3f} px, rods {np.round(bl.rod_mm, 2).tolist()} mm, twin_suspect {model['twin_suspect']}"
        )
        return


if __name__ == "__main__":
    main()
