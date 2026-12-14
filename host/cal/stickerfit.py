"""Where the plate's stickers are: fitted once with the board on, then they give the plate's pose from the camera alone.

The board (vision/plate.py) hides the ball and is taken off for play; six small ArUco markers stuck on the plate's underside (`vision.stickers.STICKERS`,
vision/target.py `Markers`) stay. They are made exact by the board: each frame of a board calibration (host/calrun/boardcal.py; its recordings keep a
still every few seconds) has the board's pose (host/cal/boardhome.py `plate_pose`, the camera and the placement the calibration fitted) and the stickers' corners
at the same instant. Each corner's place on the plate (x, y; its height is the plate's underside) is then the least squares over the frames of where it
must stand to show where it was seen. No hand measurement: the print and the sticking are good to a fraction of a millimetre, this makes them exact.
The residual says whether the model holds (a sticker lifting at an edge, a scale error of the print, a lens left uncalibrated).

After it the stickers are a `BoardCal` (`sticker_cal`): `boardhome.plate_pose` reads the plate's pose from them (≥ 8 corners: two markers) and
`boardhome.legs` the whole turns of every crank, the board's own path, with the board off.

    uv run python -m host.cal.stickerfit REC… [--calib PATH] [--rig PATH] -o PATH
"""

from __future__ import annotations

import argparse
import json
from dataclasses import asdict, dataclass
from pathlib import Path

import cv2
import numpy as np

from core.gaussnewton import gauss_newton
from core.rig import rig_bytes
from hw.camera import Camera
from vision.intrinsics import to_model
from vision.stickers import STICKERS
from vision.target import Markers, detect, nominal

from host.cal import boardhome as BH, boardstore as BS
from host.cal.boardfit import BoardCal
from host.cal.calstore import CalStore
from host.sense.marker import pixels

MIN_FRAMES = 8  # frames a corner must be seen in (two unknowns: the poses must differ in tilt and yaw, not only in number)
MAX_BOARD_RMS = 1.0  # px: a frame whose board pose fits worse is not the reference this needs (motion blur, a hand on the board)
STEP = np.array([0.01, 0.01])  # mm: the finite-difference step of a corner's x, y


@dataclass
class MarkerFit:
    markers: Markers  # with `fitted`
    rms: float  # px, over every observation of every corner
    frames: int  # frames used
    seen: np.ndarray  # (4n,) frames each corner was seen in
    sd: np.ndarray  # (4n, 2) 1σ of each corner's x, y (mm)
    shift: np.ndarray  # (4n,) mm each corner moved from the design
    side: np.ndarray  # (n,) mean side of each fitted square (mm): the print's scale

    def report(self) -> str:
        m = self.markers
        lines = [
            f"stickers: {self.frames} frames, rms {self.rms:.2f} px; the corners moved ≤ {self.shift.max():.2f} mm from the design, 1σ ≤ {self.sd.max():.3f} mm"
        ]
        for i, mid in enumerate(m.ids):
            lines.append(
                f"  id {mid}: side {self.side[i]:.3f} mm (printed {m.side:g}), seen {int(self.seen[4 * i : 4 * i + 4].min())}–{int(self.seen[4 * i : 4 * i + 4].max())} frames"
            )
        return "\n".join(lines)

    def to_json(self) -> dict:
        return {
            "markers": asdict(self.markers),
            "rms_px": self.rms,
            "frames": self.frames,
            "seen": self.seen.tolist(),
            "sd_mm": self.sd.tolist(),
            "shift_mm": self.shift.tolist(),
            "side_mm": self.side.tolist(),
        }


def sticker_cal(cal: BoardCal, markers: Markers) -> BoardCal:
    """The stickers as a BoardCal: the board's camera (its six numbers), no placement (the corners are already in the plate frame)."""
    place = np.zeros(4)
    return BoardCal(np.r_[cal.d[:6], place], None if cal.sd is None else np.r_[cal.sd[:6], place], cal.rms, cal.views, markers, cal.through_cover)


