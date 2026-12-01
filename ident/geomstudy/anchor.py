"""The camera's anchor (doc §8): where the zeros' common mode came from, and the camera put back on the machine the ruler measured.

The store's camera (board.model.cam) is skipwatch's baseline (rev 86): fitted with each rod's length free (board.model.rod_mm), and
those rods stand the plate ~8 mm above CAD's legs. Model B keeps CAD's legs and that camera, so its zeros take the offset up. The ruler
(the plate gap at home) agrees with CAD's legs and the store's zeros, so the camera is what moves:

    offset    per still: the camera's plate pose less the encoders' FK (CAD legs, the store's zeros): mean, sd, and the sd a pose-linear
              term leaves (constant -> a frame the camera carries; pose-dependent -> not)
    rods      the old rods' FK less CAD's at the same encoders: at home and over the stills (the offset's explanation)
    camera    the camera re-fitted to that machine (the 6 of the world-fixed camera; least squares on the pose differences), and the
              held-out cards before and after, on the store's zeros and no backlash
"""

from __future__ import annotations

from pathlib import Path

import numpy as np

from host.cal import geomfit as GF
from host.cal import geomsolve as ID
from host.cal import geomstore as GS
from host.emu import geomread
from host.cal.geomanchor import differences, refit
from kin.crank import CrankIK

from . import DATA, RECS
from . import data as D

def _rig():
    from .experiments import rig  # lazy: defers numba/scipy

    return rig()


def _stills(data: Path) -> dict[str, list]:
    _, rows, _ = GF.load(D.records(RECS, data))
    rows = [r for r in rows if len(r["ids"]) >= GF.MIN_CORNERS]
    return {"train": [GF.still(r) for r in rows if r["tag"] in ("train", "home")], "test": [GF.still(r) for r in rows if r["tag"] == "test"]}


def moved_by(ik: CrankIK, other: CrankIK, P: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(poses, other's FK less the pose) at the encoders `ik` reaches each pose of P with, of the poses other's FK converges at."""
    out = []
    for p in P:
        try:
            out.append((p, other.forward(ik.reach(p)[0], guess=p, chord=False) - p))
        except ValueError:  # (the FK's no-convergence: a pose near a leg's singularity, other's legs)
            continue
    return np.array([o[0] for o in out]), np.array([o[1] for o in out])


def stats(P: np.ndarray, d: np.ndarray) -> dict:
    A = np.c_[np.ones(len(P)), P - P.mean(0)]
    res = d - A @ np.linalg.lstsq(A, d, rcond=None)[0]
    return {"n": len(d), "mean": d.mean(0).round(3).tolist(), "sd": d.std(0).round(3).tolist(), "sd_pose_linear": res.std(0).round(3).tolist()}


def views(prob: ID.Problem, stills: list) -> tuple[dict, int]:
    """geomfit.views of every still whose camera pose the IK reaches (with its Jacobian's steps), and how many were not."""
    got, skipped = [], 0
    for s in stills:
        try:
            got.append(GF.views(prob, prob.values, [s]))
        except ValueError:  # (the store's camera puts some stills ~8 mm higher: past the reach at the box's top)
            skipped += 1
    return {k: np.concatenate([g[k] for g in got]) for k in got[0]}, skipped


def cards(vb, p: dict, rig: dict, doc: dict, st: dict) -> dict:
    """The train and test cards (geomfit.budget) and the test's region on CAD's legs, the store's zeros, no backlash, camera p; the
    stills left out (camera pose out of reach)."""
    prob = ID.Problem({"board": vb}, {"board": p, ID.MECH: {"legs": geomread.legs(doc), "zero": np.zeros(6), "lash": np.zeros(6)}}, [],
                      CrankIK(rig))
    (vt, nt), (vh, nh) = views(prob, st["train"]), views(prob, st["test"])
    return {"train": GF.budget(vt), "test": GF.budget(vh), "region": GF.region(prob.ik0, vh), "skipped": {"train": nt, "test": nh}}


def anchor(data: Path = DATA) -> dict:
    from host.calrun.skipwatch import with_rods  # lazy: defers cv2/numba
    from space.scene import home_pose

    rig, doc = _rig(), D.store(data)
    vb, p0 = GS.board(doc, rig)
    ik, st = CrankIK(rig), _stills(data)
    every = st["train"] + st["test"]
    rods = np.asarray(doc["board"]["model"]["rod_mm"], float)
    ikr, home = with_rods(CrankIK(rig), rods), home_pose()
    q_home = ik.reach(home)[0]
    P, d0 = differences(vb, p0, ik, every)
    Pr, by_rods = moved_by(ik, ikr, P)
    cam, hist = refit(vb, p0, ik, st["train"], iters=4)
    p1 = {**p0, "camera": cam}
    P1, d1 = differences(vb, p1, ik, every)
    return {"store_camera": np.asarray(p0["camera"], float).round(4).tolist(), "camera": cam.round(4).tolist(),
            "moved": (cam - p0["camera"]).round(3).tolist(), "refit_rms": hist,
            "offset": {"before": stats(P, d0), "after": stats(P1, d1)},
            "rods": {"rod_mm": rods.round(3).tolist(), "home": (ikr.forward(q_home, guess=home, chord=False) - home).round(3).tolist(),
                     "stills": stats(Pr, by_rods)},
            "cards": {"before": cards(vb, p0, rig, doc, st), "after": cards(vb, p1, rig, doc, st)}}
