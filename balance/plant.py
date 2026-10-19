"""The machine's physics: MuJoCo platform + fitted drives + a ball.

web/assets/stewart.xml (twin/mjcf.py) with, at load (MjSpec):
- the crank servos replaced by the fitted SERVO42D (balance/servo.py) on the
  motor shaft, as mech/rigid.py (was web/sim/sim.js): ctrl = motor torque J0·α_cmd, applied
  through the gear η·N; the rotor, pulleys and belts reflected onto the
  crank joint as armature (balance/params.py). Joint damping is zeroed: the
  drive's losses are in the servo fit, joint friction is not modeled (as in
  the rigid model, mech/rigid.py: tests/test_balance_plant.py compares them).
- the timestep set to the servo's DT (1e-4 s), so the drive runs as fitted;
- a ball (balance/ball.py) on the plate collider, with quadratic air drag;
- the world's loads and a weight's body on the plate (balance/external.py).
Each step is one plain mj_step: nothing in the model is re-posed from Python.

No host here: the drives (balance/drive.py: a SERVO42D each, with its
enable state and protections) take frames (`f5` to all, or `drives[i]`)
and hold their last target; the firmware that turns the host's crank angles
into frames, and the host itself, are host/machine.py and host/host.py.
`powered`: the drives start enabled, zeroed at pose 0 (a booted machine: a
plant nobody commands holds pose 0); else disabled, the shaft free. A
disabled drive gives no torque: the cranks are back-driven by the load
against the motor's detent and friction (balance/params.py `DETENT`, `FRICTION`:
placeholders, docs/simulation.md). `clocks` (period, phase per drive): the drives take
frames off the CAN buses, one per tick (balance/drive.py clocked; the live
machine); else each command after its lumped delay `td`.
The model must be constrained for the current motion space (twin/constrain.py:
its R1 ranges and signature; else refused). The crank ctrlrange it carries
is an angle: the motors drop it. What a command may ask is the host's to
check (twin/space.py), not the physics'.
Units: the API speaks mm, deg (poses) and s; MuJoCo runs in m, rad.
"""

from __future__ import annotations

import json
import math
import xml.etree.ElementTree as ET
from pathlib import Path

import mujoco
import numpy as np

from .ball import BALLS, Ball, Drag, add_ball, park, unpark
from .control import pivot
from .kin import pose_of
from .params import DETENT, DETENTS, FRICTION, OMEGA_C, drive
from .bank import DriveBank
from .drive import Drive
from .external import W, External, add_load, total
from .servo import MACHINE_VDC, ceiling, load, with_vdc
from .stepper import BIG, Stepper

ASSETS = Path(__file__).resolve().parent.parent / "web" / "assets"
MM = 1e-3


def _constrained(xml: Path) -> tuple[str, np.ndarray, dict | None]:
    """(The motion space `xml` was constrained for (twin/constrain.py), its
    home pose: the rest pose with the widest tilt cone, the balancer's
    certified tilt caps there: home.balance); refuses a model without one or
    one older than motion_space.json beside it."""
    texts = {t.get("name"): t.get("data") for t in ET.parse(xml).iter("text")}
    space = xml.parent / "motion_space.json"
    if not space.exists():
        raise RuntimeError(f"no {space.parent.name}/{space.name}: run `npm run space`")
    data = json.loads(space.read_text())
    want = data["signature"]
    if texts.get("motion_space") != want:
        raise RuntimeError(f"{xml.name} is not constrained by {xml.parent.name}/motion_space.json "
                           f"({texts.get('motion_space')} vs {want}): run `npm run space`")
    return want, np.array(data["home"]["pose"], float), data["home"].get("balance")


