"""The vision judge on the identified model: one still's crank errors from the store's accepted geometric identification
(host/cal/geomstore.py sense.board, mech), with the crank_error interface the retired skip judge had, so the vision companion
(host/camera/visionwork.py: Measure, Live, Follow, the skip watch) takes whichever the store holds.

    e = the encoder angles the camera implies (the plate's pose from the board alone, through the identified legs' IK) - q

The camera measures the plate's pose by itself: the encoders are only one of its starts. The solve tries, in order, the encoders' own pose (FK of
q through the identified legs: the board's 3-fold twin never comes up, and it starts within a degree or so of the answer), the home pose (the
plate rests near it, and the reads need not have a pose: legs a turn off each have none), and a PnP from nothing; the first whose residual is
trusted (host/cal/visionlimits.py TRUST_PX) is the pose, else the one with the least. So a machine the reads cannot place (the 2026-11-29 incident:
every leg a turn off, FK raises) is judged all the same, and e = reach(pose) - q names the legs whose turn is wrong. The same quantity as
host/cal/geomsolve.py camera_cranks (pinned by the retired geometric-identification tests).

Two targets place the plate: the board (vision/plate.py, on for calibration) and the stickers (vision/stickers.py, always on, once their map is
fitted: host/cal/stickerfit.py, geomstore.stickers). A still is judged on the board when it shows MIN_IDS of its corners, else on the stickers when
they show MIN_IDS (three stickers), with the same starts, reach rule and residual (#1030: the plate's pose, so every crank's whole turn, with the
board off)."""

from __future__ import annotations

import numpy as np

from host.cal import geomstore as GS
from host.cal.visionlimits import TRUST_PX

from host.emu import geomread
from space.scene import home_pose
from host.cal.stills import MIN_IDS
from host.sense import NotPlaceable, reached_angles


class GeomModel:
    def __init__(self, doc: dict, rig: dict):
        if not geomread.accepted(doc):
            raise ValueError("the store has no accepted geometric identification (geomfit.accepted)")
        self.vb, self.p = GS.board(doc, rig)
        self.stickers, self.stickers_why = None, "no stickers fitted (host/cal/stickerfit.py)"
        if doc.get("stickers") is not None:
            try:
                self.stickers = GS.stickers(doc, rig)
            except (
                ValueError
            ) as e:  # (a map for another print: the board still judges, the refusal says why the stickers do not)
                self.stickers_why = str(e)
        self.ik = GS.ik(doc, rig)
        self.home = home_pose()

    @classmethod
    def from_store(cls, doc: dict, rig: dict) -> GeomModel:
        return cls(doc, rig)

    def crank_error(
        self, q: np.ndarray, ids: np.ndarray, px_raw: np.ndarray, sids=(), spx=()
    ) -> tuple[np.ndarray, float]:
        """(e deg (6,): the camera-implied crank less the encoders', rms px of the residual at the camera's pose, in the model camera)."""
        e, rms, _ = self.judge(q, ids, px_raw, sids, spx)
        return e, rms

    def pick(self, n_board: int, n_stickers: int) -> str | None:
        """Which target a still of these corner counts is judged on: "board" when MIN_IDS of its corners show, else "stickers" when they are
        fitted and MIN_IDS of theirs show; None: neither (the one rule: `target` places by it, the rows name it)."""
        # (a still's minimum: 3 corners place a pose from a guess exactly, and their rms is then 0, never a check)
        if n_board >= MIN_IDS:
            return "board"
        return "stickers" if self.stickers is not None and n_stickers >= MIN_IDS else None

    def target(self, ids, px_raw, sids=(), spx=()):
        """(VisionBoard, its values, BoardObs) the still is judged on (`pick`). NotPlaceable: neither."""
        from host.sense.board import BoardObs  # lazy: defers cv2/numba

        which = self.pick(len(ids), len(sids))
        if which == "board":
            return self.vb, self.p, BoardObs(np.asarray(ids, int), np.asarray(px_raw, float).reshape(-1, 2))
        if which == "stickers" and self.stickers is not None:
            vb, p = self.stickers
            return vb, p, BoardObs(np.asarray(sids, int), np.asarray(spx, float).reshape(-1, 2))
        why = "" if self.stickers is not None else f"; the stickers place nothing: {self.stickers_why}"
        raise NotPlaceable(
            f"{len(ids)} board corners, {len(sids)} sticker corners: a still is judged on {MIN_IDS} or more of one{why}"
        )

    def judge(
        self, q: np.ndarray, ids: np.ndarray, px_raw: np.ndarray, sids=(), spx=()
    ) -> tuple[np.ndarray, float, np.ndarray]:
        """crank_error, and the plate's pose (mm, deg) the same estimate gives (host/sense/board.py VisionBoard.estimate: one estimator)."""
        vb, p, obs = self.target(ids, px_raw, sids, spx)
        q = np.asarray(q, float)
        best = None
        for guess in self._starts(q):
            try:
                pose, _ = vb.estimate(obs, p, guess)
            except NotPlaceable:  # (no PnP start from these corners: the other starts stand)
                continue
            rms = self._rms(vb, p, pose, obs)
            if np.isfinite(rms) and (best is None or rms < best[1]):
                best = (pose, rms)
            if rms <= TRUST_PX:
                break
        if best is None:
            raise NotPlaceable(f"{len(obs.ids)} corners place no pose")
        pose, rms = best
        angles = reached_angles(
            self.ik, pose, len(obs.ids)
        )  # (the one reach rule, host/sense/__init__.py: a plate on another flat of a turned board is no pose)
        return np.degrees(angles - q), rms, np.asarray(pose, float)

    def _starts(self, q: np.ndarray):
        """The pose estimate's starts, in order (the module): the reads' FK when it has a pose, home, None (a PnP from nothing)."""
        if np.isfinite(q).all():  # (a leg with no read: the camera alone places the plate)
            try:
                yield self.ik.forward(
                    q, guess=self.home
                )  # (the identified IK reads encoder angles: kin/mech.py identified)
            except ValueError:  # (no pose fits these reads: legs a turn off)
                pass
        yield self.home
        yield None

    @staticmethod
    def _rms(vb, p: dict, pose: np.ndarray, obs) -> float:
        """The residual's rms at `pose`, in the model camera's pixels (TRUST_PX's basis)."""
        lens, cam0 = vb.lens(p), vb.cam0
        r = lens.to_model(vb.predict(pose, p, obs.ids), cam0) - lens.to_model(obs.raw, cam0)
        return float(np.sqrt(np.mean(r**2)))
