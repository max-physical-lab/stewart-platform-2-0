"""The vision judge on the identified model: one still's crank errors from the store's accepted geometric identification
(host/cal/geomstore.py sense.board, mech), with the interface of host/calrun/skipwatch.py Model (crank_error), so the vision companion
(host/camera/visionwork.py: Measure, Live, Follow, the skip watch) takes whichever the store holds.

    e = the encoder angles the camera implies (the plate's pose from the board alone, through the identified legs' IK) - q

The camera measures the plate's pose by itself: the encoders are only one of its starts. The solve tries, in order, the encoders' own pose (FK of
q through the identified legs: the board's 3-fold twin never comes up, and it starts within a degree or so of the answer), the home pose (the
plate rests near it, and the reads need not have a pose: legs a turn off each have none), and a PnP from nothing; the first whose residual is
trusted (host/cal/skiprule.py TRUST_PX) is the pose, else the one with the least. So a machine the reads cannot place (the 2026-11-29 incident:
every leg a turn off, FK raises) is judged all the same, and e = reach(pose) - q names the legs whose turn is wrong. The same quantity as
host/cal/geomsolve.py camera_cranks (pinned in tests/test_geomid.py)."""

from __future__ import annotations

import numpy as np

from host.cal import geomstore as GS
from host.cal.skiprule import TRUST_PX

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
        best = None
        for guess in self._starts(q):
            try:
                pose, _ = self.vb.estimate(obs, self.p, guess)
            except NotPlaceable:  # (no PnP start from these corners: the other starts stand)
                continue
            rms = self._rms(pose, obs)
            if np.isfinite(rms) and (best is None or rms < best[1]):
                best = (pose, rms)
            if rms <= TRUST_PX:
                break
        if best is None:
            raise NotPlaceable(f"{len(ids)} corners place no pose")
        pose, rms = best
        angles, reached = self.ik.reach(pose)
        if not reached.all():  # (skipwatch.Model.camera_pose's check: no leg reaches a plate on another flat of the board's turned pose, whatever its rms)
            raise NotPlaceable(f"no leg reaches the pose the {len(ids)} corners give (leg {', '.join(map(str, np.flatnonzero(~reached)))})")
        return np.degrees(angles - q), rms, np.asarray(pose, float)

    def _starts(self, q: np.ndarray):
        """The pose estimate's starts, in order (the module): the reads' FK when it has a pose, home, None (a PnP from nothing)."""
        if np.isfinite(q).all():  # (a leg with no read: the camera alone places the plate)
            try:
                yield self.ik.forward(q, guess=self.home)  # (the identified IK reads encoder angles: kin/mech.py identified)
            except ValueError:  # (no pose fits these reads: legs a turn off)
                pass
        yield self.home
        yield None

    def _rms(self, pose: np.ndarray, obs) -> float:
        """The residual's rms at `pose`, in the model camera's pixels, as skipwatch.Model's (TRUST_PX's basis)."""
        lens, cam0 = self.vb.lens(self.p), self.vb.cam0
        r = lens.to_model(self.vb.predict(pose, self.p, obs.ids), cam0) - lens.to_model(obs.raw, cam0)
        return float(np.sqrt(np.mean(r**2)))
