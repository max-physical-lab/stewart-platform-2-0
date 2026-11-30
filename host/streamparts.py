"""The stream filter's pure parts (P1.14b2: one stream filter for both rigs; the real path imports it, so no simulator here): the budget's
answer at one pose (Local), the gravity limit (GravityLimit), and the crank rig's budget (CrankBudget: host/safety/accel.A_PLAN is the room).
The platform's StreamBudget (dynamics, mujoco) stays in host/streambudget.py and imports these."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import numpy as np


class Budget(Protocol):
    """What the one stream filter asks of a budget: its speed ceiling W (rad/s) and chatter C (rad/s²), and its answer at a pose (Local, or None
    at the edge of reach). StreamBudget (the platform's dynamics) and CrankBudget (the crank rig's) both are one."""

    W: float
    C: float
    a_crank: float  # rad/s², the crank's own acceleration cap (the transmission's X68 cap, host/safety/accel.py): |J·a| is held to it


    def at(self, pose) -> Local | None: ...


class GravityLimit(ValueError):
    """A pose where gravity alone takes a drive's whole stream room (half its ceiling at W): the stream
    cannot be shaped there. The filter stops short of it (host/setpoint.py), never in a host tick."""

    def __init__(self, pose, legs):
        self.pose, self.legs = [float(x) for x in pose], [int(i) for i in legs]
        super().__init__(f"gravity alone exceeds the acceleration budget of legs {self.legs} at "
                         f"[{', '.join(f'{x:.1f}' for x in self.pose)}]")




@dataclass(frozen=True)
class Local:
    """The budget at one pose: J crank rate per pose rate, A motor acceleration
    per pose acceleration (= per_torque·M·J), the drives' catch-up modes
    (V, y: catch_up) with VA = Vᵀ·A, room per leg (rad/s²: half the ceiling
    at W, less gravity)."""
    J: np.ndarray
    A: np.ndarray
    V: np.ndarray
    y: np.ndarray  # (samples, n)
    VA: np.ndarray
    room: np.ndarray

    def peak(self, a) -> np.ndarray:
        """Each drive's peak |α_cmd| (rad/s²) after a step to pose acceleration
        a: max over t of |H(t)·A·a| = |V·(y(t) ∘ Vᵀ·A·a)|, and the steady |A·a|."""
        return np.maximum(np.abs(self.A @ a), np.abs((self.y * (self.VA @ a)) @ self.V.T).max(axis=0))




class CrankBudget:
    """The stream filter's budget on the crank-level rig (P1.14b2: one stream filter for both rigs). The crank rates are the joint rates (J = I);
    each leg's acceleration is its own (A = I, no catch-up: V = I, y = 1); each leg's room is the one safety layer's plan room (host/safety/accel.A_PLAN,
    deg/s² → rad/s²); W is the rig's speed ceiling (`w_deg`, deg/s → rad/s). No gravity: the crank rig has no pose to hold against, and no chatter
    budget of its own (C = 0): the ceiling is the rig's, not the platform's drives'."""

    def __init__(self, w_deg: float, a_deg: float):
        self.W, self.C, self.a_crank = float(np.radians(w_deg)), 0.0, float(np.radians(a_deg))
        eye = np.eye(6)
        self._local = Local(J=eye, A=eye, V=eye, y=np.ones((1, 6)), VA=eye, room=np.full(6, np.radians(a_deg)))

    def at(self, pose) -> Local:
        return self._local

    def holds(self, pose, dyn=None) -> bool:
        return True
