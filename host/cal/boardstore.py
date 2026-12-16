"""What the vision fit writes into the calibration store, and only through CalStore.update: `lens` (actor
boardcal:lens), `board.selfcal` + `board.zero_proposal` (boardcal:selfcal), `board.model` (skipwatch:baseline), and the report-only
import of skip-baseline JSON (import:skip-baseline). The functions here are pure: section builders, the basis, the twin gate, and
the update functions CalStore runs on the document it has read under its lock."""

from __future__ import annotations

import hashlib
import json

from vision.intrinsics import LENS_GOOD, Intrinsics

TWIN_YAW_DEG = 5.0  # a board yawed more than this from where it was screwed down is the twin's case
ACTOR = {
    "lens": "boardcal:lens",
    "selfcal": "boardcal:selfcal",
    "model": "skipwatch:baseline",
    "import": "import:skip-baseline",
}
PARAMS = (
    "eye_x",
    "eye_y",
    "eye_z",
    "turn_x",
    "turn_y",
    "turn_z",
    "place_x",
    "place_y",
    "place_yaw",
    "scale",
)  # boardcal's p[:10]


FLATS = (
    0.0,
    120.0,
    -120.0,
)  # deg: a mounted board's yaw on the plate, by construction (its six Ø6 holes on the mounts' screw heads put
# x, y at 0 within the holes' 0.25 mm; which of the plate's three flats it was put on by is not known)


def same_board(a, b) -> bool:
    """Two Targets (vision/target.py) are one board when their printed layout is: the grid, the dictionary, the design square (which
    squares exist), the face; the measured square (a ruler's 15.05 for 15.0) and marker scale it, never make it another board."""
    return (a.squares, a.dictionary, a.plate, a.surface) == (b.squares, b.dictionary, b.plate, b.surface)


def mounted(m: dict, yaw: float = 0.0) -> dict:
    """The board model to use for `board.model` m: m itself when it is of the board camd tracks (host/sense/marker.py BOARD), else the
    mounted board with m's camera, on its screws at `yaw` (a flat), CAD's rods (12-05: the plate replaced the paper board, the store's model
    is the paper board's; the camera did not move). The one rule the host's camera (applied) uses."""
    from dataclasses import asdict  # lazy: dataclasses only

    from host.sense.marker import BOARD  # lazy: defers cv2
    from vision.target import PAPER_BOARD, Target  # lazy: defers cv2

    if same_board(Target(**(m.get("target") or asdict(PAPER_BOARD))), BOARD):
        return m
    return {**m, "board": [0.0, 0.0, float(yaw), 0.0], "rod_mm": [0.0] * 6, "target": asdict(BOARD), "mounted": True}


def canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"))


def lens_sha(intr: Intrinsics) -> str:
    """sha256 of the canonical {K, dist, size, through_cover}: the lens the fit used, whatever else the section says."""
    doc = {
        "K": intr.K.tolist(),
        "dist": intr.dist.ravel().tolist(),
        "size": list(intr.size),
        "through_cover": bool(intr.through_cover),
    }
    return hashlib.sha256(canonical(doc).encode()).hexdigest()


def lens_section(intr: Intrinsics, rec: str, at: str) -> dict:
    """The `lens` section: good iff rms <= LENS_GOOD."""
    return {
        **intr.to_json(),
        "quality": "good" if intr.rms <= LENS_GOOD else "warn",
        "sha": lens_sha(intr),
        "rec": rec,
        "at": at,
    }


def lens_of(doc: dict) -> Intrinsics:
    if "lens" not in doc:
        raise ValueError("no lens in the calibration store: run `boardcal lens <rec>` first")
    return Intrinsics.from_json(doc["lens"])


def basis_of(doc: dict) -> dict:
    """What a board fit is conditioned on: the store's rev and the host keys it depends on (turns, zero)."""
    return {"rev": int(doc.get("rev", 0)), "turns": list(doc.get("turns", [])), "zero": list(doc.get("zero", []))}


def twin_suspect(place_yaw_deg: float) -> bool:
    return abs(float(place_yaw_deg)) > TWIN_YAW_DEG


def params_of(p) -> dict:
    return {k: float(v) for k, v in zip(PARAMS, p, strict=True)}


def selfcal_sections(
    p,
    sd,
    rms: float,
    per: list[float],
    stills: int,
    recs: list[str],
    z_rad,
    z_sd_rad,
    lens_sha_: str,
    rig_sha: str,
    basis: dict,
    noise_px: float,
    at: str,
) -> tuple[dict, dict]:
    """(board.selfcal, board.zero_proposal): the camera, the board and the zeros, from one fit over every given recording."""
    params = params_of(p[:10])
    twin = twin_suspect(params["place_yaw"])
    selfcal = {
        "params": params,
        "sd": {k: float(v) for k, v in zip(PARAMS, sd[:10], strict=True)},
        "z_rad": [float(x) for x in z_rad],
        "z_sd_rad": [float(x) for x in z_sd_rad],
        "rms_px": float(rms),
        "per_still_px": [float(x) for x in per],
        "stills": int(stills),
        "recs": list(recs),
        "lens_sha": lens_sha_,
        "rig_sha": rig_sha,
        "basis": basis,
        "twin_suspect": twin,
        "noise_px": float(noise_px),
        "noise_label": "corner noise (per still, px), not ball noise",
        "at": at,
    }
    proposal = {
        "z_rad": [float(x) for x in z_rad],
        "sd_rad": [float(x) for x in z_sd_rad],
        "from_rev": basis["rev"],
        "basis": basis,
        "applied_rev": None,
        "twin_suspect": twin,
    }
    return selfcal, proposal


def set_lens(doc: dict, lens: dict, step: dict) -> None:
    doc["lens"] = lens
    doc.setdefault("steps", {})["lens"] = step


def set_selfcal(doc: dict, selfcal: dict, proposal: dict, target: dict, step: dict) -> None:
    board = doc.setdefault("board", {})
    board["target"], board["selfcal"], board["zero_proposal"] = target, selfcal, proposal
    if isinstance(
        board.get("model"), dict
    ):  # a model fitted before this selfcal no longer matches the camera it was for
        board["model"]["stale"] = f"selfcal@rev {int(doc.get('rev', 0)) + 1}"
    doc.setdefault("steps", {})["board"] = step


def set_model(doc: dict, model: dict, step: dict) -> None:
    doc.setdefault("board", {})["model"] = model
    doc.setdefault("steps", {})["baseline"] = step
