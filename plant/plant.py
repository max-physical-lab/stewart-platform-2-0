"""The machine's physics: MuJoCo platform + fitted drives + a ball.

stewart XML (generated in web/assets/) (twin/mjcf.py) with, at load (MjSpec):
- the crank servos replaced by the fitted SERVO42D (hwc/motor/emu/servo.py) on the
  motor shaft, as mech/rigid.py: ctrl = motor torque J0·α_cmd, applied
  through the gear η·N; the rotor, pulleys and belts reflected onto the
  crank joint as armature (hw/params.py). Joint damping is zeroed: the
  drive's losses are in the servo fit, joint friction is not modeled (as in
  the rigid model, mech/rigid.py: tests/test_balance_plant.py compares them).
- the drives at the servo's DT (1e-4 s), as fitted; MuJoCo at `macro` DTs where nothing fast is near (multirate.py);
- a ball (hw/ball.py) on the plate collider, with quadratic air drag; its impacts an event (plant/impact.py);
- the world's loads (xfrc_applied on the plate: plant/loads.py);
- without the visual meshes (group 2, 97 % of the faces): the camera's sightline casts against the
  contact proxies (plant/sightline.py), the table's height comes from the full model's world body
  (plant/visual.py);
- the model built by plant/model.py, compiled once in a process of its own and loaded from a MuJoCo binary (plant/mjb.py).
Each step is one plain mj_step: nothing in the model is re-posed from Python.

No host here: the drives (hwc/motor/emu/drive.py: a SERVO42D each, with its enable state and protections) take
frames (`f5` to all, or `drives[i]`) and hold their last target; the firmware that turns the host's crank
angles into frames, and the host itself, are host/machine/machine.py and host/session/host.py. `powered`: the drives
start enabled, zeroed at pose 0 (a booted machine: a plant nobody commands holds pose 0); else disabled,
the shaft free. A disabled drive gives no torque: the cranks are back-driven by the load against the
motor's detent (hw/params.py `DETENT`: a placeholder) and held by the gearbox's dry friction (`HOLD`, measured: docs/simulation.md).
`clocks` (period, phase per drive): the drives take frames off the CAN buses, one per tick
(hwc/motor/emu/drive.py clocked; the live machine); else each command after its lumped delay (the fitted `td`).
The model must be constrained for the current motion space (space/constrain.py: its R1 ranges and
signature; else refused). The crank ctrlrange it carries is an angle: the motors drop it. What a
command may ask is the host's to check (space/runtime.py), not the physics'.
Units: the API speaks mm, deg (poses) and s; MuJoCo runs in m, rad.
"""

from __future__ import annotations

import gc
import math
import os
from pathlib import Path

import mujoco
import numpy as np
from scipy.spatial.transform import Rotation

from core.paths import ASSETS
from core.rig import rig_of

from hw.ball import BALLS, Ball
from hw.ballsample import resolve
from plant.ballbody import Drag
from plant.ballworld import BallWorld, place_table
from plant.certcap import certified
from plant.reads import Reads
from plant import hit, impact, rolling
from plant.ballbody import pivot
from kin import mech as MK
from kin.crank import CrankIK, pose_of
from kin.lash import LashIK
from hw.params import DETENT, DETENTS, HOLD, drive
from plant.bank import DriveBank
from plant.gate import Gate
from hwc.motor.emu.drive import Drive
from plant.loads import External, to_xfrc, total
from plant.fresh import admit
from hw.supply import MACHINE_VDC
from hwc.motor.emu.servo import ceiling, load, with_vdc
from plant.macro import Macro
from plant.stepbind import BIG, Stepper
from plant.stepper import Q0
from plant import mjb, model, sway
from plant.whatif import set_j0
from source.terms import MACRO_DEFAULT
from core.units import MM


def macro_steps() -> int:
    """DT steps per MuJoCo step: SP2_MACRO, else MACRO_DEFAULT (read when a plant is made: no environment read at import, tests/test_jitcache_guard.py)."""
    return int(os.environ.get("SP2_MACRO", MACRO_DEFAULT))  # SP2_MACRO=1: single-rate


