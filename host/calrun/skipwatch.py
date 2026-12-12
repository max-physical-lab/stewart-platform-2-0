"""Skip watch: one still frame of the board says how far each crank has moved against its motor since the baseline.

The motor's encoder sits before the belts (two GT2 stages 20T -> 80T, docs/mechanics.md §1). A belt that jumps a tooth turns the
crank against the motor by a whole tooth: 1.125° of crank on stage 1 (a tooth of the 80T intermediate pulley, through 1:4),
4.5° on stage 2 (the 80T crank pulley); a crank slipping on its shaft by any amount. The encoders cannot see it; the camera can.

**The baseline** (once, from camd's recordings: `skipwatch baseline`) fixes everything but the cranks: the camera's pose (6), the
board's placement (4) and each leg's effective rod length (6), with the cranks' zeros held at the legs' calibration. A length,
not a zero, takes up the geometry's error: on felix's two recordings (2026-11-28, 38 stills) zeros alone left 0.78 px, lengths
0.65 px (both together cannot be told apart near pose 0), and it is what a still is then judged against. After that a single
still gives six numbers (the plate's pose) for six unknowns (each crank's error), so one frame checks every leg: on those
recordings one still's error was 0.11–0.16° sd per leg, 0.53° worst. LIMIT 0.6° flags a stage-1 tooth (1.125°) with margin (host/cal/skiprule.py: the verdicts, and the monitor that checks landings:
host/calrun/skipmonitor.py, in the served machine).

    uv run python -m host.calrun.skipwatch baseline <rec dir>... --out B.json [--rig R]   each dir: rows.jsonl, intrinsics JSON, runs/
"""

from __future__ import annotations

import argparse
import copy
import glob
import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np

from hw.camera import Camera
from kin.crank import CrankIK
from core.rig import rig_bytes
from vision.intrinsics import Intrinsics, to_model
from vision.plate import plate_target
from vision.target import PAPER_BOARD, Target, nominal, placed

from host.calrun import boardcal as BC
from host.cal.boardfit import BoardCal
from host.sense.geometry import lens, pnp_pose
from host.sense.geometry import moved
from host.sense.marker import BOARD, need_ids, pixels
from host.cal.calstore import CalStore, Conflict

ROD_STEP = 1e-3  # mm


@dataclass
class Baseline:
    cam: list[float]  # boardfit's camera offset (eye mm, turn deg): `moved`
    board: list[float]  # the board on the plate: x, y mm, yaw deg, scale − 1
    rod_mm: list[float]  # each leg's rod length − the rig's
    intr: dict  # the lens (Intrinsics.to_json) frames are read through
    rms_px: float
    stills: int
    target: dict = field(default_factory=lambda: asdict(PAPER_BOARD))  # the board the fit assumed (a file without it: the paper board)


def with_rods(ik: CrankIK, d_mm) -> CrankIK:
    """A copy of `ik` whose legs' rods are d_mm longer (the numba kernels read the rods from `_K`)."""
    out = copy.copy(ik)
    out.rod = ik.rod + np.asarray(d_mm, float)
    out._K = np.ascontiguousarray(np.column_stack([out.upper, out.pivot, out.e1, out.e2, out.c, out.rod]))
    return out


