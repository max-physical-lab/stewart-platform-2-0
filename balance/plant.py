"""The machine's physics: MuJoCo platform + fitted drives + a ball.

web/assets/stewart.xml (twin/mjcf.py) with, at load (MjSpec):
- the crank servos replaced by the fitted SERVO42D (balance/servo.py) on the
  motor shaft, as mech/rigid.py (was web/sim/sim.js): ctrl = motor torque J0·α_cmd, applied
  through the gear η·N; the rotor, pulleys and belts reflected onto the
  crank joint as armature (balance/params.py). Joint damping is zeroed: the
  drive's losses are in the servo fit, joint friction is not modeled (as in
  the rigid model, mech/rigid.py: tests/test_balance_plant.py compares them).
- the drives at the servo's DT (1e-4 s), as fitted; MuJoCo at `macro` DTs where nothing fast is near (multirate.py);
- a ball (balance/ball.py) on the plate collider, with quadratic air drag; its impacts an event (balance/impact.py);
- the world's loads (xfrc_applied on the plate) and a weight's body on it (balance/external.py);
- without the visual meshes (group 2, 97 % of the faces): the camera's sightline casts against a
  model of their own, built on its first ray (`visual`), the table's height comes from the full
  model's world body (balance/visual.py); MuJoCo's asset cache off.
Each step is one plain mj_step: nothing in the model is re-posed from Python.

No host here: the drives (balance/drive.py: a SERVO42D each, with its enable state and protections) take
frames (`f5` to all, or `drives[i]`) and hold their last target; the firmware that turns the host's crank
angles into frames, and the host itself, are host/machine.py and host/host.py. `powered`: the drives
start enabled, zeroed at pose 0 (a booted machine: a plant nobody commands holds pose 0); else disabled,
the shaft free. A disabled drive gives no torque: the cranks are back-driven by the load against the
motor's detent and friction (balance/params.py `DETENT`, `FRICTION`: placeholders, docs/simulation.md).
`clocks` (period, phase per drive): the drives take frames off the CAN buses, one per tick
(balance/drive.py clocked; the live machine); else each command after its lumped delay (the fitted `td`).
The model must be constrained for the current motion space (twin/constrain.py: its R1 ranges and
signature; else refused). The crank ctrlrange it carries is an angle: the motors drop it. What a
command may ask is the host's to check (twin/space.py), not the physics'.
Units: the API speaks mm, deg (poses) and s; MuJoCo runs in m, rad.
"""

from __future__ import annotations

import gc
import json
import math
import os
import xml.etree.ElementTree as ET
from pathlib import Path

import mujoco
import numpy as np

from source import provenance

from .ball import BALLS, Ball, Drag, add_ball
from .ballworld import BallWorld, add_world, place_table
from .reads import Reads
from . import hit, impact
from .control import pivot
from .params import DETENT, DETENTS, FRICTION, OMEGA_C, drive
from .bank import DriveBank
from .drive import Drive
from .external import External, add_load, to_xfrc, total
from .fresh import check_fresh
from .servo import MACHINE_VDC, ceiling, load, with_vdc
from .macro import Macro
from .stepper import BIG, Stepper
from .visual import Visual, split, world_lowest
from .whatif import set_j0

ASSETS = Path(__file__).resolve().parent.parent / "web" / "assets"
MM = 1e-3
MACRO_DEFAULT = 5  # DT steps per MuJoCo step (balance/multirate.py): host/delivery.py measures on it
MACRO = int(os.environ.get("SP2_MACRO", MACRO_DEFAULT))  # the plants' default (SP2_MACRO=1: single-rate)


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


