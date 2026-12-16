"""The geometric identification's sections of the calibration store (the retired fit wrote them as actor `ident:geom`; they are read only), and the
starting values a fit or a design reads from the store. Pure.

    sense.board   the vision source's blocks (host/sense/board.py), each absolute, with what the fit saw:
                  target {squares, square, marker, surface, dictionary}, through_cover, lens {K, dist} (the correction folded in),
                  camera [6] (eye mm, turn deg about the rig's camera through the slabs), map [3N] (mm), place [3] (x, y mm, yaw deg)
    mech          legs [66] (kin/mech.py NAMES per leg, mm and rad, each crank's zero in its leg's z), names, lash [6] (each drive's
                  backlash, rad: kin/lash.py; absent: none), lash_band (kin/lash.py BAND it was fitted with)
    geomfit       how they were made: recs, stills, the held-out scorecard (the retired fit's budget), px rms, `accepted`,
                  rig_sha, code, at; a consumer (Follow, the skip watch, the host's IK) reads sense/mech only when accepted

Where there is no sense.board yet, the start is the store's `lens` (the hand-held calibration) and the board model the vision fit wrote
(board.model: cam, board, target); the map and the legs start at zero (CAD)."""

from __future__ import annotations

import json
from dataclasses import asdict

import numpy as np

from host.emu.geomread import FIT, MECH, SENSE, legs, lash


def tracked():
    """The board camd tracks now (host/sense/marker.py BOARD): what a new record's stills see."""
    from host.sense.marker import BOARD  # lazy: defers cv2

    return BOARD


def target_json(t) -> dict:
    """A Target (vision/target.py) as the store and a record's header keep it (target_of reads it back)."""
    return {k: (list(v) if isinstance(v, tuple) else v) for k, v in asdict(t).items()}


def target_of(doc: dict):
    """The board's Target (vision/target.py): sense.board's, else board.model's, else the paper board (a store older than the stored target)."""
    from vision.target import PAPER_BOARD, Target  # cv2: loaded with the vision model  # lazy: defers cv2

    t = doc.get(SENSE, {}).get("board", {}).get("target") or doc.get("board", {}).get("model", {}).get("target")
    return Target(**t) if t else PAPER_BOARD


def through_cover(doc: dict) -> bool:
    b = doc.get(SENSE, {}).get("board")
    if b is not None:
        return bool(b["through_cover"])
    return bool(doc.get("lens", {}).get("through_cover", True))


def lens_of(doc: dict):
    """The stored lens (host/sense/lens.py Lens): sense.board's (a fit's), else the hand-held calibration's `lens` section."""
    from host.sense.lens import Lens  # lazy: defers cv2
    from host.cal.boardstore import lens_of as hand_held  # lazy: defers cv2

    b = doc.get(SENSE, {}).get("board")
    return Lens.from_json(b["lens"]) if b is not None else Lens.of(hand_held(doc))


def board(doc: dict, rig: dict, target=None):
    """(VisionBoard, its values) as the store has them: a lens correction of zero on the stored lens. `target`: the board the stills saw
    (geomrec's header); another than the store's (a new board on the plate) keeps the lens and the camera, its map at zero and its place
    unknown (zeros: `seed_place` finds it from stills)."""
    from host.cal.boardstore import same_board  # lazy: defers cv2
    from host.sense.board import VisionBoard  # lazy: defers cv2/numba

    stored = target_of(doc)
    vb = VisionBoard(rig, stored if target is None else target, lens_of(doc), through_cover(doc))
    p = vb.zeros()
    if target is not None and not same_board(target, stored):
        p["camera"] = np.array(doc[SENSE]["board"]["camera"] if SENSE in doc else doc["board"]["model"]["cam"], float)
        return vb, p
    b = doc.get(SENSE, {}).get("board")
    if b is not None:
        p["camera"], p["map"], p["place"] = (np.array(b[k], float) for k in ("camera", "map", "place"))
        if len(p["map"]) != 3 * vb.n:
            raise ValueError(
                f"sense.board.map: {len(p['map'])} entries for a target of {vb.n} corners (the target changed: refit)"
            )
    elif isinstance(m := doc.get("board", {}).get("model"), dict):
        p["camera"], p["place"] = np.array(m["cam"], float), np.array(m["board"][:3], float)
    return vb, p


