"""The geometric identification's sections of the calibration store (written by host/cal/geomfit.py, actor `ident:geom`), and the
starting values a fit or a design reads from the store. Pure but for `write` (CalStore.update).

    sense.board   the vision source's blocks (host/sense/board.py), each absolute, with what the fit saw:
                  target {squares, square, marker, surface, dictionary}, through_cover, lens {K, dist} (the correction folded in),
                  camera [6] (eye mm, turn deg about the rig's camera through the slabs), map [3N] (mm), place [3] (x, y mm, yaw deg)
    mech          legs [66] (kin/mech.py NAMES per leg, mm and rad), names
    geomfit       how they were made: recs, stills, held-out crank errors (deg), px rms, `accepted` (host/cal/geomfit.py ACCEPT),
                  rig_sha, code, at; a consumer (Follow, the skip watch, the host's IK: plan S6) reads sense/mech only when accepted

Where there is no sense.board yet, the start is the store's `lens` (the hand-held calibration) and the board model the vision fit wrote
(board.model: cam, board, target); the map and the legs start at zero (CAD)."""

from __future__ import annotations

from dataclasses import asdict

import numpy as np

ACTOR = "ident:geom"
SENSE, MECH, FIT = "sense", "mech", "geomfit"


def target_of(doc: dict):
    """The board's Target (vision/target.py): sense.board's, else board.model's, else the default."""
    from vision.target import Target  # cv2: loaded with the vision model

    t = doc.get(SENSE, {}).get("board", {}).get("target") or doc.get("board", {}).get("model", {}).get("target")
    return Target(**t) if t else Target()


def through_cover(doc: dict) -> bool:
    b = doc.get(SENSE, {}).get("board")
    if b is not None:
        return bool(b["through_cover"])
    return bool(doc.get("lens", {}).get("through_cover", True))


def lens_of(doc: dict):
    """The stored lens (host/sense/lens.py Lens): sense.board's (a fit's), else the hand-held calibration's `lens` section."""
    from host.sense.lens import Lens
    from host.cal.boardstore import lens_of as hand_held

    b = doc.get(SENSE, {}).get("board")
    return Lens.from_json(b["lens"]) if b is not None else Lens.of(hand_held(doc))


def board(doc: dict, rig: dict):
    """(VisionBoard, its values) as the store has them: a lens correction of zero on the stored lens."""
    from host.sense.board import VisionBoard

    vb = VisionBoard(rig, target_of(doc), lens_of(doc), through_cover(doc))
    p = vb.zeros()
    b = doc.get(SENSE, {}).get("board")
    if b is not None:
        p["camera"], p["map"], p["place"] = (np.array(b[k], float) for k in ("camera", "map", "place"))
        if len(p["map"]) != 3 * vb.n:
            raise ValueError(f"sense.board.map: {len(p['map'])} entries for a target of {vb.n} corners (the target changed: refit)")
    elif isinstance(m := doc.get("board", {}).get("model"), dict):
        p["camera"], p["place"] = np.array(m["cam"], float), np.array(m["board"][:3], float)
    return vb, p


def legs(doc: dict) -> np.ndarray:
    from kin import mech as MK  # (kin.crank's numba kernels: not for a reader of `accepted` alone)

    m = doc.get(MECH)
    if m is None:
        return np.zeros(6 * MK.NL)
    if list(m.get("names", MK.NAMES)) != list(MK.NAMES):
        raise ValueError(f"mech.names {m.get('names')}: this code's are {MK.NAMES}")
    return np.array(m["legs"], float)


def accepted(doc: dict) -> bool:
    return bool(doc.get(FIT, {}).get("accepted"))


def sections(vb, p: dict, d, fit: dict) -> dict:
    """{sense, mech, geomfit} for a fit's values (the lens correction folded into the lens: host/sense/board.py fold)."""
    from kin import mech as MK

    vb1, p1 = vb.fold(p)
    tgt = {k: (list(v) if isinstance(v, tuple) else v) for k, v in asdict(vb1.target).items()}
    sense = {"board": {"target": tgt, "through_cover": bool(vb1.through_cover), "lens": vb1.lens0.to_json(),
                       **{k: np.asarray(p1[k], float).tolist() for k in ("camera", "map", "place")}}}
    return {SENSE: sense, MECH: {"legs": np.asarray(d, float).tolist(), "names": list(MK.NAMES)}, FIT: fit}


def write(store, secs: dict, reason: str) -> dict:
    """The sections into the store as one new rev (CalStore.update, actor ident:geom)."""

    def fn(doc: dict) -> None:
        doc.update(secs)
    return store.update(ACTOR, reason, fn)