class Plant(BallWorld, Reads):
    def __init__(self, ball: Ball | str | None = "golf", xml: Path = ASSETS / "stewart.xml", powered: bool = True, abs0=None,
                 clocks=None, fast=True, vdc: float | None = MACHINE_VDC, surveyed: bool = True, macro: int | None = None, servo: dict | None = None):
        rig = json.loads((xml.parent / "rig.json").read_text())
        self.signature, self.home, envelope = _constrained(xml)  # home: mm, deg, about pose 0
        provenance.check("build", path=xml.parent / "provenance.json")  # its STEPs or materials changed since: refused
        check_fresh(xml, self.signature, surveyed)  # the assets it was built for, its contacts checked for them (balance/fresh.py)
        p, fixed = load()  # vdc: the dq motor's ceiling at this supply; None: the bench's fitted P/|ω|
        self.servo_p = {**(p if vdc is None else with_vdc(p, fixed, vdc)), **(servo or {})}  # servo: ident/sim.py's hidden drive
        self.drive = drive(rig, fixed["j0"])
        self.j0, dt = fixed["j0"], self.servo_p["dt"]
        mujoco.mj_setCacheCapacity(mujoco.mj_getCache(), 0)  # MuJoCo's process-wide copy of every decoded
        #   mesh, for a recompile: 478 MB of stewart.xml's, in every sim process, kept for ~nothing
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
            add_world(spec)  # the parts and the table it can hit
        add_load(spec)
        vis = split(spec)  # the CAD's shapes: the camera's alone, a model of their own (balance/visual.py)
        self.visual = Visual(vis) if vis is not None else None
        self.m = spec.compile()
        del spec, vis
        gc.collect()  # the spec's compiled meshes sit in a cycle: hundreds of MB until a collection
        # before any MjData: it computes the world's geoms once; without the visual meshes, from the full model's
        self.table = place_table(self.m, world_lowest(xml) if self.visual else None)
        self.d, self.n = mujoco.MjData(self.m), self.m.nu
        self._dt, self._plate = self.m.opt.timestep, self.m.body("plate").id
        self._drag = Drag(self.m, self.ball) if self.ball else None
        self._fb = np.zeros(15)  # step_py's balance/hit.py, impact.py scratch (the kernel's: Stepper.fb)
        self.a_adr = np.array([self.m.jnt_qposadr[self.m.actuator_trnid[i, 0]] for i in range(self.n)])
        self.a_dof = np.array([self.m.jnt_dofadr[self.m.actuator_trnid[i, 0]] for i in range(self.n)])
        self.q0 = self.d.qpos[self.a_adr].copy()  # crank angles at pose 0 (= web/kin q[0] = 0)
        self.rig, self.center = rig, np.asarray(rig["platform"]["center"], float)
        plate = self.m.geom("plate")
        self.plate_top = (plate.pos[2] + plate.size[1]) / MM  # mm above the plate body origin
        self.ext = External(self.m, dt, self.plate_top * MM)  # the world's loads, the weight (balance/external.py)
        self._ball_world()  # the table, the ball's contact state and constants (balance/ballworld.py)
        self._envelope = envelope  # home.balance | None: checked when tilt_cap is read
        abs0 = np.zeros(self.n) if abs0 is None else abs0
        clocks = [None] * self.n if clocks is None else clocks  # (period, phase) each: clocked drives (CAN)
        if fast:  # the drives as arrays, the step in numba (balance/stepper.py: the same bits)
            self.bank = DriveBank(self.servo_p, None, abs0, clocks, n=self.n)
            self.drives = self.bank.views
        else:  # the Python reference
            self.bank, self.drives = None, [Drive(self.servo_p, None, abs0[i], clocks[i]) for i in range(self.n)]
        for dv in self.drives:
            dv.enabled = powered
        self.push = np.zeros(3)  # N (world) on the ball's center: a disturbance (a finger, wind)
        self.wrench = np.zeros(6)  # N, N·m (world) on the platform about its center: a script's push
        self.s, self.alpha, self.load = 0, np.zeros(self.n), np.zeros(self.n)  # load: peak |α|/ceiling since take_load()
        self._stepper = Stepper(self, self.bank, (DETENT, DETENTS, FRICTION, OMEGA_C),  # read once
                                macro=MACRO if macro is None else macro) if fast else None  # step_py: every DT
        self.mr = self._stepper.mr if self._stepper else Macro(self.n, 1, 0.0, dt)  # balance/macro.py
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
        """The balancer's tilt cap at home for this ball (balance/envelope.py): the whole cone certified
        about its pivot (balance/cone.py), so a ball whose pivot moved since is refused. None: a ball of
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
        if "cone" not in rec:  # the sampled cap alone: 0.03° over the cone it covers (balance/envelope.py)
            raise RuntimeError(f"{b.name}: home.balance's cap is sampled, not the certified cone: run `uv run python -m balance.envelope`")
        return float(rec["cap"])

    @property
    def ratio(self) -> float:
        return self.drive["ratio"]

    set_j0 = set_j0  # the rotor inertia what-if (balance/whatif.py), for a plant as built

    def f5(self, targets, speed: float, acc: int) -> None:
        """One F5 frame to every drive now: motor angles (rad, from pose 0), speed (RPM), acc (0–255)."""
        for dv, x in zip(self.drives, targets):
            dv.f5(self.t, float(x), speed, acc)

    def cranks(self) -> tuple[np.ndarray, np.ndarray]:
        """Crank angles (rad, MJCF A qpos), rates (rad/s): the encoders' truth (in a macro: its prediction)."""
        if self.mr.pending():
            return self.mr.cranks()
        return self.d.qpos[self.a_adr].copy(), self.d.qvel[self.a_dof].copy()

    def _lag(self) -> float:  # s d is behind the clock: a coarse macro's pending steps (Reads.view)
        return self.mr.lag()

    def flush(self) -> None:
        """MuJoCo stepped over a coarse macro's pending steps now: d is the clock's state."""
        if self._stepper is not None and self.mr.arm_flush():
            self._stepper.run(self.s, self.s)
            self.synced = False

    def take_load(self) -> np.ndarray:
        """Peak |α_cmd| of each drive's ceiling (1 = saturated) since the last call (zeroed in place: the
        kernel's argument stays the same array, balance/stepper.py _call)."""
        out = self.load.copy()
        self.load[:] = 0.0
        return out

    @property
    def batches(self) -> bool:
        """The runner may hand it runs of steps (`run`: the kernel's, balance/stepper.py), not one
        `step` at a time (a Python plant; a subclass that reads every step: mech/machine.py)."""
        return self._stepper is not None

    def step(self) -> None:
        """One servo step: drives, air drag, physics."""
        self.step_py() if self._stepper is None else self.run(self.s + 1)

    def run(self, s_stop: int = BIG, **limits) -> float | None:
        """Steps up to s_stop, a limit (balance/stepper.py Stepper.run: the caller's next event; `force`:
        the first step whatever they say) or the end of a step a drive's Python callback ran in (-> the
        firmware's wake if the kernel rewoke it, else None); none for a Python plant."""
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
        k, dg = 1, self._drag  # balance/hit.py, as the kernel: the contact spring, sub-steps, the air
        if dg:
            B, HB, fb = *self._ball_b, self._fb
            k = hit.before(self.hits, d.qpos, d.qvel, d.xpos, d.xmat, self.m.geom_solref, self.m.geom_contype,
                           self.m.body_contype, B, HB, *self._px, self._dt, self.push, fb)
            d.xfrc_applied[dg.body, :3] = fb[:3]
        d.qfrc_applied[:], d.xfrc_applied[self._plate], x = 0, 0.0, self.ext
        if total(self.s, x.X, x.T, d.xmat[self._plate], self.wrench, self.m.opt.gravity, x.E, self._dt):  # the world's loads
            to_xfrc(d.xmat[self._plate], x.E, d.xfrc_applied[self._plate])
        if passive is not None:
            d.qfrc_applied[self.a_dof] += passive * N / self.drive["efficiency"]
        self.m.opt.timestep = self._dt / k
        try:
            for j in range(k):
                if j and dg:  # (j > 0 only with a drag: k = 1 without)
                    hit.sub_air(self.hits, d.qpos, d.qvel, B, HB, self.push, fb[6:])
                    d.xfrc_applied[dg.body, :3] = fb[6:9]
                fired = dg and impact.strike(self.hits, d.qpos, d.qvel, self.m.geom_condim,
                                             d.xfrc_applied[self._plate], B, HB, self._dt / k, fb[9:15])
                mujoco.mj_step(self.m, d)
                if fired:  # the plate's reaction was this step's only (balance/impact.py)
                    d.xfrc_applied[self._plate] -= fb[9:15]
        finally:
            self.m.opt.timestep = self._dt
        if dg:
            hit.after(self.hits, d.qpos, d.qvel, B, HB, self._dt, fb, self.m.opt.gravity)
        self.s += 1
        self.synced = False

    def snapshot(self) -> tuple:
        """(time, qpos, qvel, each drive's shaft, the ball's contact state): enough to restore an
        unpowered machine (its ball parked or not as it was: the caller's). A pending macro first."""
        self.flush()
        shafts = [(dv.theta, dv.omega) for dv in self.drives]
        return self.s, self.d.qpos.copy(), self.d.qvel.copy(), shafts, self.contact()

    def restore(self, s: int, qpos, qvel, shafts, contact=None) -> None:
        """Back to a snapshot (of a plant like this one, its drives disabled)."""
        self.s, self.d.qpos[:], self.d.qvel[:] = s, qpos, qvel
        for dv, (th, om) in zip(self.drives, shafts):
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
            self._stepper.open()  # its gated pairs are for the configurations it bounds (balance/gate.py)
            self.mr.reset()  # Python set the state (flushed first, by whoever set it: d at the clock)
        mujoco.mj_forward(self.m, self.d)
        self.synced = True
