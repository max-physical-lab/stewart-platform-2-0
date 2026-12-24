"""The play of the drives with its side taken from the torque the gearbox gives its crank at that moment (gravity, the ball and the acceleration), where
plant/plant.py sync_backlash takes it from the pose's gravity alone: in a sway a lightly loaded leg then crosses its play twice a period.

The crank lies back from the motor's side against the torque it is pushed with: crank - encoder = -beta/2 tanh(T/T0), taken on over TAU."""

import os
import types

import numpy as np

from plant.stepper import Q0

T0, TAU = 0.02, 0.004  # N m at the crank, s


def say(text: str) -> None:
    if f := os.environ.get("LAB_PLAYLOG"):
        with open(f, "a") as out:
            out.write(text + "\n")


def by_load(plant, beta: float, spring: bool = False) -> None:
    """`spring`: no free play, the crank gives way by `beta` rad a N m (a1baa: 1.7 to 2.3 deg a N m on REAL's healthy legs)"""
    static, last = plant._lash.offset, [plant.t]
    told = [0]
    seen = {"n": 0, "cross": np.zeros(6), "side": np.zeros(6), "T": np.zeros(6), "TT": np.zeros(6), "t0": plant.t}

    def sync(self) -> None:
        d, m = self.d, self.m
        T = d.qfrc_actuator[self.a_dof] - m.dof_armature[self.a_dof] * d.qacc[self.a_dof]
        dt, last[0] = self.t - last[0], self.t
        want = -beta * T if spring else -beta / 2 * np.tanh(T / T0)
        self.off = self.off + (want - self.off) * (1.0 - np.exp(-max(dt, 0.0) / TAU))
        if self._stepper is not None:
            self._stepper.G[Q0 : Q0 + self.n] = self.q0 + self.off
        side = np.sign(np.where(abs(self.off) > beta / 4, self.off, 0.0))
        seen["cross"] += (side != 0) & (seen["side"] != 0) & (side != seen["side"])
        seen["side"] = np.where(side != 0, side, seen["side"])
        seen["n"] += 1
        seen["T"] += T
        seen["TT"] += T * T
        if self.t - seen["t0"] > 10.0:
            n = seen["n"]
            mean = seen["T"] / n
            sd = np.sqrt(np.maximum(seen["TT"] / n - mean**2, 0.0))
            say(f"t {self.t:.0f} s, crossings in 10 s {seen['cross'].astype(int).tolist()}, torque mean {mean.round(3).tolist()} sd {sd.round(3).tolist()} N m, off {np.degrees(self.off).round(2).tolist()} deg")
            seen.update(n=0, cross=np.zeros(6), T=np.zeros(6), TT=np.zeros(6), t0=self.t)
            if told[0] < 3:
                told[0] += 1
                from scipy.spatial.transform import Rotation

                from kin.crank import pose_of

                pa = m.jnt_qposadr[m.joint("plate").id]
                R = Rotation.from_quat(d.qpos[pa + 3 : pa + 7], scalar_first=True).as_matrix()
                by = np.degrees(static(pose_of(R, d.qpos[pa : pa + 3] * 1e3 - self.center)))
                say(f"  by the pose's gravity it would be {by.round(2).tolist()} deg")

    plant.sync_backlash = types.MethodType(sync, plant)