def sticker_board(doc: dict, rig: dict):
    """(VisionBoard, its values) of the plate's stickers (vision/stickers.py STICKERS: ids and size, no layout) before a fit: the board's second
    target, with the board's lens and camera (`board`), no placement, and the map (each corner's place on the plate) unknown at zero. What
    host/cal/stickerfit.py fits the map of; nothing else may estimate with it."""
    from host.sense.board import VisionBoard  # lazy: defers cv2/numba
    from vision.stickers import STICKERS  # lazy: defers cv2

    vb0, p0 = board(doc, rig)
    vb = VisionBoard(rig, STICKERS, vb0.lens0, vb0.through_cover)
    return vb, {**vb.zeros(), "lens": p0["lens"], "camera": p0["camera"]}


def stickers(doc: dict, rig: dict):
    """(VisionBoard, its values) of the plate's stickers as fitted: `sticker_board` with the stored map (`stickers.map`, host/cal/stickerfit.py).
    ValueError: no fit stored (the stickers place nothing until the board has measured them), or one for another print than STICKERS (refit)."""
    from vision.stickers import STICKERS  # lazy: defers cv2

    s = doc.get("stickers")
    if not isinstance(s, dict):
        raise ValueError(
            "stickers not yet fitted: run the board fit with the board on (uv run python -m host.cal.stickerfit <recording>)"
        )
    if s.get("target") != json.loads(json.dumps(target_json(STICKERS))):  # (as the store holds it: a JSON round trip)
        raise ValueError(
            "stickers.map: fitted for other stickers than vision/stickers.py STICKERS (refit: uv run python -m host.cal.stickerfit <recording>)"
        )
    vb, p = sticker_board(doc, rig)
    p["map"] = np.array(s["map"], float)
    if len(p["map"]) != 3 * vb.n:
        raise ValueError(f"stickers.map: {len(p['map'])} entries for {vb.n} corners (refit)")
    return vb, p


def seed_place(vb, p: dict, poses, obs) -> tuple[np.ndarray, float]:
    """(place [x, y mm, yaw deg], px rms): the board's placement that best explains stills at known plate poses (`poses`, mm/deg, from
    the encoders; `obs`: (ids, raw px) each), the camera held, started from each of the plate's flats (boardstore.FLATS) and the best kept.
    The extra starts are a guard: a single start at 0° already reaches a board mounted at ±120° (docs/geometric-identification.md §12)."""
    from scipy.optimize import least_squares  # lazy: defers scipy

    from host.cal.boardstore import FLATS  # lazy: defers cv2

    def r(x):
        q = {**p, "place": x}
        return np.concatenate(
            [(vb.predict(pose, q, ids) - raw).ravel() for pose, (ids, raw) in zip(poses, obs, strict=True)]
        )

    best = min((least_squares(r, [0.0, 0.0, y]) for y in FLATS), key=lambda s: s.cost)
    x = best.x.copy()
    x[2] = (x[2] + 180.0) % 360.0 - 180.0
    return x, float(np.sqrt(np.mean(best.fun**2)))


def ik(doc: dict, rig: dict):
    """The legs a store's identification describes, encoder angles in and out (kin/mech.py identified): the host's (host/rules/applied.py
    legs_ik) and the judge's (host/cal/geomjudge.py)."""
    from kin import mech as MK  # lazy: defers numba
    from kin.crank import CrankIK  # lazy: defers numba

    return MK.identified(CrankIK(rig), {"legs": legs(doc), "lash": lash(doc)})


def sections(vb, p: dict, d, fit: dict, lash=None) -> dict:
    """{sense, mech, geomfit} for a fit's values (the lens correction folded into the lens: host/sense/board.py fold)."""
    from kin import mech as MK  # lazy: defers numba

    vb1, p1 = vb.fold(p)
    sense = {
        "board": {
            "target": target_json(vb1.target),
            "through_cover": bool(vb1.through_cover),
            "lens": vb1.lens0.to_json(),
            **{k: np.asarray(p1[k], float).tolist() for k in ("camera", "map", "place")},
        }
    }
    from kin import lash as LA  # lazy: defers numba

    mech = {"legs": np.asarray(d, float).tolist(), "names": list(MK.NAMES)}
    if lash is not None:
        mech |= {"lash": np.asarray(lash, float).tolist(), "lash_band": LA.BAND}
    return {SENSE: sense, MECH: mech, FIT: fit}