class Model:
    """The machine as the baseline sees it: a still's (q, corners) -> each crank's error (deg, true − read, host sign)."""

    def __init__(self, rig: dict, bl: Baseline):
        self.target, self.intr, self.cam0 = Target(**bl.target), Intrinsics.from_json(bl.intr), Camera(rig)
        # the camera and the board's corners are boardfit's (BoardCal.of_baseline: the same as applied.camera's); no σ, never serialised
        self.board = BoardCal.of_baseline(bl.cam, bl.board, bl.rms_px, bl.stills, bl.target, self.intr.through_cover)
        self.cam, self.L = self.board.camera(self.cam0), self.board.local(self.cam0)
        self.ik = with_rods(CrankIK(rig), bl.rod_mm)
        self.flats: list[Model] | None = None  # a mounted board's model on each flat of the plate (from_store), judged on the best

    @classmethod
    def from_store(cls, doc: dict, rig: dict) -> Model:
        """The machine as the calibration store has it (board.model, and the lens of the same store): not a file's copy of it."""
        from host.cal import boardstore as BS  # lazy: defers cv2

        m = doc.get("board", {}).get("model")
        if not isinstance(m, dict):
            raise ValueError("no board.model in the calibration store: run `skipwatch baseline <recs>` first")
        intr = BS.lens_of(doc).to_json()

        def of(f: dict) -> Model:
            return cls(rig, Baseline(f["cam"], f["board"], f["rod_mm"], intr, m["rms_px"], m["stills"], f.get("target") or asdict(PAPER_BOARD)))

        if BS.mounted(m) is m:
            return of(m)
        # A new board on the plate, the store's model the old one's (12-05: the calibration plate, the store's the paper board's): the
        # store's camera and lens, the mounted board where its holes put it, CAD's rods (boardstore.mounted), on each of the plate's
        # flats; a still is judged on the flat whose pixels fit best (12-05 rest still: 0.61 px at +120°, no leg reaches at 0°, −120°).
        # Its error is the camera model's, this board not fitted yet: a check, not a calibration (host/cal/geomfit.py is).
        flats = [of(BS.mounted(m, y)) for y in BS.FLATS]
        flats[0].flats = flats
        return flats[0]

    def camera_pose(self, ids: np.ndarray, px_raw: np.ndarray, iters: int = 8) -> tuple[np.ndarray, float]:
        """The plate's pose (mm, deg) the corners alone give (no crank read enters: PnP, then fitted to this camera model, which refracts
        through the cover) and its rms px. ValueError: no leg reaches that pose (a flat of the plate the board is not on: a board 120° off
        reads as a plate 120° turned)."""
        need_ids(ids, len(self.L))
        px, L = to_model(self.intr, px_raw, self.cam0), self.L[ids]
        pose, y = pnp_pose(self.cam, L, px), px.ravel()

        def f(p):
            return pixels(p, self.cam, L).ravel()

        for _ in range(iters):
            r0 = f(pose)
            J = np.stack([(f(pose + 1e-4 * d) - r0) / 1e-4 for d in np.eye(6)], 1)
            st = np.linalg.lstsq(J, y - r0, rcond=None)[0]
            pose = pose + st
            if np.abs(st).max() < 1e-6:
                break
        if not self.ik.reach(pose)[1].all():
            raise ValueError("no leg reaches the pose the corners give")
        return pose, float(np.sqrt(np.mean((y - f(pose)) ** 2)))

    def judge(self, q: np.ndarray, ids: np.ndarray, px_raw: np.ndarray) -> tuple[np.ndarray, float, np.ndarray | None]:
        """crank_error, and no plate pose: this model holds no board pose (the identified model's pose is host/cal/geomjudge.py's). A
        mounted board's (`flats`, from_store): the flat whose pixels fit best; one that no leg reaches (FK does not converge) is passed.
        A leg with no read (`q` not all finite) leaves no crank to judge: the errors are NaN and the pose is the corners' own (`camera_pose`),
        which the whole-turn recovery needs exactly then."""
        if not np.isfinite(q).all():
            return self._pose_only(ids, px_raw)
        best = None
        for m in self.flats or [self]:
            try:
                e, rms = m.crank_error(q, ids, px_raw)
            except ValueError:
                if self.flats is None:
                    raise
                continue
            if best is None or rms < best[1]:
                best = (e, rms)
        if best is None:
            raise ValueError("the mounted board fits no flat of the plate: the camera's pose, or the board is not on its screws")
        return best[0], best[1], None

    def _pose_only(self, ids: np.ndarray, px_raw: np.ndarray) -> tuple[np.ndarray, float, np.ndarray]:
        found = []
        for m in self.flats or [self]:
            try:
                found.append(m.camera_pose(ids, px_raw))
            except ValueError:
                continue
        if not found:
            raise ValueError("the corners place no pose a leg can reach: the camera's pose, or the board is not on its screws")
        pose, rms = min(found, key=lambda f: f[1])
        return np.full(6, np.nan), rms, pose

    def crank_error(self, q: np.ndarray, ids: np.ndarray, px_raw: np.ndarray, iters: int = 8) -> tuple[np.ndarray, float]:
        need_ids(ids, len(self.L))
        px = to_model(self.intr, px_raw, self.cam0)
        g, y = pnp_pose(self.cam, self.L[ids], px), px.ravel()

        def f(e):
            return pixels(self.ik.forward(q + e, guess=g), self.cam, self.L[ids]).ravel()

        def solve(e):
            for _ in range(iters):
                r0 = f(e)
                J = np.stack([(f(e + 1e-5 * d) - r0) / 1e-5 for d in np.eye(6)], 1)
                st = np.linalg.lstsq(J, y - r0, rcond=None)[0]
                e = e + st
                if np.abs(st).max() < 1e-7:
                    break
            return e

        try:
            e = solve(np.zeros(6))
        except ValueError:
            # No FK from the reading: legs whole motor turns off (12-07: drives unpowered while the plate slumped, legs 90° off).
            # Start from the cranks the camera's own pose gives instead; the reading's error is then what the solve returns.
            e = solve(self.ik.solve(g) - q)
        return np.degrees(e), float(np.sqrt(np.mean((y - f(e)) ** 2)))


