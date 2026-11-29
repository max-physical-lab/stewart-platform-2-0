"""calibration.json -> the parameters the host uses: the one place (docs/bringup.md "Runbook"; P3.9).

    ap = Applied.load("calibration/calibration.json")
    ap.trim(host)                      # homing offsets -> Host.cal / Host.trim
    cam = ap.camera(Camera(rig))       # the camera the host reads frames with: the board's model, else the camera step's delta
    ball = ap.ball(BALLS["tennis"])    # fitted restitution -> the ball the host plans with; ap.law(ball), ap.wall_of(Wall())
    tau = ap.lag(default)              # the camera latency the balancer compensates for (s): the latency step's, else `default`
    kf = ap.kf_noise(cam)              # the measured noise as the ball's Kalman filter wants it, or None

Only what a step has FITTED (status `done`, ident/calfile.py) is applied; the rest stays the nominal model and is named in
`placeholders()` with why, so a sim that is refit and validated is never mistaken for one that is not. The sim's builders are in
ident/sim.py (`world_of`, `plant_of_applied`). The leg table and signs (`legmap`, `sign`) are the firmware's: not applied here.
Nothing here imports balance.camera at the top (it loads mujoco): the camera and lens models are imported where they are used.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np


TAU_NOMINAL = 0.020  # s: the camera latency a host assumes before step 7 (balance/sensor.py CameraSpec)
# placeholder -> (the step that replaces it, what it stands for). `None`: nothing built replaces it yet (an open item).
PLACEHOLDERS = {
    "encoder zero error": ("level-final", "0 (an uncalibrated plate stands 0.5-1 deg off level)"),
    "drive kp, kv, td, J0, ceilings": ("servo", "the bench-fitted SERVO42D (balance/servo.py)"),
    "camera latency": ("latency", "20 ms (balance/sensor.py CameraSpec)"),
    "camera pose, focal scale, principal point": ("camera", "the rig's pinhole (rig.json camera)"),
    "camera noise": ("camera", "0.3 px"),
    "ball golf, pingpong: e(v_n), lambda": ("ball", "returning/law.json from the plant's own impacts"),
    "ball tennis: e(v_n), lambda": ("rally", "returning/law.json"),
    "wall: distance, azimuth, e_w": ("rally", "the setup's 0.30 m, 270 deg, 0.75"),
    "leg table and signs signed off": ("legmap", "the CAD's order"),
    "ball mu, e_x (angled drops, 5.1)": (None, "literature / prior: unidentifiable in the strike regime, the angled-drop fit is not built"),
    "rolling dead band (level.FLOOR)": (None, "0.03 deg assumed [open] 8 #4: a tilt ladder of 0.05-0.2 deg on the real ball"),
    "back-drive friction, belt compliance, plate mass": (None, "0 / CAD [open] 8 #6: not extracted from the logs yet"),
    "lens distortion, acrylic index and thickness": (None, "a distortion-free pinhole + the rig's slabs [open] 8 #9"),
    "rim cameras: mounts (jig fit)": (None, "the CAD's [open] 8 #8, H1/H2: no rim cameras or jig on the machine"),
    "tennis contact time, C_d; wall mu_w, e_x": (None, "literature (balance/ball.py, balance/wall.py) [open] bringup 5.2"),
    "camera ball-diameter noise": (None, "0.5 px / the 5/3 ratio: markers cannot measure the ball's apparent diameter"),
}


@dataclass(frozen=True)
class Applied:
    zero: np.ndarray | None = None  # crank rad: the host's trim (level-final only: the coarse `level` is not applied)
    cam_delta: np.ndarray | None = None  # (9,) eye mm, turn deg, focal scale, principal point px (the camera step)
    tau: float | None = None  # s: the latency the host stamps frames with (the latency step's tau_use)
    noise_px: float | None = None  # px: the camera step's measured noise
    servo: dict | None = None  # {"kp", "kv", "td"} absolute, the plant's
    j0: float | None = None
    balls: dict | None = None  # name -> the fit's record (returning/fit.py)
    wall: dict | None = None
    model: dict | None = None  # board.model, when the baseline is done and the model is neither stale nor a twin's case
    lens: dict | None = None  # the lens section the model was fitted through (vision/intrinsics json)
    done: tuple = ()  # the steps whose results are in here

    @classmethod
    def load(cls, path, log=None) -> Applied:
        """From the calibration store's file (a missing file: nothing is applied, every value is a placeholder); `log` (an EventLog)
        gets what is applied, once."""
        from ident.calfile import CalFile  # noqa: PLC0415 (the bring-up's file reader: ident is not the server's import)
        if isinstance(path, CalFile):
            f = path
        else:
            path = Path(path)
            if not path.exists():
                return cls()
            f = CalFile(path, _kind(path))
        ap = cls._from(f)
        if log is not None:
            log.add("applied", text=ap.describe())
        return ap

    @classmethod
    def _from(cls, f) -> Applied:
        from ident.calfile import STEPS  # noqa: PLC0415
        d = f.data
        ok = {s for s in STEPS if f.status(s) == "done"}  # (the store's other steps, e.g. baseline, are not bring-up steps)
        pick = lambda step, key: d.get(key) if step in ok else None  # noqa: E731
        sv = pick("servo", "servo")
        cam, lat = pick("camera", "camera"), pick("latency", "latency")
        z = d.get("zero") if "level-final" in ok else None
        rally, balls = pick("rally", "rally"), dict(pick("ball", "ball") or {})
        if rally:
            balls["tennis"] = rally["tennis"]
        bm = (d.get("board") or {}).get("model")
        base = (d.get("steps") or {}).get("baseline", {}).get("status") == "done"
        model_ok = base and isinstance(bm, dict) and not bm.get("stale") and not bm.get("twin_suspect")
        return cls(None if z is None else np.asarray(z, float), None if cam is None else np.asarray(cam["delta"], float),
                   None if lat is None else lat["tau_use"], None if cam is None else cam["noise_px"],
                   None if sv is None else {k: sv[k] for k in ("kp", "kv", "td")}, None if sv is None else sv["j0"],
                   balls or None, None if rally is None else rally["wall"], bm if model_ok else None,
                   d.get("lens") if model_ok else None, tuple(sorted(ok)))

    # the host
    def trim(self, host) -> None:
        if self.zero is not None:
            host.cal = self.zero.copy()
            host.trim = self.zero.copy()

    def camera(self, cam):
        """The camera the host reads frames with. The board's model (lens, then the pose the board's fit found, as skipwatch.Model
        builds it) when it is applied; else the camera step's delta; else the rig's own."""
        from ident.boardfit import lens  # noqa: PLC0415 (balance.camera: mujoco)
        from ident.extrinsics import moved  # noqa: PLC0415
        intr = self._board_lens()
        if self.model is not None and intr is not None:
            from vision.target import Target  # noqa: PLC0415
            return moved(lens(cam, Target(), intr.through_cover), [*self.model["cam"], 0.0])
        return cam if self.cam_delta is None else moved(cam, self.cam_delta)

    def _board_lens(self):
        """The lens the board's model was fitted through (None unless both the model and its lens are applied)."""
        from vision.intrinsics import Intrinsics  # noqa: PLC0415
        return None if self.model is None or self.lens is None else Intrinsics.from_json(self.lens)

    def pixel_map(self, cam):
        """raw pixels -> the model's ideal pixels for the rig's `cam` (identity unless the board's lens is applied)."""
        from vision.intrinsics import to_model  # noqa: PLC0415
        intr = self._board_lens()
        if intr is None:
            return lambda px: px
        return lambda px: to_model(intr, px, cam)

    def stamp(self, true_latency: float) -> float:
        """The exposure stamps are off by this much (s): the camera's true latency less what the host takes it to be."""
        return true_latency - (TAU_NOMINAL if self.tau is None else self.tau)

    def lag(self, default: float) -> float:
        """The camera latency (s) the balancer compensates for: the latency step's, else the caller's (a placeholder)."""
        return default if self.tau is None else self.tau

    def kf_noise(self, cam):
        """balance.estimator.KFSpec with the camera step's noise, px → mm at the plate by the pinhole (mm per px = distance / f),
        or None when the camera step has not measured it (the caller keeps its defaults)."""
        from balance.estimator import KFSpec  # noqa: PLC0415 (balance: mujoco)
        if self.noise_px is None:
            return None
        plate = cam.center + np.array([0.0, 0.0, cam.plate_top])
        dist = float(np.linalg.norm(cam.eye - plate))
        return KFSpec(meas_mm=float(self.noise_px) * dist / cam.f)

    def ball(self, nominal):
        """The ball with its restitution corrected by the fit: × (fitted e(v_n) / the nominal law's), over v_n >= 2 m/s."""
        rec = (self.balls or {}).get(nominal.name)
        if rec is None:
            return nominal
        from returning.strike import law as law_of  # noqa: PLC0415
        nom = law_of(nominal)
        vn = np.array(rec["e_v"])
        m = vn >= 2.0
        ratio = float(np.median(np.array(rec["e_val"])[m] / np.interp(vn[m], nom.e_v, nom.e_val)))
        return replace(nominal, restitution=nominal.restitution * ratio)

    def law(self, nominal):
        """returning.strike.Law of the fitted record, or the nominal ball's own."""
        from returning.strike import Law  # noqa: PLC0415
        from returning.strike import law as law_of  # noqa: PLC0415
        rec = (self.balls or {}).get(nominal.name)
        return law_of(nominal) if rec is None else Law(tuple(rec["e_v"]), tuple(rec["e_val"]), rec["lam"], rec["mu"], "fit", rec.get("fit", {}))

    def wall_of(self, nominal):
        """balance.wall.Wall at the measured place with the learned restitution."""
        w = self.wall
        return nominal if w is None else replace(nominal, distance=w["distance"], azimuth=w["azimuth"], e=w["e"])

    def placeholders(self) -> dict[str, str]:
        """What is still the nominal model, and why: {name: the value it stands for}."""
        out = {}
        for k, (step, what) in PLACEHOLDERS.items():
            if step is None or step not in self.done:
                out[k] = what if step is None else f"{what} (step {step} not done)"
        return out

    def describe(self) -> str:
        z = "-" if self.zero is None else " ".join(f"{x:+.3f}" for x in np.degrees(self.zero))
        rows = [f"homing offsets (deg)   {z}",
                f"camera                 {'board model' if self.model else 'rig' if self.cam_delta is None else np.round(self.cam_delta, 3).tolist()}"
                f"  latency {self.tau}  noise {self.noise_px}",
                f"drive                  {'nominal' if self.servo is None else {k: round(v, 5) for k, v in self.servo.items()}}  J0 {self.j0}",
                f"balls fitted           {sorted(self.balls or {})}",
                f"wall                   {self.wall}"]
        return "\n".join(rows)


def _kind(path) -> str:
    return json.loads(Path(path).read_text())["kind"]
