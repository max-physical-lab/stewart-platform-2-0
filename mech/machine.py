"""The simulated machine for a scripted run (mech/sim.py): the host's script
on the MuJoCo plant, built as host/live.py builds a booted session (clocked
drives, the G474 firmware, the PC's tick over the USB link, each drawn from
one rng), without the session around it (no camera, no motion-space
certification: neither changes what the machine does). tests/test_mech_sim.py
pins a run to host/simulate.py's (the agent page's) at the same draws, bit for
bit without a push (a push is applied at the plate's last synced position,
which the camera and the 1 ms log sync at different steps: µm, negligible).

RecordedPlant reads the motor torque at every plant step (DT): the torque
statistics cannot come from the 1 ms log (they alias with the host rate).
What-ifs the real machine's host does not know about (the plant's alone):
J0, the rotor inertia (the drive's torque and power ceilings stay in N·m, W;
the armature at the crank follows).
"""

from __future__ import annotations

import time

import mujoco
import numpy as np

from balance.params import drive
from balance.plant import Plant
from balance.kernel import pack
from balance.servo import at_j0, load
from host.dynamics import Dynamics
from host.host import Host
from host.machine import machine_clocks, wired
from host.plan import RPM_MAX, plan_move
from host.rate import RATE
from host.runner import Runner
from host.scripts import ScriptRun
from host import world

BALL = "golf"  # the session's (host/live.py): parked, out of the world


class RecordedPlant(Plant):
    """The plant, its motor torques J0·α read at every step: per leg the envelope and the
    peak load since `take_envelope`, and from `stats_from` (s) on the peak |τ_m|, the peak
    load (|α_cmd|/ceiling(ω), 1 = saturated) and the RMS of dτ_m/dt. It reads them in `step`,
    so the runner steps it one step at a time (no runs: host/runner.py advance)."""
    batches = False

    def __init__(self, *args, j0: float | None = None, **kw):
        super().__init__(*args, **kw)
        if j0 is not None:  # the servo's cascade is in α units: its ceilings rescale, its gains do not
            self.j0 = j0
            self.servo_p.update(at_j0(self.servo_p, load()[1], j0))  # in place: the drives hold it
            if self.bank is not None:
                self.bank.P = pack(self.servo_p)
            self.drive = drive(self.rig, j0)
            self.m.dof_armature[self.a_dof] = self.drive["inertia"]
            mujoco.mj_setConst(self.m, self.d)  # the constraints' softness follows the new armature (resets
            # qpos to qpos0: the plant is still at pose 0 here)
            self._forward()
        self.stats_from = np.inf
        self.lo, self.hi, self.ld = np.full(self.n, np.inf), np.full(self.n, -np.inf), np.zeros(self.n)
        self.peak = self.peak_load = self.rough = 0.0
        self.rough_n, self.prev = 0, None
        self.wall = 0.0  # s in the physics (Plant.step) alone

    def step(self) -> None:
        t, w = self.t, time.perf_counter()
        super().step()
        self.wall += time.perf_counter() - w
        tm, li = self.j0 * self.alpha, self.take_load()  # this step's (take_load: since the last step)
        np.minimum(self.lo, tm, out=self.lo)
        np.maximum(self.hi, tm, out=self.hi)
        np.maximum(self.ld, li, out=self.ld)
        if t >= self.stats_from:
            self.peak = max(self.peak, float(np.abs(tm).max()))
            self.peak_load = max(self.peak_load, float(li.max()))
            if self.prev is not None:
                d = (tm - self.prev) / self._dt
                self.rough += float(d @ d)
                self.rough_n += self.n
        self.prev = tm

    def take_envelope(self) -> dict:
        out = {"range": np.stack([self.lo, self.hi], 1), "load": self.ld}
        self.lo, self.hi, self.ld = np.full(self.n, np.inf), np.full(self.n, -np.inf), np.zeros(self.n)
        return out

    def stats(self) -> dict:
        return {"peakTorque": self.peak, "peakLoad": self.peak_load,
                "torqueRateRms": float(np.sqrt(self.rough / max(1, self.rough_n)))}


class Run:
    """A booted machine (on at pose 0) whose host runs script `name`: its move home, then
    the script. Draws: abs0 (each drive's magnet), then from `rng` the clocks and the link,
    in host/live.py's order. rate: the host's (PC) tick, Hz; speed, acc: the firmware's F5
    fields (host/machine.py); j0: RecordedPlant."""

    def __init__(self, rig: dict, name: str, rng, abs0, rate: float = RATE, speed: float = RPM_MAX,
                 acc: int = 0, j0: float | None = None, planner: Dynamics | None = None):
        clocks, tim = self.clocks, self.tim = machine_clocks(rng)
        p = self.plant = RecordedPlant(BALL, clocks=clocks, abs0=abs0, j0=j0)
        machine, link = wired(p, tim, rng, speed=speed, acc=acc)
        self.host = Host(p.rig, rate)
        self.runner = Runner(self.host, machine, link=link)
        home = plan_move(planner or Dynamics(rig), rate, self.host.setpoint, p.home, 0.5)
        self.script = self.host.mode = ScriptRun(name, home, self.runner.next)
        if self.script.script.push:
            world.script_push(self.runner, self.script, lambda: self.host.mode is self.script)
        self.start = self.script.t0 + home.T  # plant time the script itself starts
        p.stats_from = self.start