def fit_baseline(rig: dict, recs: list[tuple[list[BC.Still], Intrinsics]], target: Target | None = None, iters: int = 15, report=lambda s, f: None) -> Baseline:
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
        return np.concatenate([pixels(k.forward(q, guess=g), c, L[ids]).ravel() for (q, ids, _), g in zip(obs, guess, strict=True)])

    for k in range(iters):
        r0 = f(p)
        J = np.stack([(f(p + h * e) - r0) / h for e, h in zip(np.eye(16), step, strict=True)], 1)
        st = np.linalg.lstsq(J, y - r0, rcond=None)[0]
        p = p + st
        report("baseline", (k + 1) / iters)
        if np.abs(st / step).max() < 1e-2:
            break
    report("baseline", 1.0)
    rms = float(np.sqrt(np.mean((y - f(p)) ** 2)))
    return Baseline(p[:6].tolist(), p[6:10].tolist(), p[10:].tolist(), recs[-1][1].to_json(), rms, len(obs), asdict(target))


def recording(d: Path) -> list[BC.Still]:
    """A camd recording's stills: <d>/rows.jsonl, with the run files (<d>/runs/*.jsonl) when there are any. The lens is the
    calibration store's, not the recording's."""
    rows = BC.load(d)
    runs = sorted(glob.glob(str(d / "runs" / "*.jsonl")))
    if runs:
        rows = BC.retime(rows, *BC.ticks(runs))
    return [s for s in BC.stills(BC.rows_q(rows)) if s.frames >= 8]


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    sub = ap.add_subparsers(dest="step", required=True)
    b = sub.add_parser("baseline")
    b.add_argument("recs", type=Path, nargs="+")
    b.add_argument("--calib", type=Path, default=None, help="the calibration store (default: the host's calibration file)")
    b.add_argument("--rig", type=Path, default=None, help="a rig.json (default: the served rig)")
    b.add_argument("--square", type=float, default=BOARD.square, help="mm: the printed square (the board the fit assumes)")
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
        bl = fit_baseline(rig, [(recording(d), intr) for d in a.recs], BC.checked_board(plate_target(a.square), a.recs), report=BC.progress)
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
            hint = f"the calibration changed since it was read (rev {basis['rev']}): run baseline again; " if e.kind == "rev" else ""
            raise SystemExit(f"skipwatch: {hint}{e}") from None
        print(
            f"{store.path} rev {store.rev()}: board.model from {bl.stills} stills, rms {bl.rms_px:.3f} px, rods {np.round(bl.rod_mm, 2).tolist()} mm, twin_suspect {model['twin_suspect']}"
        )
        return


if __name__ == "__main__":
    main()
