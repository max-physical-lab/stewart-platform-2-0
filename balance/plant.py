"""The plant a ball controller drives: MuJoCo platform + fitted drives + a ball.

web/assets/stewart.xml (twin/mjcf.py) with, at load (MjSpec):
- the crank servos replaced by the fitted SERVO42D (balance/servo.py) on the
  motor shaft, as web/sim/sim.js: ctrl = motor torque J0·α_cmd, applied
  through the gear η·N; the rotor, pulleys and belts reflected onto the
  crank joint as armature (balance/params.py). Joint damping is zeroed: the
  drive's losses are in the servo fit, joint friction is not modeled (as in
  the JS sim, which tests compare this plant with).
- the timestep set to the servo's DT (1e-4 s), so the drive runs as fitted;
- a ball (balance/ball.py) on the plate collider, with quadratic air drag.

Host loop as on the real machine (and sim.js): at `rate` Hz the latest
commanded pose -> crank angles (balance/kin.py) -> F5 to each drive, sent at
the first step at or after each tick. Motor angles are relative to home.
Units: the API speaks mm, deg (poses) and s; MuJoCo runs in m, rad.
"""

from __future__ import annotations

import json
from pathlib import Path

import mujoco
import numpy as np

from .ball import BALLS, Ball, add_ball, drag, unpark
from .kin import CrankIK, pose_of
from .params import drive
from .servo import Servo, load

ASSETS = Path(__file__).resolve().parent.parent / "web" / "assets"
HOME = np.zeros(6)
MM = 1e-3


class Plant:
    def __init__(self, ball: Ball | str | None = "golf", rate: float = 800, speed: float = 3000,
                 acc: int = 0, td=None, xml: Path = ASSETS / "stewart.xml", rig: dict | None = None):
        rig = rig or json.loads((xml.parent / "rig.json").read_text())
        self.servo_p, fixed = load()
        self.drive = drive(rig, fixed["j0"])
        self.j0, dt = fixed["j0"], self.servo_p["dt"]
        if not 0 < rate <= 1 / dt:
            raise ValueError(f"host rate {rate} Hz: need 0 < rate <= {1 / dt}")
        spec = mujoco.MjSpec.from_file(str(xml))
        spec.option.timestep = dt
        spec.option.cone = mujoco.mjtCone.mjCONE_ELLIPTIC  # rolling contact: no pyramid bias
        for j in spec.joints:
            j.damping = np.zeros_like(j.damping)
            if j.name.startswith("A"):
                j.armature = self.drive["inertia"]
        for a in spec.actuators:
            a.set_to_motor()
            a.gear[0] = self.drive["efficiency"] * self.drive["ratio"]
        self.ball = BALLS[ball] if isinstance(ball, str) else ball
        if self.ball:
            add_ball(spec, self.ball)
        self.m = spec.compile()
        self.d = mujoco.MjData(self.m)
        self.n = self.m.nu
        self.a_adr = np.array([self.m.jnt_qposadr[self.m.actuator_trnid[i, 0]] for i in range(self.n)])
        self.a_dof = np.array([self.m.jnt_dofadr[self.m.actuator_trnid[i, 0]] for i in range(self.n)])
        self.q0 = self.d.qpos[self.a_adr].copy()  # home crank angles (= web/kin q[0])
        self.rig, self.ik, self.center = rig, CrankIK(rig), np.asarray(rig["platform"]["center"], float)
        plate = self.m.geom("plate")
        self.plate_top = (plate.pos[2] + plate.size[1]) / MM  # mm above the plate body origin
        self.rate, self.speed, self.acc = rate, speed, acc
        td = [None] * self.n if td is None else td
        self.servos = [Servo(self.servo_p, 0.0, td[i]) for i in range(self.n)]
        self.target, self.q_target = HOME.copy(), self.q0.copy()
        self.offset = np.zeros(6)  # added to every command, unknown to the host: a mis-leveled home
        self.push = np.zeros(3)  # N (world) on the ball's center: a disturbance (a finger, wind)
        self.s, self.next_host, self.alpha = 0, 0.0, np.zeros(self.n)
        mujoco.mj_forward(self.m, self.d)
        self.synced = True

    @property
    def t(self) -> float:
        return self.s * self.m.opt.timestep

    def command(self, pose) -> None:
        """Pose setpoint [mm, deg] the host streams from its next tick on."""
        self.target = np.asarray(pose, float)

    @property
    def host_due(self) -> bool:
        """The next step sends the host's F5 frame: command before it."""
        return self.t >= self.next_host - 1e-12

    def step(self) -> None:
        """One servo step: host tick (if due), drives, air drag, physics."""
        t, N, d = self.t, self.drive["ratio"], self.d
        if self.host_due:
            self.next_host += 1 / self.rate
            self.q_target = self.ik.solve(self.target + self.offset, self.q_target)
            for i, sv in enumerate(self.servos):
                sv.command(t, N * (self.q_target[i] - self.q0[i]), self.speed, self.acc)
        q, qd = d.qpos[self.a_adr] - self.q0, d.qvel[self.a_dof]
        for i, sv in enumerate(self.servos):
            self.alpha[i] = sv.step(t, N * q[i], N * qd[i])
        d.ctrl[:] = self.j0 * self.alpha
        if self.ball:
            drag(self.m, d, self.ball)
            d.xfrc_applied[self.m.body("ball").id, :3] += self.push
        mujoco.mj_step(self.m, d)
        self.s += 1
        self.synced = False

    def advance(self, t_end: float) -> None:
        """Step until the clock passes t_end (s)."""
        while self.t <= t_end + 1e-12:
            self.step()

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
        """Actual platform pose [mm, deg] relative to home."""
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
        mujoco.mj_forward(self.m, self.d)
        self.synced = True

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
