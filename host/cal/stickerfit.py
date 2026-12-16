"""Where the plate's stickers are: measured once with the board on, then they give the plate's pose from the camera alone.

The board (vision/plate.py) hides the ball and is taken off for play; small ArUco markers stuck anywhere on the plate's underside (`vision.stickers.STICKERS`,
vision/target.py `Markers`: ids and size, no layout) stay. They are the board's second target (host/sense/board.py VisionBoard; host/cal/geomstore.py
`sticker_board`, `stickers`): the board's lens and camera, no placement, and a map: each corner's x, y on the plate (its height is the plate's
underside). The board measures it: each still of a board recording has the board's pose (`VisionBoard.estimate` on the store's board) and the
stickers' corners at the same instant; each corner starts where its first still puts it (`first_sight`) and its place is the least squares over the
stills of where it must stand to show where it was seen. Nothing is assumed of where a sticker went (hand-stuck: anywhere, turned any way). The
residual says whether the model holds (a sticker lifting at an edge). Bench, stick-1035 (2026-12-14, #1092): 0.81 px rms over 223 stills against the
board's 0.25 (open: the model holds the stickers flat), each corner 1σ ≤ 0.03 mm, and the pose from the stickers alone within 0.06 mm / 0.05° (p50)
of the board's, held out by hold.

After it the stickers place the plate (`geomstore.stickers` → `VisionBoard.estimate`; before it they place nothing), and host/cal/boardhome.py `legs`
reads every crank's whole turn from that pose with the board off.

    uv run python -m host.cal.stickerfit REC… [--calib PATH] [--rig PATH] [--write]

Without --write it prints the fit and the `stickers` section it would store; --write stores it (actor vision:stickers, the store's one writer).
"""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import cv2
import numpy as np

from core.rig import rig_bytes
from vision.target import Markers, detect

from host.cal import geomstore as GS
from host.cal.calstore import CalStore, Conflict
from host.sense import NotPlaceable
from host.sense.board import BoardObs

ACTOR = "vision:stickers"  # host/cal/calrules.py: its own section, `stickers`
MIN_FRAMES = (
    8  # frames a corner must be seen in (two unknowns: the poses must differ in tilt and yaw, not only in number)
)
MAX_BOARD_RMS = (
    1.0  # px: a frame whose board pose fits worse is not the reference this needs (motion blur, a hand on the board)
)
STEP = 0.01  # mm: the finite-difference step of a corner's x, y
ITERS = 8


@dataclass
class StickerFit:
    map: (
        np.ndarray
    )  # (3·4n,) the stickers' VisionBoard map: each corner's place on the plate (mm; z 0: the plate's underside)
    rms: float  # px, over every observation of every corner
    frames: int  # frames used
    seen: np.ndarray  # (4n,) frames each corner was seen in
    sd: np.ndarray  # (4n, 2) 1σ of each corner's x, y (mm)
    side: np.ndarray  # (n,) mean side of each fitted square (mm): the print's scale
    angle: np.ndarray  # (n,) deg: each marker's printed top edge against the plate's +x (stuck by hand: any angle)

    def report(self, ids, side: float) -> str:
        lines = [f"stickers: {self.frames} frames, rms {self.rms:.2f} px; each corner 1σ ≤ {self.sd.max():.3f} mm"]
        for i, mid in enumerate(ids):
            c = self.map.reshape(-1, 4, 3)[i, :, :2].mean(0)
            lines.append(
                f"  id {mid}: at ({c[0]:+.2f}, {c[1]:+.2f}) mm (r {np.hypot(*c):.1f}), turned {self.angle[i]:+.1f}°, side {self.side[i]:.3f} mm (printed {side:g}),"
                f" seen {int(self.seen[4 * i : 4 * i + 4].min())}–{int(self.seen[4 * i : 4 * i + 4].max())} frames"
            )
        return "\n".join(lines)

    def section(self, target: dict, recs: list[str], at: str) -> dict:
        """The store's `stickers` section (host/cal/geomstore.py `stickers` reads `target` and `map`)."""
        return {
            "target": target,
            "map": self.map.round(4).tolist(),
            "rms_px": round(self.rms, 4),
            "frames": self.frames,
            "seen": self.seen.tolist(),
            "sd_mm": self.sd.round(4).tolist(),
            "recs": recs,
            "at": at,
        }


