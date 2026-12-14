"""Where the plate's stickers are: fitted once with the board on, then they give the plate's pose from the camera alone.

The board (vision/plate.py) hides the ball and is taken off for play; six small ArUco markers stuck on the plate's underside (`vision.stickers.STICKERS`,
vision/target.py `Markers`) stay. They are the board's second target (host/sense/board.py VisionBoard; host/cal/geomstore.py `stickers`): the board's
lens and camera, no placement, and a map (each corner's x, y offset from the printed layout; its height is the plate's underside). The map is made
exact by the board: each still of a board recording has the board's pose (`VisionBoard.estimate` on the store's board) and the stickers' corners at
the same instant, and each corner's place is the least squares over the stills of where it must stand to show where it was seen. No hand
measurement: the print and the sticking are good to a fraction of a millimetre, this makes them exact. The residual says whether the model holds (a
sticker lifting at an edge, a scale error of the print). Bench, stick-1035 (2026-12-14, #1092): 1.16 px rms against the board's 0.25 (open: the model
holds the stickers flat), and the pose from the stickers alone within 0.06 mm / 0.05° (p50) of the board's, held out by hold.

After it the stickers place the plate (`geomstore.stickers` → `VisionBoard.estimate`), and host/cal/boardhome.py `legs` reads every crank's whole turn
from that pose with the board off.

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
from vision.target import detect

from host.cal import geomstore as GS
from host.cal.calstore import CalStore, Conflict
from host.sense import NotPlaceable
from host.sense.board import BoardObs

ACTOR = "vision:stickers"  # host/cal/calrules.py: its own section, `stickers`
MIN_FRAMES = 8  # frames a corner must be seen in (two unknowns: the poses must differ in tilt and yaw, not only in number)
MAX_BOARD_RMS = 1.0  # px: a frame whose board pose fits worse is not the reference this needs (motion blur, a hand on the board)
STEP = 0.01  # mm: the finite-difference step of a corner's x, y
ITERS = 8


@dataclass
class StickerFit:
    map: np.ndarray  # (3·4n,) the stickers' VisionBoard map (mm; z 0: the plate's underside)
    rms: float  # px, over every observation of every corner
    frames: int  # frames used
    seen: np.ndarray  # (4n,) frames each corner was seen in
    sd: np.ndarray  # (4n, 2) 1σ of each corner's x, y (mm)
    side: np.ndarray  # (n,) mean side of each fitted square (mm): the print's scale
    turn: np.ndarray  # (n,) deg each fitted square is turned in the plate from the printed layout (stuck on by hand: any angle)

    @property
    def shift(self) -> np.ndarray:
        """(4n,) mm each corner moved from the printed layout."""
        return np.linalg.norm(self.map.reshape(-1, 3)[:, :2], axis=1)

    def report(self, ids, side: float) -> str:
        lines = [f"stickers: {self.frames} frames, rms {self.rms:.2f} px; each corner 1σ ≤ {self.sd.max():.3f} mm"]
        for i, mid in enumerate(ids):
            c = self.map.reshape(-1, 4, 3)[i, :, :2].mean(0)
            lines.append(
                f"  id {mid}: centre moved {np.hypot(*c):.2f} mm ({c[0]:+.2f}, {c[1]:+.2f}), turned {self.turn[i]:+.1f}°, side {self.side[i]:.3f} mm (printed {side:g}),"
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


def fit(vb, p: dict, poses, obs, sd_px: float = 0.3, iters: int = ITERS) -> StickerFit:
    """The stickers' map (`vb`, `p`: geomstore.stickers) from their corners seen at known plate poses (`obs`: (ids, raw px) each). Each corner is
    its own two unknowns, so the corners are solved together: one Gauss–Newton step per corner from one prediction of every frame and one per axis
    of a finite step. ValueError: no frame, or a corner seen in too few."""
    if not poses:
        raise ValueError("stickerfit: no frame has both the board (a pose within 1 px) and a sticker in view")
    n = vb.n
    seen = np.zeros(n, int)
    for ids, _ in obs:
        np.add.at(seen, ids, 1)
    if (few := np.flatnonzero(seen < MIN_FRAMES)).size:
        c = int(few[0])
        raise ValueError(
            f"stickerfit: corner {c} (marker id {vb.target.ids[c // 4]}) seen in {seen[c]} frames, {MIN_FRAMES} needed: more poses with the stickers in view"
        )
    m = np.zeros((n, 3))
    m[:, :2] = np.asarray(p["map"], float).reshape(-1, 3)[:, :2]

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
    sq = (vb.base[:, :2] + m[:, :2]).reshape(-1, 4, 2)
    side = np.linalg.norm(sq - np.roll(sq, -1, axis=1), axis=-1).mean(-1)
    d0 = vb.base[:, :2].reshape(-1, 4, 2)
    e0, e1 = d0 - d0.mean(1, keepdims=True), sq - sq.mean(1, keepdims=True)  # each square's corners about its centre, printed and fitted
    turn = np.degrees(np.arctan2((e0[..., 0] * e1[..., 1] - e0[..., 1] * e1[..., 0]).sum(1), (e0 * e1).sum((1, 2))))  # (the 2-D Procrustes angle)
    return StickerFit(m.ravel(), float(np.sqrt(np.mean(np.concatenate(res) ** 2))), len(poses), seen, sd, side, turn)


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


def main() -> None:
    ap = argparse.ArgumentParser(description="Fit where the plate's stickers are from board recordings taken with them on (host/cal/stickerfit.py).")
    ap.add_argument("recs", nargs="+", type=Path, help="camd plate recordings (rows.jsonl and their images) with the board and the stickers in view")
    ap.add_argument("--calib", type=Path, default=None, help="the calibration store (default: the host's): the board's lens and camera")
    ap.add_argument("--rig", type=Path, default=None, help="a rig.json (default: the served rig)")
    ap.add_argument("--write", action="store_true", help="store the fit (actor vision:stickers); without it, print the section it would store")
    a = ap.parse_args()
    rig = json.loads(rig_bytes(a.rig))
    store = CalStore(a.calib)
    doc = store.read()
    vb_b, p_b = GS.board(doc, rig)
    vb, p = GS.stickers(doc, rig)
    p["map"] = np.zeros_like(p["map"])  # (from the layout as printed: a refit does not lean on the last one)
    poses, obs = board_poses(vb_b, p_b, [f for rec in a.recs for f in frames_of(rec, vb.target)])
    got = fit(vb, p, poses, obs)
    print(got.report(vb.target.ids, vb.target.side))
    sec = got.section(json.loads(json.dumps(GS.target_json(vb.target))), [r.name for r in a.recs], datetime.now(UTC).isoformat(timespec="seconds"))
    if not a.write:
        print(json.dumps({"stickers": {"before": doc.get("stickers"), "after": sec}}, indent=1))
        return
    try:
        store.update(ACTOR, f"stickers fitted from {len(a.recs)} recording(s)", lambda d: d.__setitem__("stickers", sec), expect_rev=int(doc.get("rev", 0)))
    except Conflict as e:
        raise SystemExit(f"stickerfit: the calibration changed since it was read: run again; {e}") from None
    print(f"stickers -> {store.path} rev {store.rev()}")


if __name__ == "__main__":
    main()