def fit_markers(cal: BoardCal, cam0: Camera, markers: Markers, frames, sd_px: float = 0.3, iters: int = 8) -> MarkerFit:
    """The stickers' corners on the plate, from frames = [(board ids, board pixels, sticker ids, sticker pixels)] (ideal pixels, vision.intrinsics
    `to_model`): `cal` is the board's calibration the poses come from. ValueError: no frame with a usable board pose, or a corner seen in too few."""
    poses, obs = [], []
    for bi, bp, si, sp in frames:
        if len(si) == 0:
            continue
        try:
            pose, _, rms = BH.plate_pose(cal, cam0, bi, bp, sd_px)
        except ValueError:
            continue  # too few board corners: not a reference
        if rms <= MAX_BOARD_RMS:
            poses.append(pose)
            obs.append(dict(zip(np.asarray(si, int).tolist(), np.asarray(sp, float), strict=True)))
    if not poses:
        raise ValueError("stickerfit: no frame has both the board (a pose within 1 px) and a sticker in view")
    sc = sticker_cal(cal, markers)
    cam = sc.camera(cam0)
    z = float(nominal(markers, cam0.plate_top, cam0.plate_t)[0, 2])
    xy, seen, sd, res = markers.corners().copy(), np.zeros(4 * len(markers.ids), int), np.zeros((4 * len(markers.ids), 2)), []
    for c in range(len(xy)):
        rows = [(pose, o[c]) for pose, o in zip(poses, obs, strict=True) if c in o]
        seen[c] = len(rows)
        if len(rows) < MIN_FRAMES:
            raise ValueError(
                f"stickerfit: corner {c} (marker id {markers.ids[c // 4]}) seen in {len(rows)} frames, {MIN_FRAMES} needed: more poses with the stickers in view"
            )
        y = np.concatenate([o for _, o in rows])

        def f(d, rows=rows):
            return np.concatenate([pixels(p, cam, np.array([[*d, z]])).ravel() for p, _ in rows])

        d, J = gauss_newton(f, y, xy[c], STEP, iters)
        r = y - f(d)
        xy[c] = d
        res.append(r)
        sd[c] = np.sqrt(np.diag(np.linalg.inv(J.T @ J))) * max(sd_px, float(np.sqrt(np.mean(r**2))))
    allr = np.concatenate(res)
    fitted = markers.with_fitted(xy)
    sq = xy.reshape(-1, 4, 2)
    side = np.linalg.norm(sq - np.roll(sq, -1, axis=1), axis=-1).mean(-1)
    return MarkerFit(fitted, float(np.sqrt(np.mean(allr**2))), len(poses), seen, sd, np.linalg.norm(xy - markers.design_corners(), axis=1), side)


def frames_of(rec: Path, cam0: Camera, intr, markers: Markers) -> list:
    """The frames of one camd recording (plate mode) that kept an image: (board ids, board ideal px, sticker ids, sticker ideal px)."""
    det_rows = [json.loads(ln) for ln in (rec / "rows.jsonl").read_text().splitlines() if ln.strip()]
    out = []
    for r in det_rows:
        if not r.get("img") or not r["ids"]:
            continue
        gray = cv2.imread(str(rec / r["img"]), cv2.IMREAD_GRAYSCALE)
        if gray is None:
            continue
        si, sp = detect(markers, gray)
        if len(si):
            out.append((np.asarray(r["ids"], int), to_model(intr, np.asarray(r["px"], float), cam0), si, to_model(intr, sp, cam0)))
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description="Fit where the plate's stickers are from board recordings that were taken with them on (host/cal/stickerfit.py).")
    ap.add_argument("recs", nargs="+", type=Path, help="camd plate recordings (rows.jsonl and their images) of the board calibration")
    ap.add_argument("--calib", type=Path, default=None, help="the calibration store (default: the host's): board.selfcal and the lens")
    ap.add_argument("--rig", type=Path, default=None, help="a rig.json (default: the served rig)")
    ap.add_argument("-o", "--out", type=Path, required=True, help="where the fit is written (json)")
    a = ap.parse_args()
    cam0 = Camera(json.loads(rig_bytes(a.rig)))
    doc = CalStore(a.calib).read()
    sc = doc.get("board", {}).get("selfcal")
    if not isinstance(sc, dict):
        raise SystemExit("stickerfit: no board.selfcal in the calibration store: run `boardcal selfcal <recs>` first")
    intr = BS.lens_of(doc)
    cal = BoardCal(
        np.array([sc["params"][k] for k in BS.PARAMS]),
        np.array([sc["sd"][k] for k in BS.PARAMS]),
        float(sc["rms_px"]),
        int(sc["stills"]),
        BH.Target(**{**doc["board"]["target"], "squares": tuple(doc["board"]["target"]["squares"])}),
        intr.through_cover,
    )
    frames = [f for rec in a.recs for f in frames_of(rec, cam0, intr, STICKERS)]
    fit = fit_markers(cal, cam0, STICKERS, frames)
    print(fit.report())
    a.out.write_text(json.dumps(fit.to_json(), indent=1))


if __name__ == "__main__":
    main()