def board_poses(vb, p: dict, frames) -> tuple[list[np.ndarray], list[tuple[np.ndarray, np.ndarray]]]:
    """(poses, sticker observations) of the frames whose board places the plate within MAX_BOARD_RMS: frames = [(board ids, board raw px,
    sticker ids, sticker raw px)]."""
    poses, obs = [], []
    for bi, bp, si, sp in frames:
        if len(si) == 0:
            continue
        o = BoardObs(np.asarray(bi, int), np.asarray(bp, float).reshape(-1, 2))
        try:
            pose, _ = vb.estimate(o, p)
        except NotPlaceable:
            continue  # too few board corners: not a reference
        if float(np.sqrt(np.mean((vb.predict(pose, p, o.ids) - o.raw) ** 2))) <= MAX_BOARD_RMS:
            poses.append(pose)
            obs.append((np.asarray(si, int), np.asarray(sp, float).reshape(-1, 2)))
    return poses, obs


PROBE = np.array(
    [[-60.0, -60.0], [60.0, -60.0], [60.0, 60.0], [-60.0, 60.0]]
)  # plate mm: four points that span the underside's middle


def first_sight(vb, p: dict, poses, obs) -> np.ndarray:
    """(4n, 2) mm: each corner where the first frame that saw it puts it. That frame's plane-to-image map is the homography through PROBE as the
    camera model shows them at the frame's pose (`vb.predict`: the lens's distortion and the cover's refraction only to first order), inverted at
    the corner's pixel. It starts the least squares near; `fit` makes it exact. A corner no frame saw stays at 0."""
    n = vb.n
    out, got = np.zeros((n, 2)), np.zeros(n, bool)
    slots = np.arange(4)  # (the probes ride on corners 0–3: the base is zero, so a corner's map is its place)
    for pose, (ids, raw) in zip(poses, obs, strict=True):
        new = np.flatnonzero(~got[ids])
        if not new.size:
            continue
        mm = np.zeros((n, 3))
        mm[:4, :2] = PROBE
        H = cv2.getPerspectiveTransform(
            vb.predict(pose, {**p, "map": mm.ravel()}, slots).astype(np.float32), PROBE.astype(np.float32)
        )
        out[ids[new]] = cv2.perspectiveTransform(
            raw[new].reshape(-1, 1, 2).astype(np.float64), H.astype(np.float64)
        ).reshape(-1, 2)
        got[ids[new]] = True
    return out


def fit(vb, p: dict, poses, obs, sd_px: float = 0.3, iters: int = ITERS) -> StickerFit:
    """The stickers' map (`vb`, `p`: geomstore.sticker_board) from their corners seen at known plate poses (`obs`: (ids, raw px) each). Each corner
    is its own two unknowns, started at `first_sight`, so the corners are solved together: one Gauss–Newton step per corner from one prediction of
    every frame and one per axis of a finite step. ValueError: no frame, or a corner seen in too few."""
    if not poses:
        raise ValueError("stickerfit: no frame has both the board (a pose within 1 px) and a sticker in view")
    n = vb.n
    seen = np.zeros(n, int)
    for ids, _ in obs:
        np.add.at(seen, ids, 1)
    if not isinstance(mk := vb.target, Markers):
        raise TypeError("stickerfit: the stickers' VisionBoard (geomstore.sticker_board), not the board's")
    if (few := np.flatnonzero(seen < MIN_FRAMES)).size:
        c = int(few[0])
        raise ValueError(
            f"stickerfit: corner {c} (marker id {mk.ids[c // 4]}) seen in {seen[c]} frames, {MIN_FRAMES} needed: more poses with the stickers in view"
        )
    m = np.zeros((n, 3))
    m[:, :2] = first_sight(vb, p, poses, obs)

    def predict(mm):
        q = {**p, "map": mm.ravel()}
        return [vb.predict(pose, q, ids) for pose, (ids, _) in zip(poses, obs, strict=True)]

    for _ in range(iters):
        base = predict(m)
        jx, jy = (predict(m + np.eye(3)[k] * STEP) for k in range(2))
        jtj, jtr = np.zeros((n, 2, 2)), np.zeros((n, 2))
        for (ids, raw), b, ax, ay in zip(obs, base, jx, jy, strict=True):
            J = np.stack([(ax - b) / STEP, (ay - b) / STEP], axis=-1)  # (k, 2 px, 2 unknowns)
            np.add.at(jtj, ids, np.einsum("kpi,kpj->kij", J, J))
            np.add.at(jtr, ids, np.einsum("kpi,kp->ki", J, raw - b))
        step = np.linalg.solve(jtj, jtr[..., None])[..., 0]
        m[:, :2] += step
        if np.abs(step).max() < 1e-2 * STEP:
            break
    res = [raw - b for (_, raw), b in zip(obs, predict(m), strict=True)]
    r2, k = np.zeros(n), np.zeros(n)
    for (ids, _), r in zip(obs, res, strict=True):
        np.add.at(r2, ids, (r**2).sum(1))
        np.add.at(k, ids, 2)
    sd = np.sqrt(np.diagonal(np.linalg.inv(jtj), axis1=1, axis2=2)) * np.maximum(sd_px, np.sqrt(r2 / k))[:, None]
    sq = m[:, :2].reshape(-1, 4, 2)
    side = np.linalg.norm(sq - np.roll(sq, -1, axis=1), axis=-1).mean(-1)
    top = sq[:, 1] - sq[:, 0] + sq[:, 2] - sq[:, 3]  # the top and bottom edges, as printed left to right
    angle = np.degrees(np.arctan2(top[:, 1], top[:, 0]))
    return StickerFit(m.ravel(), float(np.sqrt(np.mean(np.concatenate(res) ** 2))), len(poses), seen, sd, side, angle)