class Plant:
    def __init__(self, ball: Ball | str | None = "golf", td=None, xml: Path = ASSETS / "stewart.xml",
                 rig: dict | None = None, powered: bool = True, abs0=None, clocks=None, fast=True, vdc=MACHINE_VDC):
        rig = rig or json.loads((xml.parent / "rig.json").read_text())
        self.signature, self.home, envelope = _constrained(xml)  # home: mm, deg, about pose 0
        p, fixed = load()  # vdc: the dq motor's ceiling at this supply; None: the bench's fitted P/|ω|
        self.servo_p = p if vdc is None else with_vdc(p, fixed, vdc)
        self.drive = drive(rig, fixed["j0"])
        self.j0, dt = fixed["j0"], self.servo_p["dt"]
        spec = mujoco.MjSpec.from_file(str(xml))
        spec.option.timestep = dt
        spec.option.cone = mujoco.mjtCone.mjCONE_ELLIPTIC  # rolling contact: no pyramid bias
        for j in spec.joints:
            j.damping = np.zeros_like(j.damping)
            if j.name.startswith("A"):
                j.armature = self.drive["inertia"]
        for a in spec.actuators:
            a.set_to_motor()
            a.ctrllimited = mujoco.mjtLimited.mjLIMITED_FALSE
            a.gear[0] = self.drive["efficiency"] * self.drive["ratio"]
        self.ball = BALLS[ball] if isinstance(ball, str) else ball
        if self.ball:
            add_ball(spec, self.ball)
        add_load(spec)
        self.m = spec.compile()
        self.d, self.n = mujoco.MjData(self.m), self.m.nu
        self._dt, self._plate = self.m.opt.timestep, self.m.body("plate").id
        self._drag = Drag(self.m, self.ball) if self.ball else None
        self.a_adr = np.array([self.m.jnt_qposadr[self.m.actuator_trnid[i, 0]] for i in range(self.n)])
        self.a_dof = np.array([self.m.jnt_dofadr[self.m.actuator_trnid[i, 0]] for i in range(self.n)])
        self.q0 = self.d.qpos[self.a_adr].copy()  # crank angles at pose 0 (= web/kin q[0] = 0)
        self.rig, self.center = rig, np.asarray(rig["platform"]["center"], float)
        plate = self.m.geom("plate")
        self.plate_top = (plate.pos[2] + plate.size[1]) / MM  # mm above the plate body origin
        self.ext = External(self.m, dt, self.plate_top * MM)  # the world's loads, the weight (balance/external.py)
        self._envelope = envelope  # home.balance | None: checked when tilt_cap is read
        td = [None] * self.n if td is None else td
        abs0 = np.zeros(self.n) if abs0 is None else abs0
        clocks = [None] * self.n if clocks is None else clocks  # (period, phase) each: clocked drives (CAN)
        if fast:  # the drives as arrays, the step in numba (balance/stepper.py: the same bits)
            self.bank = DriveBank(self.servo_p, td, abs0, clocks, n=self.n)
            self.drives = self.bank.views
        else:  # the Python reference
            self.bank, self.drives = None, [Drive(self.servo_p, td[i], abs0[i], clocks[i]) for i in range(self.n)]
        for dv in self.drives:
            dv.enabled = powered
        self.push = np.zeros(3)  # N (world) on the ball's center: a disturbance (a finger, wind)
        self.wrench = np.zeros(6)  # N, N·m (world) on the platform about its center: a script's push
        self.s, self.alpha, self.load = 0, np.zeros(self.n), np.zeros(self.n)  # load: peak |α|/ceiling since take_load()
        self._stepper = Stepper(self, self.bank, (DETENT, DETENTS, FRICTION, OMEGA_C)) if fast else None  # read once
        self._forward()

    @property
    def t(self) -> float:
        return self.s * self._dt

    @property
    def tilt_cap(self) -> float | None:
        """deg; read by the consumer (host/live.py), not at construction: balance/envelope.py
        builds plants to certify the caps before motion_space.json has them."""
        return self._certified_cap(self._envelope)

    def _certified_cap(self, envelope: dict | None) -> float | None:
        """The balancer's tilt cap at home for this ball (balance/envelope.py): certified
        about its pivot, so a ball whose pivot moved since is refused. None: a ball of
        the caller's own (not in BALLS), never certified."""
        b = self.ball
        if b is None or BALLS.get(b.name) is not b:
            return None
        rec = (envelope or {}).get("balls", {}).get(b.name)
        if rec is None:
            raise RuntimeError(f"motion_space.json has no home.balance for {b.name}: run `npm run space`")
        c = pivot(self)[2]
        if abs(rec["pivot"] - c) > 1e-6:
            raise RuntimeError(f"{b.name}: tilt cap certified about a pivot {rec['pivot']:.6f} mm above "
                               f"the plate, the plant's is {c:.6f}: run `npm run space`")
        return float(rec["cap"])

    @property
    def ratio(self) -> float:
        return self.drive["ratio"]

    def f5(self, targets, speed: float, acc: int) -> None:
        """One F5 frame to every drive now: motor angles (rad, from pose 0), speed (RPM), acc (0–255)."""
        for dv, x in zip(self.drives, targets):
            dv.f5(self.t, float(x), speed, acc)

    def cranks(self) -> tuple[np.ndarray, np.ndarray]:
        """Crank angles (rad, MJCF A qpos) and rates (rad/s): the encoders' truth."""
        return self.d.qpos[self.a_adr].copy(), self.d.qvel[self.a_dof].copy()

    def take_load(self) -> np.ndarray:
        """Peak |α_cmd| of each drive's ceiling (1 = saturated) since the last call."""
        out, self.load = self.load, np.zeros(self.n)
        return out

    def step(self) -> None:
        """One servo step: drives, air drag, physics."""
        self.step_py() if self._stepper is None else self.run(self.s + 1)

    def run(self, s_stop: int = BIG, **limits) -> float | None:
        """Steps up to s_stop, a limit (balance/stepper.py Stepper.run: the caller's next event) or the end
        of a step a drive's Python callback ran in (-> the firmware's wake); none for a Python plant."""
        if self._stepper is None:
            return None
        if (s := self._stepper.run(self.s, s_stop, **limits)) != self.s:
            self.s, self.synced = s, False
        return self._stepper.wake

    def step_py(self) -> None:
        """Plant.step in Python: the reference balance/stepper.py is checked against (fast=False)."""
        t, N, d = self.t, self.drive["ratio"], self.d
        q, qd = (d.qpos[self.a_adr] - self.q0).tolist(), d.qvel[self.a_dof].tolist()  # floats: numpy scalars are slow
        passive = None  # motor N·m: a disabled drive's detent and friction (not in alpha)
        for i, dv in enumerate(self.drives):
            th, om = N * q[i], N * qd[i]
            a = self.alpha[i] = dv.step(t, th, om)
            if a:
                self.load[i] = max(self.load[i], abs(a) / ceiling(self.servo_p, a, om))
            elif not dv.enabled:
                passive = np.zeros(self.n) if passive is None else passive
                passive[i] = -DETENT * math.sin(DETENTS * (th + dv.abs0)) - FRICTION * math.tanh(om / OMEGA_C)
        d.ctrl[:] = self.j0 * self.alpha
        if self._drag:
            self._drag(d, self.push)
        d.qfrc_applied[:], x = 0, self.ext
        if total(self.s, x.X, x.T, d.xmat[self._plate], self.wrench, self.m.opt.gravity, x.E, self._dt):
            mujoco.mj_applyFT(self.m, d, x.E[W:W + 3], x.E[W + 3:W + 6], d.xpos[self._plate], self._plate,
                              d.qfrc_applied)
        if passive is not None:
            d.qfrc_applied[self.a_dof] += passive * N / self.drive["efficiency"]
        mujoco.mj_step(self.m, d)
        self.s += 1
        self.synced = False

    def snapshot(self) -> tuple:
        """(time, qpos, qvel, each drive's shaft): enough to restore an unpowered machine."""
        return self.s, self.d.qpos.copy(), self.d.qvel.copy(), [(dv.theta, dv.omega) for dv in self.drives]

    def restore(self, s: int, qpos, qvel, shafts) -> None:
        """Back to a snapshot (of a plant like this one, its drives disabled)."""
        self.s, self.d.qpos[:], self.d.qvel[:] = s, qpos, qvel
        for dv, (th, om) in zip(self.drives, shafts):
            dv.theta, dv.omega = th, om
        self._forward()

    def advance(self, t_end: float) -> None:
        """Step until the clock passes t_end (s)."""
        end = t_end + 1e-12
        while self.t <= end:
            self.run(end=end) if self._stepper else self.step()

    def _forward(self) -> None:
        if self._stepper:
            self._stepper.open()  # its gated pairs are for the configurations it bounds (balance/gate.py)
        mujoco.mj_forward(self.m, self.d)
        self.synced = True

    def _sync(self) -> None:
        """Body poses and velocities of the current qpos, qvel: after mj_step
        MuJoCo still holds them from before the integration (one step old)."""
        if not self.synced:
            mujoco.mj_kinematics(self.m, self.d)
            mujoco.mj_comPos(self.m, self.d)
            mujoco.mj_comVel(self.m, self.d)
            self.synced = True

    def plate_frame(self) -> tuple[np.ndarray, np.ndarray]:
        """(R, origin m) of the plate body; origin = the platform center."""
        self._sync()
        b = self.d.body("plate")
        return b.xmat.reshape(3, 3).copy(), b.xpos.copy()

    def pose(self) -> np.ndarray:
        """Actual platform pose [mm, deg] relative to pose 0."""
        R, x = self.plate_frame()
        return pose_of(R, x / MM - self.center)

    def place_ball(self, xy_mm=(0.0, 0.0), height_mm: float = 0.0, v_mm_s=(0.0, 0.0, 0.0)) -> None:
        """Put the ball at (x, y) on the plate top (plate frame), `height_mm`
        above touching it, moving at v (world, mm/s), not spinning. Until
        then it is parked: no contact, no weight (balance/ball.py)."""
        unpark(self.m, self.ball)
        R, x = self.plate_frame()
        local = np.array([*xy_mm, self.plate_top + self.ball.radius / MM + height_mm]) * MM
        j = self.m.joint("ball")
        self.d.qpos[j.qposadr[0]:j.qposadr[0] + 7] = [*(R @ local + x), 1, 0, 0, 0]
        self.d.qvel[j.dofadr[0]:j.dofadr[0] + 6] = [*(np.asarray(v_mm_s, float) * MM), 0, 0, 0]
        self._forward()

    def park_ball(self) -> None:
        """Take the ball out of the world again (balance/ball.py park)."""
        park(self.m, self.d, self.ball)
        self._forward()

    @property
    def placed(self) -> bool:
        """The ball is in play (place_ball), not parked."""
        return bool(self.ball) and self.m.geom_contype[self.m.geom("ball").id] != 0

    def kick(self, dv_mm_s) -> None:
        """Add dv (plate frame, mm/s; (2,) or (3,)) to the ball's velocity: a flick."""
        R, _ = self.plate_frame()
        j = self.m.joint("ball")
        dv = np.zeros(3)
        dv[:len(dv_mm_s)] = dv_mm_s
        self.d.qvel[j.dofadr[0]:j.dofadr[0] + 3] += R @ dv * MM

    def ball_state(self) -> dict:
        """Ball on the plate, in the plate frame: position (mm; z = gap from the
        top surface to the ball's bottom), velocity (mm/s) and spin (rad/s),
        both relative to the plate; plus world position and velocity."""
        R, x = self.plate_frame()
        j = self.m.joint("ball")
        p = self.d.qpos[j.qposadr[0]:j.qposadr[0] + 3]
        v = self.d.qvel[j.dofadr[0]:j.dofadr[0] + 3]
        local = R.T @ (p - x) / MM
        local[2] -= self.plate_top + self.ball.radius / MM
        # the plate's motion at its frame origin xpos (XBODY; BODY is at the center of mass)
        vp = np.zeros(6)
        mujoco.mj_objectVelocity(self.m, self.d, mujoco.mjtObj.mjOBJ_XBODY,
                                 self.m.body("plate").id, vp, 0)
        w_plate, v_plate = vp[:3], vp[3:] + np.cross(vp[:3], p - x)
        # a free joint's angular velocity is in the ball's own (rotating) frame
        w_ball = self.d.body("ball").xmat.reshape(3, 3) @ self.d.qvel[j.dofadr[0] + 3:j.dofadr[0] + 6]
        return {"pos": local, "vel": R.T @ (v - v_plate) / MM, "spin": R.T @ (w_ball - w_plate),
                "world": p / MM, "world_vel": v / MM}
