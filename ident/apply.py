"""calibration.json -> the parameters the host and the sim use: the one place (docs/bringup.md "Runbook").

    ap = Applied.load("calibration/calibration.json")
    ap.trim(host)                      # homing offsets -> Host.cal / Host.trim
    cam = ap.camera(Camera(rig))       # extrinsics, focal scale, principal point -> the camera the host reads frames with
    ball = ap.ball(BALLS["tennis"])    # fitted restitution -> the ball the host plans with; ap.law(ball), ap.wall(Wall())
    world = ap.world()                 # the sim, refit: the drive (kp, kv, td, J0), the late camera and where it is
    plant = ap.plant("golf")           # a Plant with the fitted drive; the host above runs on it unchanged

Only what a step has FITTED (status `done`) is applied; the rest stays the nominal model and is named in `placeholders()` with why,
so a sim that is refit and validated is never mistaken for one that is not. Pure data: nothing here loads the sim stack unless
a method that builds one is called. The leg table and signs (`can_map`, `direction`) are the firmware's: not applied to the host.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np

from .calfile import CalFile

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
    zero: np.ndarray | None = None  # crank rad: the host's trim
    cam_delta: np.ndarray | None = None  # (9,) eye mm, turn deg, focal scale, principal point px
    tau: float | None = None  # s: the latency the host stamps frames with (the early end if the repeats spread)
    noise_px: float | None = None
    servo: dict | None = None  # {"kp", "kv", "td"} absolute, the plant's
    j0: float | None = None
    balls: dict | None = None  # name -> the fit's record (returning/fit.py)
    wall: dict | None = None
    done: tuple = ()  # the steps whose results are in here

    @classmethod
    def load(cls, path) -> Applied:
        f = path if isinstance(path, CalFile) else CalFile(Path(path), _kind(path))
        d, ok = f.data, {s for s in f.data["steps"] if f.status(s) == "done"}
        pick = lambda step, key: d.get(key) if step in ok else None  # noqa: E731
        sv = pick("servo", "servo")
        cam, lat = pick("camera", "camera"), pick("latency", "latency")
        z = d.get("homing_offsets") if ({"level-final"} & ok or "level" in ok) else None
        rally, balls = pick("rally", "rally"), dict(pick("ball", "ball") or {})
        if rally:
            balls["tennis"] = rally["tennis"]
        return cls(None if z is None else np.asarray(z, float), None if cam is None else np.asarray(cam["delta"], float),
                   None if lat is None else lat["tau_use"], None if cam is None else cam["noise_px"],
                   None if sv is None else {k: sv[k] for k in ("kp", "kv", "td")}, None if sv is None else sv["j0"],
                   balls or None, None if rally is None else rally["wall"], tuple(sorted(ok)))

    # the host
    def trim(self, host) -> None:
        if self.zero is not None:
            host.cal = self.zero.copy()
            host.trim = self.zero.copy()

    def camera(self, cam):
        """The rig's camera moved to where the fit says it is (the host reads frames with this one)."""
        from .extrinsics import moved
        return cam if self.cam_delta is None else moved(cam, self.cam_delta)

    def stamp(self, true_latency: float) -> float:
        """The exposure stamps are off by this much (s): the camera's true latency less what the host takes it to be."""
        return true_latency - (TAU_NOMINAL if self.tau is None else self.tau)

    def ball(self, nominal):
        """The ball with its restitution corrected by the fit: × (fitted e(v_n) / the nominal law's), over v_n >= 2 m/s."""
        rec = (self.balls or {}).get(nominal.name)
        if rec is None:
            return nominal
        from returning.strike import law as law_of
        nom = law_of(nominal)
        vn = np.array(rec["e_v"])
        m = vn >= 2.0
        ratio = float(np.median(np.array(rec["e_val"])[m] / np.interp(vn[m], nom.e_v, nom.e_val)))
        return replace(nominal, restitution=nominal.restitution * ratio)

    def law(self, nominal):
        """returning.strike.Law of the fitted record, or the nominal ball's own."""
        from returning.strike import Law
        from returning.strike import law as law_of
        rec = (self.balls or {}).get(nominal.name)
        return law_of(nominal) if rec is None else Law(tuple(rec["e_v"]), tuple(rec["e_val"]), rec["lam"], rec["mu"], "fit", rec.get("fit", {}))

    def wall_of(self, nominal):
        """balance.wall.Wall at the measured place with the learned restitution."""
        w = self.wall
        return nominal if w is None else replace(nominal, distance=w["distance"], azimuth=w["azimuth"], e=w["e"])

    # the sim
    def world(self, ball: str = "golf", seed: int = 1):
        """The refit simulated machine (ident/sim.py World): the drive, the late camera at its place; no zero error (the host
        trims it away: validate.refit_world)."""
        from balance.sensor import CameraSpec

        from .sim import World
        cam = CameraSpec(latency=self.tau or TAU_NOMINAL) if self.noise_px is None else \
            CameraSpec(latency=self.tau or TAU_NOMINAL, noise_px=self.noise_px, noise_d_px=self.noise_px * 5 / 3)
        return World(ball=ball, servo=self.servo, j0=self.j0, camera=cam, cam=self.cam_delta, seed=seed)

    def plant(self, ball: str | None = "golf"):
        from .sim import plant_of
        return plant_of(self.world(ball or "golf"))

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
                f"camera                 {'rig' if self.cam_delta is None else np.round(self.cam_delta, 3).tolist()}  latency {self.tau}  noise {self.noise_px}",
                f"drive                  {'nominal' if self.servo is None else {k: round(v, 5) for k, v in self.servo.items()}}  J0 {self.j0}",
                f"balls fitted           {sorted(self.balls or {})}",
                f"wall                   {self.wall}"]
        return "\n".join(rows)


def _kind(path) -> str:
    import json
    return json.loads(Path(path).read_text())["kind"]
