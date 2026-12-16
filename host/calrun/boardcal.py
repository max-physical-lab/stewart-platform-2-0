"""The board calibration from camd's recordings (vision/camd.py): the lens, then the cranks' zero, with nothing trusted.

**What is the reference?** Neither the current pose (the encoders are what is being calibrated) nor the simulation alone (the
camera sits a few mm and tenths of a degree off its CAD place). It is solved, not assumed: at every still pose the encoders
read q and the camera sees the board, and the rig's kinematics (kin/crank.py CrankIK, `rig JSON`) ties them through the
unknowns: the cranks' zero error z (6, rad: the plate stands at FK(q + z)), the camera's pose (6) and the board's placement on
the plate (4). 16 numbers from ~20 stills × ~70 corners; in the sim (hidden camera 1.7 mm / 0.6°, z 1.5° rms, 0.1 px) z comes
back to 0.01° (σ 0.008°) at the full CAM_POSES spread and 0.05–0.08° at a quarter of it: small hand-made motions are enough.
What it cannot see: a kinematic model that is wrong (a rod or crank length, a joint off its CAD place) shows as a residual
above the pixel noise (`rms`, the per-still table), not as a wrong z without a trace.

Steps (each prints what it found; `--rig` the build the machine runs, felix's ~/tmp/sp2/z-wt/web/assets/rig.json):
    lens    <rec>                    hand-held views -> the store's `lens` (OpenCV; the corners' rms; actor boardcal:lens)
    turns   <recs…>                  each still read with the camera at its CAD place: the whole turns only (±2–6°); report only
    selfcal <recs…>                  all stills of every recording: z, the camera, the board -> `board.selfcal` and
                                     `board.zero_proposal` in the store (actor boardcal:selfcal; nothing moves a leg)
    --calib PATH                     the store (default: the host's calibration file); --runs for an old recording's run files
"""

from __future__ import annotations

from itertools import pairwise

import argparse
import hashlib
from dataclasses import asdict
import json
import sys
import time
from pathlib import Path

import cv2
import numpy as np

from hw.camera import Camera
from kin.crank import CrankIK
from core.gaussnewton import gauss_newton
from core.rig import rig_bytes
from vision.intrinsics import Intrinsics, calibrate, to_model
from vision.plate import plate_target
from vision.target import Target, nominal, placed

from host.cal import boardhome as BH
from host.cal.boardfit import STEP as FIT_STEP
from host.cal.boardfit import BoardCal, initial_place
from host.sense.geometry import lens, pnp_pose
from host.sense.geometry import moved
from host.sense.marker import BOARD, pixels
from host.cal.stills import Still, rows_q, stills  # the still helpers' home: host/cal/stills.py
from host.cal.calstore import CalStore, Conflict
from host.tapes import lineio

STEP = np.r_[FIT_STEP, [1e-5] * 6]


def checked_board(target: Target, recs) -> Target:
    """`target`, after every recording in `recs` agrees with it (check_board)."""
    for r in recs:
        check_board(Path(r), target)
    return target


def check_board(rec: Path, target: Target) -> None:
    """SystemExit when camd recorded `rec` with another board than the one the fit assumes (the recording's info file: camd's `target`): a --square that
    differs from the camd's, or a recording of the paper board, would otherwise fit with the wrong layout and say nothing."""
    f = Path(rec) / "info.json"
    if not f.is_file():
        print(f"warning: {rec.name} has no info.json: the board camd ran with is not checked", file=sys.stderr)
        return
    t = json.loads(f.read_text()).get("target")
    if t is None:
        print(f"warning: {rec.name}/info.json names no target: the board camd ran with is not checked", file=sys.stderr)
        return
    if Target(**t) != target:
        raise SystemExit(
            f"{rec.name}: camd recorded the board {Target(**t)} but the fit assumes {target}: pass the --square camd ran with (a paper-board recording cannot be fitted as the plate)"
        )


def load(rec: Path) -> list[dict]:
    return [json.loads(ln) for ln in (Path(rec) / "rows.jsonl").read_text().splitlines() if ln.strip()]


