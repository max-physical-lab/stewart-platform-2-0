"""calibration JSON -> the parameters the host uses: the one place (docs/bringup.md "Runbook").

    ap = Applied.load(path)
    ap.trim(host)                      # homing offsets -> Host.cal / Host.trim
    cam = ap.camera(Camera(rig))       # the camera the host reads frames with: the board's model, else the camera step's delta
    kf = ap.kf_noise(cam)              # the measured noise as the ball's Kalman filter wants it, or None

Only what a step has FITTED (status `done`, host/cal/calfile.py) is applied; the rest stays the nominal model and is named in
`placeholders()` with why, so a sim that is refit and validated is never mistaken for one that is not. The sim's builders are in
ident/sim.py (`world_of`). The leg table and signs (`legmap`, `sign`) are the firmware's: not applied here.
Nothing here imports plant.camera at the top (it loads mujoco): the camera and lens models are imported where they are used.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from host.cal.calfile import CalFile
from host.cal.calfile import STEPS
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


# placeholder -> (the step that replaces it, what it stands for). `None`: nothing built replaces it yet (an open item).
PLACEHOLDERS = {
    "encoder zero error": ("zero", "0 (an uncalibrated plate stands 0.5-1 deg off level)"),
    "drive kp, kv, td, J0, ceilings": ("servo", "the bench-fitted SERVO42D (hw/servo.py)"),
    "camera latency": ("latency", "20 ms (plant/sensor.py CameraSpec)"),
    "camera pose, focal scale, principal point": ("camera", "the rig's pinhole (rig.json camera)"),
    "camera noise": ("camera", "0.3 px"),
    "leg table and signs signed off": ("legmap", "the CAD's order"),
    "rolling dead band (level.FLOOR)": (
        None,
        "0.03 deg assumed [open] 8 #4: a tilt ladder of 0.05-0.2 deg on the real ball",
    ),
    "back-drive friction, belt compliance, plate mass": (None, "0 / CAD [open] 8 #6: not extracted from the logs yet"),
    "lens distortion, acrylic index and thickness": (None, "a distortion-free pinhole + the rig's slabs [open] 8 #9"),
    "rim cameras: mounts (jig fit)": (None, "the CAD's [open] 8 #8, H1/H2: no rim cameras or jig on the machine"),
    "tennis contact time, C_d": (None, "literature (hw/ball.py) [open] bringup 5.2"),
    "camera ball-diameter noise": (None, "0.5 px / the 5/3 ratio: markers cannot measure the ball's apparent diameter"),
}


@dataclass(frozen=True)
class Applied:
    zero: np.ndarray | None = None  # crank rad: the host's trim (the `zero` step: the vision zero)
    cam_delta: np.ndarray | None = None  # (9,) eye mm, turn deg, focal scale, principal point px (the camera step)
    tau: float | None = None  # s: the latency the host stamps board frames with (the latency step's tau_use)
    ball_tau: float | None = None  # s: the ball head's stamp lag (`latency.ball`)
    noise_px: float | None = None  # px: the camera step's measured noise
    servo: dict | None = None  # {"kp", "kv", "td"} absolute, the plant's
    j0: float | None = None
    balls: dict | None = None  # name -> the fit's record (3417ee79^:returning/fit.py)
    wall: dict | None = None
    model: dict | None = None  # board.model, when the baseline is done and the model is neither stale nor a twin's case
    lens: dict | None = None  # the lens section the model was fitted through (vision/intrinsics json)
    geom: dict | None = (
        None  # the accepted geometric identification's sections {sense, mech, geomfit} (host/cal/geomstore.py): the legs the
    )
    # host drives and the vision judge reads (`legs_ik`); None: CAD's
    stickers: dict | None = (
        None  # where the plate's stickers are (host/cal/stickerfit.py, geomstore.stickers): the judge places the plate by them with the board off (#1030)
    )
    done: tuple = ()  # the steps whose results are in here
    rev: int | None = (
        None  # the store's rev these sections were read at (`cal status`'s applied rev: a write after it leaves the file ahead)
    )

    @classmethod
    def load(cls, path, log=None) -> Applied:
        """From the calibration store's file (a missing file: nothing is applied, every value is a placeholder); `log` (an EventLog)
        gets what is applied, once."""
        if isinstance(path, CalFile):
            f = path
        else:
            path = Path(path)
            if not path.exists():
                return cls()
            if (
                kind := _kind(path)
            ) is None:  # a flat file (the hubs' store: host/link/calmodel.py's, no bring-up steps)
                ap = cls._flat(json.loads(path.read_text()))
                if log is not None:
                    log.add("applied", text=ap.describe())
                return ap
            f = CalFile(path, kind)
        ap = cls._from(f)
        if log is not None:
            log.add("applied", text=ap.describe())
        return ap

    @classmethod
    def of_store(cls, doc: dict | None) -> Applied:
        """A hub's store given as its document (a record's own: host/tapes/pins.py); None, a run that had none: nothing is applied."""
        return cls() if doc is None else cls._flat(doc)

    @classmethod
    def _flat(cls, doc: dict) -> Applied:
        """A flat store: its zero, its identification, and its camera: the board's model with its lens, the camera the vision judge reads the same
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
            done=("zero",) if has_zero else (),
            rev=doc.get("rev"),
        )

    @classmethod
    def _from(cls, f) -> Applied:
        d = f.data
        ok = {
            s for s in STEPS if f.status(s) == "done"
        }  # (the store's other steps, e.g. baseline, are not bring-up steps)
        pick = lambda step, key: d.get(key) if step in ok else None
        sv = pick("servo", "servo")
        cam, lat = pick("camera", "camera"), pick("latency", "latency")
        z = d.get("zero") if "zero" in ok else None
        rally, balls = None, None  # (ball and wall fits: no step produces them since the ball modes left)
        geom = _geom_of(d)
        bm = (d.get("board") or {}).get("model")
        base = (d.get("steps") or {}).get("baseline", {}).get("status") == "done"
        model_ok = base and isinstance(bm, dict) and not bm.get("stale") and not bm.get("twin_suspect")
        return cls(
            zero=None if z is None else np.asarray(z, float),
            cam_delta=None if cam is None else np.asarray(cam["delta"], float),
            tau=None if lat is None else lat["tau_use"],
            ball_tau=ball_latency_of(d),
            noise_px=None if cam is None else cam["noise_px"],
            servo=None if sv is None else {k: sv[k] for k in ("kp", "kv", "td")},
            j0=None if sv is None else sv["j0"],
            balls=balls or None,
            wall=None if rally is None else rally["wall"],
            model=bm if model_ok else None,
            lens=d.get("lens") if model_ok else None,
            geom=geom,
            stickers=d.get("stickers"),
            done=tuple(sorted(ok)),
            rev=d.get("rev"),
        )

    # the host
    def legs_ik(self, rig: dict):
        """The IK of the legs the host drives: the identified ones (host/cal/geomstore.py ik: zeros and backlash, encoder angles in and
        out) when the store's identification is accepted, else None (the host keeps CAD's)."""
        if self.geom is None:
            return None
        from host.cal import geomstore as GS  # lazy: keeps host.server startup unchanged

        return GS.ik(self.geom, rig)

    def trim(self, host) -> None:
        if self.zero is not None:
            host.cal = self.zero.copy()
            host.trim = self.zero.copy()

    def camera(self, cam):
        """The camera the host reads frames with. The board's model (lens, then the pose the board's fit found, built as
        BoardCal.of_baseline builds it) when it is applied; else the camera step's delta; else the rig's own."""
        from host.cal.boardfit import BoardCal  # plant.camera: mujoco  # lazy: defers cv2/numba
        from host.sense.geometry import moved  # lazy: defers cv2/numba

        intr = self._board_lens()
        if self.model is not None and intr is not None:
            from host.cal.boardstore import mounted  # lazy: defers cv2

            m = mounted(self.model)  # (a new board on the plate: the camera through its slabs, boardstore.mounted)
            return BoardCal.of_baseline(
                m["cam"], m["board"], m["rms_px"], m["stills"], m.get("target"), intr.through_cover
            ).camera(cam)
        return cam if self.cam_delta is None else moved(cam, self.cam_delta)

    def _board_lens(self):
        """The lens the board's model was fitted through (None unless both the model and its lens are applied)."""
        from vision.intrinsics import Intrinsics  # lazy: defers cv2

        return None if self.model is None or self.lens is None else Intrinsics.from_json(self.lens)

    def pixel_map(self, cam):
        """raw pixels -> the model's ideal pixels for the rig's `cam` (identity unless the board's lens is applied)."""
        from vision.intrinsics import to_model  # lazy: defers cv2

        intr = self._board_lens()
        if intr is None:
            return lambda px: px
        return lambda px: to_model(intr, px, cam)

    @property
    def latency(self) -> float:
        """s: what the host takes the camera's latency to be: the measured one, else TAU_NOMINAL. REAL and SIM read it here (#816)."""
        return TAU_NOMINAL if self.tau is None else self.tau

    @property
    def ball_latency(self) -> float:
        """s: the ball head's stamp lag: the measured one, else TAU_NOMINAL."""
        return TAU_NOMINAL if self.ball_tau is None else self.ball_tau

    def stamp(self, true_latency: float) -> float:
        """The exposure stamps are off by this much (s): the camera's true latency less what the host takes it to be."""
        return true_latency - self.latency

    def kf_noise(self, cam):
        """control.estimator.KFSpec with the camera step's noise, px → mm at the plate by the pinhole (mm per px = distance / f),
        or None when the camera step has not measured it (the caller keeps its defaults)."""
        from control.estimator import KFSpec  # balance: mujoco  # lazy: defers numba

        if self.noise_px is None:
            return None
        plate = cam.center + np.array([0.0, 0.0, cam.plate_top])
        dist = float(np.linalg.norm(cam.eye - plate))
        return KFSpec(meas_mm=float(self.noise_px) * dist / cam.f)

    def placeholders(self) -> dict[str, str]:
        """What is still the nominal model, and why: {name: the value it stands for}."""
        out = {}
        for k, (step, what) in PLACEHOLDERS.items():
            if step is None or step not in self.done:
                out[k] = what if step is None else f"{what} (step {step} not done)"
        return out

    def describe(self) -> str:
        z = "-" if self.zero is None else " ".join(f"{x:+.3f}" for x in np.degrees(self.zero))
        rows = [
            f"homing offsets (deg)   {z}",
            f"camera                 {'board model' if self.model else 'rig' if self.cam_delta is None else np.round(self.cam_delta, 3).tolist()}  latency {self.tau}  noise {self.noise_px}",
            f"drive                  {'nominal' if self.servo is None else {k: round(v, 5) for k, v in self.servo.items()}}  J0 {self.j0}",
            f"balls fitted           {sorted(self.balls or {})}",
            f"wall                   {self.wall}",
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


def _kind(path) -> str | None:
    """The bring-up file's kind (sim | emu | real); None for a flat calibration (no bring-up steps in it: its identification only)."""
    return json.loads(Path(path).read_text()).get("kind")
