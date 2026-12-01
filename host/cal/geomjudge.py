"""The vision judge on the identified model: one still's crank errors from the store's accepted geometric identification
(host/cal/geomstore.py sense.board, mech), with the interface of host/calrun/skipwatch.py Model (crank_error), so the vision companion
(host/camera/visionwork.py: Measure, Live, Follow, the skip watch) takes whichever the store holds.

    e = the encoder angles the camera implies (the plate's pose from the board alone, through the identified legs' IK) - q

The pose solve starts from the encoders' own pose (FK of q through the identified legs): the board's 3-fold twin never comes up, and the
solve starts within a degree or so of the answer. The same quantity as host/cal/geomsolve.py camera_cranks (pinned in tests/test_geomid.py)."""

from __future__ import annotations

import numpy as np

from host.cal import geomstore as GS

from host.emu import geomread
from space.scene import home_pose
from host.cal.stills import MIN_IDS
from host.sense import NotPlaceable


class GeomModel:
    def __init__(self, doc: dict, rig: dict):
        if not geomread.accepted(doc):
            raise ValueError("the store has no accepted geometric identification (geomfit.accepted)")
        self.vb, self.p = GS.board(doc, rig)
        self.ik = GS.ik(doc, rig)
        self.home = home_pose()

    @classmethod
    def from_store(cls, doc: dict, rig: dict) -> GeomModel:
        return cls(doc, rig)

    def crank_error(self, q: np.ndarray, ids: np.ndarray, px_raw: np.ndarray) -> tuple[np.ndarray, float]:
        """(e deg (6,): the camera-implied crank less the encoders', rms px of the residual at the camera's pose, in the model camera)."""
        e, rms, _ = self.judge(q, ids, px_raw)
        return e, rms

    def judge(self, q: np.ndarray, ids: np.ndarray, px_raw: np.ndarray) -> tuple[np.ndarray, float, np.ndarray]:
        """crank_error, and the plate's pose (mm, deg) the same estimate gives (host/sense/board.py VisionBoard.estimate: one estimator)."""
        from host.sense.board import BoardObs  # lazy: defers cv2/numba

        if len(ids) < MIN_IDS:  # (a still's minimum: 3 corners place a pose from a guess exactly, and their rms is then 0, never a check)
            raise NotPlaceable(f"{len(ids)} corners: a still is judged on {MIN_IDS} or more")
        q = np.asarray(q, float)
        obs = BoardObs(np.asarray(ids, int), np.asarray(px_raw, float).reshape(-1, 2))
        guess = self.ik.forward(q, guess=self.home, chord=False)  # (the identified IK reads encoder angles: kin/mech.py identified)
        pose, _ = self.vb.estimate(obs, self.p, guess)
        e = self.ik.reach(pose)[0] - q
        lens, cam0 = self.vb.lens(self.p), self.vb.cam0  # rms in the model camera's pixels, as skipwatch.Model's (TRUST_PX's basis)
        r = lens.to_model(self.vb.predict(pose, self.p, obs.ids), cam0) - lens.to_model(obs.raw, cam0)
        return np.degrees(e), float(np.sqrt(np.mean(r ** 2))), np.asarray(pose, float)