def frames_of(rec: Path, markers) -> list:
    """The frames of one camd recording (plate mode) that kept an image: (board ids, board raw px, sticker ids, sticker raw px)."""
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
            out.append((np.asarray(r["ids"], int), np.asarray(r["px"], float).reshape(-1, 2), si, sp))
    return out


def conflict_words(e: Conflict) -> str:
    """What a refused write means, by its kind: only a moved rev is cured by running again; a hub holding the serial port takes the fit as its
    job (calrun.fit stickers: `cal fit stickers RECS`), which may write past its marker."""
    if e.kind == "rev":
        return f"the calibration changed since it was read: run again; {e}"
    if e.kind == "held":
        return f"a hub holds the serial port: run the fit as its job (cal fit stickers RECS); {e}"
    return str(e)


def main() -> None:
    ap = argparse.ArgumentParser(
        description="Fit where the plate's stickers are from board recordings taken with them on (host/cal/stickerfit.py)."
    )
    ap.add_argument(
        "recs",
        nargs="+",
        type=Path,
        help="camd plate recordings (rows.jsonl and their images) with the board and the stickers in view",
    )
    ap.add_argument(
        "--calib",
        type=Path,
        default=None,
        help="the calibration store (default: the host's): the board's lens and camera",
    )
    ap.add_argument("--rig", type=Path, default=None, help="a rig.json (default: the served rig)")
    ap.add_argument(
        "--write",
        action="store_true",
        help="store the fit (actor vision:stickers); without it, print the section it would store",
    )
    a = ap.parse_args()
    rig = json.loads(rig_bytes(a.rig))
    store = CalStore(a.calib)
    doc = store.read()
    vb_b, p_b = GS.board(doc, rig)
    vb, p = GS.sticker_board(doc, rig)  # (a refit leans on nothing stored: every corner from the stills)
    m = vb.target
    assert isinstance(m, Markers)  # (sticker_board's)
    poses, obs = board_poses(vb_b, p_b, [f for rec in a.recs for f in frames_of(rec, m)])
    got = fit(vb, p, poses, obs)
    print(got.report(m.ids, m.side))
    sec = got.section(
        json.loads(json.dumps(GS.target_json(m))),
        [r.name for r in a.recs],
        datetime.now(UTC).isoformat(timespec="seconds"),
    )
    if not a.write:
        print(json.dumps({"stickers": {"before": doc.get("stickers"), "after": sec}}, indent=1))
        return
    try:
        store.update(
            ACTOR,
            f"stickers fitted from {len(a.recs)} recording(s)",
            lambda d: d.__setitem__("stickers", sec),
            expect_rev=int(doc.get("rev", 0)),
        )
    except Conflict as e:
        raise SystemExit(f"stickerfit: {conflict_words(e)}") from None
    print(f"stickers -> {store.path} rev {store.rev()}")


if __name__ == "__main__":
    main()