class Plant:
    """The machine's plant. It composes its collaborators: `reads` (plant/reads.py: the poses, the ball's state) and
    `world` (plant/ballworld.py: the ball's contact state and its writes). It keeps the stepping, the clock and the drives."""

    _lashed: tuple | None = None  # (what `off` was last taken at: sync_backlash)

    def __init__(
        self,
        ball: Ball | str | None = "golf",
        xml: Path = ASSETS / "stewart.xml",
        powered: bool = True,
        abs0=None,
        clocks=None,
        fast=True,
        vdc: float | None = MACHINE_VDC,
        macro: int | None = None,
        mech: np.ndarray | None = None,
        lash: np.ndarray | None = None,
        gating: bool = True,
        hold: float = HOLD,
        give: sway.Sway | None = sway.MEASURED,
    ):
        """mech: the identified legs (kin/mech.py: 66, zeros in z), the plant is that machine, its links laid out from the identified
        rig (plant/identified.py). lash: each drive's backlash (rad, 6; kin/lash.py): each encoder reads its crank less the offset
        `self.off` at the plate's pose (`sync_backlash`). None: none (lash without mech: CAD's legs with it). `self.encoder0`: the encoders' angles at pose 0, no backlash
        (the host's frame); `self.host_ik`: the host's IK in that frame (kin/mech.py `identified`). gating: False: the batched stepper
        without its gate (plant/gate.py), the ungated reference its bits are checked against. hold: a released crank's dry friction, N·m
        (hw/params.py HOLD; 0: the free fall, evals/collapse.py). give: the springs the plate stands on (plant/sway.py); None: a rigid machine."""
        # A plant, with the host and machine around it, ends as garbage in reference cycles (#440) whose memory is mostly C
        # (MuJoCo's, the emulated machine's), not weighed by Python's collector: they outlive the trial in its oldest generation,
        # which it collects rarely, and a process building plant after plant grew ~290 MB each (a Monte Carlo worker 767 -> 2,325 MB
        # over 6 trials; collected here, flat). Every caller that builds plants in turn (evals/scenarios.py run) frees
        # the last ones before this one.
        gc.collect()
        rig_cad = rig_of(xml.parent)
        self.encoder0 = np.zeros(6) if mech is None else MK.pose0(rig_cad, mech)
        if (
            mech is None
        ):  # CAD's legs; a backlash on them (lash alone) is in the encoders' readings, the host's IK stays CAD's reach
            self.host_ik = CrankIK(rig_cad) if lash is None else LashIK(CrankIK(rig_cad), lash)
        else:
            self.host_ik = MK.identified(CrankIK(rig_cad), {"legs": mech, "lash": lash})
        rig = rig_cad if mech is None else MK.identified_rig(rig_cad, mech)
        self.signature, self.home, envelope = admit(
            xml
        )  # home: mm, deg, about pose 0; refused when the assets are stale (plant/fresh.py)
        p, fixed = load()  # vdc: the dq motor's ceiling at this supply; None: the bench's fitted P/|ω|
        self.servo_p = dict(p if vdc is None else with_vdc(p, fixed, vdc))
        self.drive = drive(rig, fixed["j0"])
        self.j0, dt = fixed["j0"], self.servo_p["dt"]
        self.ball = resolve(ball) if isinstance(ball, str) else ball
        # the model (plant/model.py), compiled once in a process of its own and loaded here (plant/mjb.py): no compile's memory in this one
        c = mjb.compiled(model.inputs(xml, dt, self.drive, self.ball, rig if mech is not None else None, give))
        self.m = c.m
        self.give = give
        self.table = place_table(
            self.m, c.lowest
        )  # before any MjData: it computes the world's geoms once (lowest: the full model's world body)
        self.d, self.n = mujoco.MjData(self.m), self.m.nu
        self._dt, self._plate = self.m.opt.timestep, self.m.body("plate").id
        self._drag = Drag(self.m, self.ball) if self.ball else None
        self._fb = np.zeros(15)  # step_py's plant/hit.py, impact.py scratch (the kernel's: Stepper.fb)
        self.a_adr = np.array([self.m.jnt_qposadr[self.m.actuator_trnid[i, 0]] for i in range(self.n)])
        self.a_dof = np.array([self.m.jnt_dofadr[self.m.actuator_trnid[i, 0]] for i in range(self.n)])
        self.q0 = self.d.qpos[self.a_adr].copy()  # crank angles at pose 0 (= space/legkin.py q[0] = 0)
        self._lash: LashIK | None = None  # (its offset is the drives' backlash at a pose)
        if lash is not None:
            assert isinstance(self.host_ik, LashIK)  # (mech given: kin/mech.py `identified` wraps it)
            self._lash = self.host_ik
        self.off = np.zeros(
            self.n
        )  # rad: the encoders read the cranks less this (the backlash at the plate's pose, `sync_backlash`)
        self.rig, self.center = rig, np.asarray(rig["platform"]["center"], float)
        plate = self.m.geom("plate")
        self.plate_top = (plate.pos[2] + plate.size[1]) / MM  # mm above the plate body origin
        self.ext = External(self.m)  # the world's loads (plant/loads.py)
        self.world = BallWorld(
            self.m, self.d, self.ball, self.table, self.plate_top, self._drag
        )  # the ball's contact state and constants
        self._envelope = envelope  # home.balance | None: checked when tilt_cap is read
        abs0 = np.zeros(self.n) if abs0 is None else abs0
        clocks = [None] * self.n if clocks is None else clocks  # (period, phase) each: clocked drives (CAN)
        if fast:  # the drives as arrays, the step in numba (plant/stepper.py: the same bits)
            self.bank = DriveBank(self.servo_p, None, abs0, clocks, n=self.n)
            self.drives = self.bank.views
        else:  # the Python reference
            self.bank, self.drives = None, [Drive(self.servo_p, None, abs0[i], clocks[i]) for i in range(self.n)]
        for dv in self.drives:
            dv.enabled = powered
        self.push = np.zeros(3)  # N (world) on the ball's center: a disturbance (a finger, wind)
        self.wrench = np.zeros(6)  # N, N·m (world) on the platform about its center: a script's push
        self.s, self.alpha, self.load, self.hold = (
            0,
            np.zeros(self.n),
            np.zeros(self.n),
            hold,
        )  # load: peak |α|/ceiling since take_load()
        self._stepper = (
            Stepper(
                self,
                self.bank,
                (DETENT, DETENTS, hold),  # read once
                macro=macro_steps() if macro is None else macro,
                gating=gating,
            )
            if fast
            else None
        )  # step_py: every DT
        self.mr = self._stepper.mr if self._stepper else Macro(self.n, self.m.nv, 1, 0.0, dt)  # plant/macro.py
        self.reads = Reads(self.m, self.d, self.mr, self._plate, self.center, self.plate_top, self.ball)
        self._forward()

    @property
    def t(self) -> float:
        return self.s * self._dt

    @property
    def tilt_cap(self) -> float | None:
        """deg; read by the consumer, not at construction: control/envelope.py
        builds plants to certify the caps before motion_space JSON has them."""
        return self._certified_cap(self._envelope)

    def _certified_cap(self, envelope: dict | None) -> float | None:
        """The balancer's tilt cap at home for this ball (control/envelope.py): the cone certified about its pivot
        (control/cone.py; a ball whose pivot moved since is refused). None: a ball of the caller's own (not in BALLS)."""
        b = self.ball
        if b is None or BALLS.get(b.name) is not b:
            return None
        rec = (envelope or {}).get("balls", {}).get(b.name)
        if rec is None:
            raise RuntimeError(f"motion_space.json has no home.balance for {b.name}: run `npm run space`")
        return certified(rec, b.name, pivot(self)[2])

    @property
    def ratio(self) -> float:
        return self.drive["ratio"]

    set_j0 = set_j0  # the rotor inertia what-if (plant/whatif.py), for a plant as built

    def f5(self, targets, speed: float, acc: int) -> None:
        """One F5 frame to every drive now: motor angles (rad, from pose 0), speed (RPM), acc (0–255)."""
        for dv, x in zip(self.drives, targets, strict=True):
            dv.f5(self.t, float(x), speed, acc)

    def cranks(self) -> tuple[np.ndarray, np.ndarray]:
        """Crank angles (rad, MJCF A qpos), rates (rad/s): the encoders' truth (in a macro: its prediction)."""
        if self.mr.pending():
            return self.mr.cranks()
        return self.d.qpos[self.a_adr].copy(), self.d.qvel[self.a_dof].copy()

    def flush(self) -> None:
        """MuJoCo stepped over a coarse macro's pending steps now: d is the clock's state."""
        if self._stepper is not None and self.mr.arm_flush():
            self._stepper.run(self.s, self.s)
            self.reads.mark_stale()

    # the reads (plant/reads.py)

    def view(self) -> mujoco.MjData:
        """An MjData whose body poses and velocities are those of the current state (Reads.view)."""
        return self.reads.view()

    def plate_frame(self) -> tuple[np.ndarray, np.ndarray]:
        """(R, origin m) of the plate body (Reads.plate_frame)."""
        return self.reads.plate_frame()

    def pose(self) -> np.ndarray:
        """Actual platform pose [mm, deg] relative to pose 0 (Reads.pose)."""
        return self.reads.pose()

    def ball_state(self) -> dict:
        """The ball in the plate frame and the world (Reads.ball_state)."""
        return self.reads.ball_state()

    def ball_axes(self) -> np.ndarray:
        """The ball's own axes in the world, its columns (Reads.ball_axes)."""
        return self.reads.ball_axes()

    # the ball (plant/ballworld.py)

    @property
    def hits(self) -> np.ndarray:
        """The ball's contact state (plant/hit.py, impact.py): BallWorld's."""
        return self.world.hits

    def ball_consts(self) -> tuple[np.ndarray, np.ndarray]:
        """The ball's constants for plant/hit.py and impact.py (BallWorld.consts)."""
        return self.world.consts

    @property
    def placed(self) -> bool:
        """The ball is in play (place_ball), not parked."""
        return self.world.placed

    @property
    def gone(self) -> dict | None:
        """When, where (world mm) and why the ball last left the world; None while it is in play or never was (BallWorld.gone)."""
        return self.world.gone

    def contact(self) -> tuple:
        """The ball's contact state (BallWorld.contact): for `set_contact`."""
        return self.world.contact()

    def set_contact(self, c: tuple) -> None:
        """Back to a `contact` state (BallWorld.set_contact)."""
        self.world.set_contact(c)

    def penetration(self) -> tuple[float, str | None]:
        """(mm, geom) of the ball's deepest contact (BallWorld.penetration)."""
        return self.world.penetration()

    def place_ball(self, xy_mm=(0.0, 0.0), height_mm: float = 0.0, v_mm_s=(0.0, 0.0, 0.0)) -> None:
        """Put the ball at (x, y) on the plate top (plate frame), `height_mm` above touching it, moving at v (world, mm/s),
        not spinning. Until then it is parked: no contact, no weight (plant/ballbody.py)."""
        self.flush()  # d at the clock before it is set
        ball = self.world.unpark_ball()
        R, x = self.plate_frame()
        self.world.put_on_plate(ball, R, x, xy_mm, height_mm, v_mm_s)
        self._forward()

    def release_ball(self, p_mm, v_mm_s, spin=(0.0, 0.0, 0.0)) -> None:
        """Let the ball go anywhere: its center at p (world mm), moving at v (mm/s), spinning at `spin` (rad/s)."""
        self.flush()  # d at the clock before it is set
        self.world.unpark_ball()
        self.world.release(p_mm, v_mm_s, spin)
        self._forward()

    def park_ball(self, why: str = "removed") -> None:
        """Take the ball out of the world again (BallWorld.park_ball); `why`: what the world says of it afterwards (`gone`)."""
        self.flush()  # d at the clock before it is set
        self.world.park_ball(why)
        self._forward()

    def kick(self, dv_mm_s) -> None:
        """Add dv (plate frame, mm/s; (2,) or (3,)) to the ball's velocity: a flick."""
        self.flush()  # d at the clock before it is set
        R, _ = self.plate_frame()
        self.world.kick(R, dv_mm_s)
        self.reads.mark_stale()  # d's velocities are now stale for the reads (step_py's rule)

    def take_load(self) -> np.ndarray:
        """Peak |α_cmd| of each drive's ceiling (1 = saturated) since the last call (zeroed in place: the
        kernel's argument stays the same array, plant/stepbind.py _call)."""
        out = self.load.copy()
        self.load[:] = 0.0
        return out

    @property
    def gate(self) -> Gate | None:
        """The gate of the pairs the batched stepper shuts (plant/gate.py); None without the stepper, or a model that declares no pairs."""
        return None if self._stepper is None else self._stepper.gate

    @property
    def batches(self) -> bool:
        """The runner may hand it runs of steps (`run`: the kernel's, plant/stepbind.py), not one
        `step` at a time (a Python plant; a subclass that reads every step, as the retired scripted machine did)."""
        return self._stepper is not None

    def step(self) -> None:
        """One servo step: drives, air drag, physics."""
        self.step_py() if self._stepper is None else self.run(self.s + 1)

    def run(self, s_stop: int = BIG, **limits) -> None:
        """Steps up to s_stop, a limit (plant/stepbind.py Stepper.run: the caller's next event; `force`:
        the first step whatever they say) or the end of a step a drive's Python callback ran in; none for
        a Python plant."""
        if self._stepper is None:
            return
        self.sync_backlash()
        if (s := self._stepper.run(self.s, s_stop, **limits)) != self.s:
            self.s = s
            self.reads.mark_stale()

    def sync_backlash(self) -> None:
        """The drives' backlash (kin/lash.py): a crank sits beta/2 to the side its load holds it on, so its encoder reads the crank less
        `off` at the plate's pose. Taken once per batch (the plate moves little within one; the batch is the kernel's own grain), and the
        drive's servo tracks the encoder: the stepper's shaft reference is q0 + off, so the crank settles beta/2 from the encoder's target.
        Where the plate's pose has no load to rest the backlash on (a leg does not reach it, or it is singular: LashIK.offset raises), the
        offset last taken is held: the legs cannot be there, so the plate is not driven by them at that pose."""
        if self._lash is None:
            return
        pa = self.m.jnt_qposadr[self.m.joint("plate").id]
        at = (self.d.qpos[pa : pa + 7].tobytes(), self._stepper)
        if at == self._lashed:
            return  # (the plate where it was: the offset is its pose's alone, and most steps find it unmoved)
        self._lashed = at
        R = Rotation.from_quat(self.d.qpos[pa + 3 : pa + 7], scalar_first=True).as_matrix()
        try:
            self.off = self._lash.offset(pose_of(R, self.d.qpos[pa : pa + 3] * 1e3 - self.center))
        except ValueError:
            pass  # (held: see above)
        if self._stepper is not None:
            self._stepper.G[Q0 : Q0 + self.n] = self.q0 + self.off

    def step_py(self) -> None:
        """Plant STEP in Python: the reference plant/stepper.py is checked against (fast=False)."""
        t, N, d, hits = self.t, self.drive["ratio"], self.d, self.world.hits
        self.sync_backlash()
        q, qd = (
            (d.qpos[self.a_adr] - self.q0 - self.off).tolist(),
            d.qvel[self.a_dof].tolist(),
        )  # floats: numpy scalars are slow
        passive = None  # motor N·m: a disabled drive's detent (not in alpha)
        frl = self.m.dof_frictionloss
        for i, dv in enumerate(self.drives):
            th, om = N * q[i], N * qd[i]
            a = self.alpha[i] = dv.step(t, th, om)
            if a:
                self.load[i] = max(self.load[i], abs(a) / ceiling(self.servo_p, a, om))
            elif not dv.enabled:
                passive = np.zeros(self.n) if passive is None else passive
                passive[i] = -DETENT * math.sin(DETENTS * (th + dv.abs0))
            frl[self.a_dof[i]] = (
                0.0 if dv.enabled and dv.phase_off is None else self.hold
            )  # the gearbox's hold: a released drive, and one with one phase only (as the kernel)
        d.ctrl[:] = self.j0 * self.alpha
        k, dg = 1, self._drag  # plant/hit.py, as the kernel: the contact spring, sub-steps, the air
        if dg:
            B, HB, fb = *self.world.consts, self._fb
            k = hit.before(
                hits,
                d.qpos,
                d.qvel,
                d.xpos,
                d.xmat,
                self.m.geom_solref,
                self.m.geom_contype,
                self.m.body_contype,
                B,
                HB,
                *self.world.px,
                self._dt,
                self.push,
                fb,
            )
            d.xfrc_applied[dg.body, :3] = fb[:3]
        d.qfrc_applied[:], d.xfrc_applied[self._plate], x = 0, 0.0, self.ext
        if total(self.s, x.X, x.T, d.xmat[self._plate], self.wrench, x.E, self._dt):  # the world's loads
            to_xfrc(d.xmat[self._plate], x.E, d.xfrc_applied[self._plate])
        if passive is not None:
            d.qfrc_applied[self.a_dof] += passive * N / self.drive["efficiency"]
        self.m.opt.timestep = self._dt / k
        try:
            for j in range(k):
                if dg:  # (j > 0 only with a drag: k = 1 without)
                    rolling.substep(
                        j, hits, d.qpos, d.qvel, B, HB, self.push, fb, self.m.opt.gravity, d.xfrc_applied, self._dt / k
                    )
                fired = dg and impact.strike(
                    hits, d.qpos, d.qvel, self.m.geom_condim, d.xfrc_applied[self._plate], B, HB, self._dt / k, fb[9:15]
                )
                mujoco.mj_step(self.m, d)
                if fired:  # the plate's reaction was this step's only (plant/impact.py)
                    d.xfrc_applied[self._plate] -= fb[9:15]
        finally:
            self.m.opt.timestep = self._dt
        if dg:
            hit.after(hits, d.qpos, d.qvel, B, HB, self._dt, fb, self.m.opt.gravity)
        self.s += 1
        self.reads.mark_stale()

    def snapshot(self) -> tuple:
        """(time, qpos, qvel, each drive's shaft, the ball's contact state): enough to restore an
        unpowered machine (its ball parked or not as it was: the caller's). A pending macro first."""
        self.flush()
        shafts = [(dv.theta, dv.omega) for dv in self.drives]
        return self.s, self.d.qpos.copy(), self.d.qvel.copy(), shafts, self.contact()

    def restore(self, s: int, qpos, qvel, shafts, contact=None) -> None:
        """Back to a snapshot (of a plant like this one, its drives disabled)."""
        self.s, self.d.qpos[:], self.d.qvel[:] = s, qpos, qvel
        for dv, (th, om) in zip(self.drives, shafts, strict=True):
            dv.theta, dv.omega = th, om
        if contact is not None:
            self.set_contact(contact)
        self._forward()

    def advance(self, t_end: float) -> None:
        """Step until the clock passes t_end (s)."""
        end = t_end + 1e-12
        while self.t <= end:
            self.run(end=end) if self._stepper else self.step()

    def _forward(self) -> None:
        if self._stepper:
            self._stepper.open()  # its gated pairs are for the configurations it bounds (plant/gate.py)
            self.mr.reset()  # Python set the state (flushed first, by whoever set it: d at the clock)
        mujoco.mj_forward(self.m, self.d)
        self.reads.mark_synced()
