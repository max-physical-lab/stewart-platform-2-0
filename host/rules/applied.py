"""calibration JSON -> the parameters the host uses: the one place.

    ap = Applied.load(path)
    cam = ap.camera(Camera(rig))       # the camera the host reads frames with: the board's model, else the rig's

What the file does not hold stays the nominal model. The leg table and signs (`legmap`, `sign`) are the firmware's: not applied here.
Nothing here imports plant.camera at the top (it loads mujoco): the camera and lens models are imported where they are used.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from host.emu import geomread


TAU_NOMINAL = 0.020  # s: the camera latency assumed until one is measured (plant/sensor.py CameraSpec). Applied.latency applies it
# What applies a store write to the real machine: a session reads the store when it opens and never again, so only a new session takes it (#924).
APPLY_NEXT = (
    "takes effect at the hub's next session (a session reads the store when it opens): release the drives (`power release`), then restart the "
    "real hub on felix with `sh deploy/deploy-felix.sh real main` (its switch kickstarts com.stewart2.real)"
)


def ball_latency_of(doc: dict) -> float | None:
    """The ball head's stamp lag (s) a calibration store holds (`latency.ball`, the lamp at the ball profile), or None: not measured.
    The board stream's (`latency_of`) is another camera mode's measurement and is never used for it (#1056)."""
    ball = (doc.get("latency") or {}).get("ball") or {}
    return None if ball.get("tau_use") is None else float(ball["tau_use"])


def latency_of(doc: dict) -> tuple[float, float] | None:
    """The board stream's camera latency a calibration store holds -> (tau s, its 1σ s; NaN when none is stated), or None: not measured. One store: `latency`,
    written by the lamp (host/calrun/caladopt.py); `tau_use` is the value applied."""
    lat = doc.get("latency")
    if isinstance(lat, dict) and lat.get("tau_use") is not None:
        sd = lat.get("sd")
        return float(lat["tau_use"]), float(sd) if isinstance(sd, (int, float)) and not isinstance(
            sd, bool
        ) else math.nan
    return None


@dataclass(frozen=True)
class Applied:
    zero: np.ndarray | None = None  # crank rad: the encoders' zero (the vision zero), as the log of a start says it
    tau: float | None = None  # s: the latency the host stamps board frames with (`latency.tau_use`)
    ball_tau: float | None = None  # s: the ball head's stamp lag (`latency.ball`)
    model: dict | None = None  # board.model, when it is neither stale nor a twin's case
    lens: dict | None = None  # the lens section the model was fitted through (vision/intrinsics json)
    geom: dict | None = (
        None  # the accepted geometric identification's sections {sense, mech, geomfit} (host/cal/geomstore.py): the legs the
    )
    # host drives and the vision judge reads (`legs_ik`); None: CAD's
    stickers: dict | None = (
        None  # where the plate's stickers are (host/cal/stickerfit.py, geomstore.stickers): the judge places the plate by them with the board off (#1030)
    )
    rev: int | None = (
        None  # the store's rev these sections were read at (`cal status`'s applied rev: a write after it leaves the file ahead)
    )

    @classmethod
    def load(cls, path, log=None) -> Applied:
        """From the calibration store's file (a missing file: nothing is applied); `log` (an EventLog)
        gets what is applied, once."""
        path = Path(path)
        if not path.exists():
            return cls()
        ap = cls._flat(json.loads(path.read_text()))
        if log is not None:
            log.add("applied", text=ap.describe())
        return ap

    @classmethod
    def of_store(cls, doc: dict | None) -> Applied:
        """A hub's store given as its document (a record's own: host/tapes/pins.py); None, a run that had none: nothing is applied."""
        return cls() if doc is None else cls._flat(doc)

    @classmethod
    def _flat(cls, doc: dict) -> Applied:
        """Its zero, its identification, and its camera: the board's model with its lens, the camera the vision judge reads the same
        store with (boardstore.mounted, as `camera` below). Without it Balance read the ball with the CAD's camera, 240 deg off about
        its axis on REAL (2026-12-12)."""
        model = (doc.get("board") or {}).get("model")
        lens = doc.get("lens")
        ok = (
            isinstance(model, dict)
            and isinstance(lens, dict)
            and not model.get("stale")
            and not model.get("twin_suspect")
        )
        lat = latency_of(
            doc
        )  # (the camera's latency, the lamp's or the vision's; else the frames are stamped at their arrival)
        z = _zero_of(
            doc
        )  # (the encoders' zero: the vision zero's record, host/camera/visionzero.py, which REAL trims by)
        has_zero = z is not None and bool(z.any())
        return cls(
            zero=z if has_zero else None,
            geom=_geom_of(doc),
            stickers=doc.get("stickers"),
            model=model if ok else None,
            lens=lens if ok else None,
            tau=None if lat is None else lat[0],
            ball_tau=ball_latency_of(doc),
            rev=doc.get("rev"),
        )

    # the host
    def legs_ik(self, rig: dict):
        """The IK of the legs the host drives: the identified ones (host/cal/geomstore.py ik: zeros and backlash, encoder angles in and
        out) when the store's identification is accepted, else None (the host keeps CAD's)."""
        if self.geom is None:
            return None
        from host.cal import geomstore as GS  # lazy: keeps host.server startup unchanged

        return GS.ik(self.geom, rig)

    def camera(self, cam):
        """The camera the host reads frames with. The board's model (lens, then the pose the board's fit found, built as
        BoardCal.of_baseline builds it) when it is applied; else the rig's own."""
        from host.cal.boardfit import BoardCal  # plant.camera: mujoco  # lazy: defers cv2/numba

        intr = self._board_lens()
        if self.model is not None and intr is not None:
            from host.cal.boardstore import mounted  # lazy: defers cv2

            m = mounted(self.model)  # (a new board on the plate: the camera through its slabs, boardstore.mounted)
            return BoardCal.of_baseline(
                m["cam"], m["board"], m["rms_px"], m["stills"], m.get("target"), intr.through_cover
            ).camera(cam)
        return cam

    def _board_lens(self):
        """The lens the board's model was fitted through (None unless both the model and its lens are applied)."""
        from vision.intrinsics import Intrinsics  # lazy: defers cv2

        return None if self.model is None or self.lens is None else Intrinsics.from_json(self.lens)

    def pixel_map(self, cam):
        """The detector's pixels -> the model's ideal pixels for the rig's `cam` (identity unless the board's lens is
        applied). The detector's convention is the model's (pixel i covers [i, i+1): vision/detect.py); `to_model`
        takes OpenCV's (centered at i), so the half pixel comes off here, the one place the ball's pixel meets the
        lens. Corners (OpenCV's own) go through `to_model` directly and are not shifted."""
        from vision.intrinsics import to_model  # lazy: defers cv2

        intr = self._board_lens()
        if intr is None:
            return lambda px: px
        return lambda px: to_model(intr, np.asarray(px, float) - 0.5, cam)

    @property
    def latency(self) -> float:
        """s: what the host takes the camera's latency to be: the measured one, else TAU_NOMINAL. REAL and SIM read it here (#816)."""
        return TAU_NOMINAL if self.tau is None else self.tau

    @property
    def ball_latency(self) -> float:
        """s: the ball head's stamp lag: the measured one, else TAU_NOMINAL."""
        return TAU_NOMINAL if self.ball_tau is None else self.ball_tau

    def describe(self) -> str:
        z = "-" if self.zero is None else " ".join(f"{x:+.3f}" for x in np.degrees(self.zero))
        rows = [
            f"homing offsets (deg)   {z}",
            f"camera                 {'board model' if self.model else 'rig'}  latency {self.tau}",
            f"legs                   {_legs_text(self.geom)}",
        ]
        return "\n".join(rows)


def _zero_of(doc: dict) -> np.ndarray | None:
    """The store's `zero` (crank rad, six finite numbers), or None when it is not that."""
    try:
        z = np.asarray(doc.get("zero", ()), float)
    except (TypeError, ValueError):
        return None
    return z if z.shape == (6,) and bool(np.isfinite(z).all()) else None


def _geom_of(doc: dict) -> dict | None:
    """The store's accepted geometric identification's sections (host/cal/geomstore.py), or None."""
    return {k: doc.get(k) for k in (geomread.SENSE, geomread.MECH, geomread.FIT)} if geomread.accepted(doc) else None


def _legs_text(geom: dict | None) -> str:
    if geom is None:
        return "CAD"
    fit = geom.get("geomfit") or {}
    cad = fit.get("cad") or {}
    reg = fit.get("region") or {}
    card = (reg.get("cards") or {}).get(str(reg.get("rho"))) or {}
    return (
        f"identified ({','.join(fit.get('recs') or [])} {fit.get('at')}: crank tip p95 {_tip95(card)} mm within {reg.get('rho')} of "
        f"home, {_tip95(fit.get('held_out') or {})} mm over the box; {cad.get('max_mm')} mm from CAD"
        f"{'; the motion space wants recertifying on them' if cad.get('recertify') else ''})"
    )


def _tip95(card: dict):
    return (card.get("tip_mm") or [None] * 2)[1]