def ticks(files) -> tuple[np.ndarray, np.ndarray]:
    """The arrive run files (tapename.run_files) -> (wall s, theta_read deg (n, 6)), every 5 ms tick, in time order."""
    w, th = [], []
    for f in files:
        for r in lineio.lines(f):
            if r.get("kind") == "tick" and r.get("theta_read") is not None:
                w.append(r["wall"])
                th.append(r["theta_read"])
    o = np.argsort(w)
    return np.asarray(w, float)[o], np.asarray(th, float).reshape(-1, 6)[o]


def retime(rows: list[dict], wall: np.ndarray, theta: np.ndarray, gap: float = 0.02) -> list[dict]:
    """Each camd row's theta from the run ticks at its wall time (status TXT's is a 0.1°, 0.2 s snapshot); a row no tick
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


def lens_cal(rec: Path, target: Target, through_cover: bool = True, cam: Camera | None = None) -> Intrinsics:
    """From the recording's images; `cam`: hold f and the center at the model's (the board on the plate: calibrate K0)."""
    frames = [cv2.imread(str(p), cv2.IMREAD_GRAYSCALE) for p in sorted(Path(rec).glob("*.png"))]
    pick = np.linspace(0, len(frames) - 1, min(len(frames), 40)).round().astype(int) if frames else []
    K0 = (
        None if cam is None else [[cam.f, 0, (cam.w - 1) / 2], [0, cam.f, (cam.h - 1) / 2], [0, 0, 1]]
    )  # OpenCV: pixel i at i
    return calibrate(target, [frames[i] for i in pick], through_cover, K0=K0)


def write_lens(store, sec: dict, rec_name: str, now: str, expect_rev: int) -> dict:
    """The lens section into the store, conditioned on `expect_rev` (the rev read before the fit): Conflict if another writer moved it."""
    from host.cal import boardstore as BS  # lazy: defers cv2

    return store.update(
        BS.ACTOR["lens"],
        f"lens from {rec_name}",
        lambda d: BS.set_lens(d, sec, {"status": "done", "at": now, "rec": rec_name}),
        create=not store.path.exists(),
        expect_rev=expect_rev,
    )


def first_guess(cam0: Camera, ik: CrankIK, target: Target, st: Still, intr: Intrinsics) -> np.ndarray:
    """The 16 parameters' start from one still: the camera turned about the vertical by the turn the board shows at pose 0,
    the board at its design place, then each leg's whole turns read through that (±2–6°, BH.CAD_TOL): Gauss–Newton only
    fixes what is left. The camera's own turn about its axis is not known (felix, 2026-11-28: the board shows −120°), and
    Gauss–Newton does not walk that far. The board takes none of it: it is located on the seats (the plate's holes: vision/plate.py), and
    the platform is 3-fold symmetric, so the camera and the board both turned 120° explain the views as well with the legs'
    zeros moved round by two (plate1: the fit went there, board yaw 241°, from a start with the turn in the board)."""
    p = np.zeros(16)
    px = to_model(intr, st.px, cam0)
    cam1, base = lens(cam0, target, intr.through_cover), nominal(target, cam0.plate_top, cam0.plate_t)
    yaw = initial_place(cam1, base, np.zeros(6), st.ids, px)[2]
    fits = []
    for s in (
        1.0,
        -1.0,
    ):  # the camera turned by ± the board's seen turn: the one that puts this still (pose 0) at yaw ≈ 0
        cad = BoardCal(np.r_[0, 0, 0, 0, 0, s * yaw, 0, 0, 0, 0], np.zeros(10), 0.0, 0, target, intr.through_cover)
        fits.append((abs(BH.plate_pose(cad, cam0, st.ids, px)[0][5]), s))  # both fit alike (the pose's yaw is free)
    p[5] = min(fits)[1] * yaw
    cad = BoardCal(p[:10].copy(), np.zeros(10), 0.0, 0, target, intr.through_cover)
    pose0, _, _ = BH.plate_pose(cad, cam0, st.ids, px)
    p[10:] = [r.turns * BH.TURN for r in BH.legs(ik, pose0, st.q, **BH.COARSE)]
    return p


def progress(stage: str, f: float) -> None:
    """A fit's progress to the job (host/calrun/caljobs.py reads the PROGRESS lines)."""
    print(f"PROGRESS {stage} {f:.2f}", flush=True)


def selfcal(
    cam0: Camera,
    ik: CrankIK,
    target: Target,
    sts: list[Still],
    intr: Intrinsics,
    iters: int = 12,
    report=lambda s, f: None,
):
    """(params (16: camera 6, placement 4, z 6 rad), their covariance at the residual's rms, rms px, per-still rms px). `report(stage, f)`: the
    fraction of the iteration budget used (the Gauss-Newton loop's own count), 1.0 when it is over."""
    cam1, base = lens(cam0, target, intr.through_cover), nominal(target, cam0.plate_top, cam0.plate_t)
    obs = [(s.q, s.ids, to_model(intr, s.px, cam0)) for s in sts]
    p = first_guess(cam0, ik, target, sts[0], intr)
    L0, c0 = placed(base, p[6:10]), moved(cam1, [*p[:6], 0.0])
    guess = [pnp_pose(c0, L0[ids], px) for _, ids, px in obs]  # each still's FK starts from what the camera sees
    y = np.concatenate([px.ravel() for _, _, px in obs])

    def f(p):
        c, L = moved(cam1, [*p[:6], 0.0]), placed(base, p[6:10])
        return np.concatenate(
            [
                pixels(ik.forward(q + p[10:], guess=g), c, L[ids]).ravel()
                for (q, ids, _), g in zip(obs, guess, strict=True)
            ]
        )

    p, J = gauss_newton(f, y, p, STEP, iters, on_step=lambda k, _: report("selfcal", (k + 1) / iters))
    report("selfcal", 1.0)
    r = y - f(p)
    rms = float(np.sqrt(np.mean(r**2)))
    sizes = np.cumsum([0] + [2 * len(ids) for _, ids, _ in obs])
    per = [float(np.sqrt(np.mean(r[a:b] ** 2))) for a, b in pairwise(sizes)]
    return p, np.linalg.inv(J.T @ J) * max(rms, 0.05) ** 2, rms, per


def main(argv: list[str] | None = None) -> None:
    """lens <rec>: the lens into the store. turns <recs…>: the legs' whole turns, report only. selfcal <recs…>: every recording is one
    fit (the camera, the board, the zeros), written as board.selfcal and board.zero_proposal; nothing moves a leg."""

    from host.cal import boardstore as BS  # lazy: defers cv2

    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    ap.add_argument("step", choices=("lens", "turns", "selfcal"))
    ap.add_argument("recs", type=Path, nargs="+", help="camd recording directories (selfcal: all of them are one fit)")
    ap.add_argument(
        "--calib", type=Path, default=None, help="the calibration store (default: the host's calibration file)"
    )
    ap.add_argument("--rig", type=Path, default=None, help="a rig.json (default: the served rig)")
    ap.add_argument("--square", type=float, default=BOARD.square, help="mm: the printed square (measure the print)")
    ap.add_argument("--runs", type=Path, nargs="*", default=[], help="run files: the legs' theta at each frame's time")
    ap.add_argument(
        "--fix-f", action="store_true", help="lens: f and the center at the model's (the board on the plate)"
    )
    a = ap.parse_args(argv)
    target = checked_board(
        plate_target(a.square), a.recs
    )  # the plate's board at the measured square, its marker the plate's ratio (the same as vision/camd.py's)
    store = CalStore(a.calib)
    now = time.strftime("%Y-%m-%dT%H:%M:%S")
    if a.step == "lens":
        if len(a.recs) != 1:
            ap.error("lens takes one recording")
        rec = a.recs[0]
        cam = Camera(json.loads(rig_bytes(a.rig))) if a.fix_f else None
        basis_rev = store.rev()  # the fit takes minutes: the write is conditioned on the rev it started from
        intr = lens_cal(rec, target, cam=cam)
        sec = BS.lens_section(intr, rec.name, now)
        try:
            write_lens(
                store, sec, rec.name, now, basis_rev
            )  # the lens is the first step: it creates the store if there is none
        except Conflict as e:
            hint = (
                f"the calibration changed during the lens fit (rev {basis_rev}): run lens again; "
                if e.kind == "rev"
                else ""
            )
            raise SystemExit(f"boardcal: {hint}{e}") from None
        print(f"lens: {intr.views} views, rms {intr.rms:.3f} px ({sec['quality']}) -> {store.path} rev {store.rev()}")
        return
    doc = store.read()
    try:
        intr = BS.lens_of(doc)
    except ValueError as e:
        raise SystemExit(f"boardcal: {e}") from None
    rig_raw = rig_bytes(a.rig)
    rig = json.loads(rig_raw)
    cam0, ik = Camera(rig), CrankIK(rig)
    sts: list = []
    for rec in a.recs:
        rows = load(rec)
        if a.runs:
            rows = retime(rows, *ticks(a.runs))
        sts += stills(rows_q(rows))
    if not sts:
        print(
            "0 stills in "
            + ", ".join(map(str, a.recs))
            + ": were the legs held during the recording (link.json runs)?",
            file=sys.stderr,
        )
        sys.exit(2)
    print(f"{len(sts)} stills ({sum(s.frames for s in sts)} frames) in {len(a.recs)} recording(s)")
    if a.step == "turns":
        cad = BoardCal(
            first_guess(cam0, ik, target, sts[0], intr)[:10], np.zeros(10), 0.0, 0, target, intr.through_cover
        )
        for s in sts:
            pose, _, rms = BH.plate_pose(cad, cam0, s.ids, to_model(intr, s.px, cam0))
            print(BH.report(BH.legs(ik, pose, s.q, **BH.COARSE), pose, rms))
        return
    p, cov, rms, per = selfcal(cam0, ik, target, sts, intr, report=progress)
    z_sd = np.sqrt(np.diag(cov)[10:])
    print(
        f"rms {rms:.3f} px (per still {np.round(per, 2).tolist()})\ncamera eye {p[:3].round(2)} mm, turn {p[3:6].round(3)} deg; board {p[6:8].round(2)} mm, yaw {p[8]:.3f} deg, scale {p[9]:+.5f}"
    )
    for i in range(6):
        print(f"leg {i}: zero error {np.degrees(p[10 + i]):+.3f} ± {np.degrees(z_sd[i]):.3f} deg")
    basis = BS.basis_of(doc)
    rig_sha = hashlib.sha256(rig_raw).hexdigest()
    selfcal_sec, proposal = BS.selfcal_sections(
        p,
        np.sqrt(np.diag(cov)[:10]),
        rms,
        per,
        len(sts),
        [r.name for r in a.recs],
        p[10:],
        z_sd,
        BS.lens_sha(intr),
        rig_sha,
        basis,
        float(np.median(per)),
        now,
    )
    tgt = asdict(target)  # every field (the dictionary and the plate layout too: a re-home rebuilds the board from it)
    step = {"status": "done", "at": now, "recs": [r.name for r in a.recs]}
    try:
        store.update(
            BS.ACTOR["selfcal"],
            f"selfcal over {len(a.recs)} recording(s)",
            lambda d: BS.set_selfcal(d, selfcal_sec, proposal, tgt, step),
            expect_rev=basis["rev"],
        )
    except Conflict as e:
        hint = (
            f"the calibration changed since it was read (rev {basis['rev']}): run selfcal again; "
            if e.kind == "rev"
            else ""
        )
        raise SystemExit(f"boardcal: {hint}{e}") from None
    print(f"zero proposal and board fit -> {store.path} rev {store.rev()} (a proposal: no zero source applies it)")


if __name__ == "__main__":
    main()
