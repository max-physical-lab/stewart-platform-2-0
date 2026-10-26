"""Heave strokes on the MuJoCo plant (measured, not derived), and the rig
the oracle catches (catching/oracle.py) run on.

The host (host/host.py, 800 Hz) streams a planned heave Path (`Track`) to
the simulated machine (virtual G474, SERVO42D drives, CAN delays:
host/machine.py) over the plant (balance/plant.py). No camera, no safety
gate: these runs bound what a perfect estimator could do.
`stroke`: how fast the plate really goes down against the command, and the
drive load (1 = torque ceiling incl. the voltage limit) per phase.

The machine is built as the live session builds it (`live_machine`). The
host's setpoints lead the plan by LAG: the lead with the smallest stroke error
there (500 mm/s: 3.86 ms 1.13 mm, 5.0 0.56, 5.5 0.31, 5.75 0.37, 6.0 0.49;
800 mm/s at 5.5: 0.56); 3.86 ms (fit_lag, roll 3° at 4 Hz) was the plant's
without the USB link and the G474's delivery. The plant does not model
the drive's limit cycle above the host's cap (balance/servo.py RPM_MAX), so strokes past its V(z) are flagged
(`over_cap`) and are not evidence; `on_stop`: the stroke reached the R1 stop.

    uv run python -m catching.stroke [-o design/out/catching]
"""

from __future__ import annotations

import argparse
import json
import math
import warnings
from pathlib import Path as FPath

import mujoco
import numpy as np

from balance.plant import Plant
from host.host import Host
from host.machine import RPM_MAX, SimMachine, machine_clocks
from host.runner import Runner
from host.usb import Link

from .flight import crossing, fly
from .machine import heave_cap, wait_z
from .traj import G_MM, Path, ramp_time

# The catching gate's own follow-error bound (gates.py `over23_ms`): the bench's 0x9D
# start value (23° motor, cleared unloaded with no false trip). The sim drives'
# 0x9D sits at host/fwboot.py STALL_ERR (129°, from the 2500 RPM cap); the gate
# keeps the tighter 23° so its baseline and meaning do not move with the trip.
FOLLOW_ERR = math.radians(23)

LAG = 0.0055  # s: the plate behind its setpoint on the live machine (module doc)
A_MAX = 30000.0  # mm/s²: planned heave acceleration (stroke(): within V(z), 500 mm/s tracked to 0.31 mm)
Z_STOP = -20.0  # mm: below this the plate is on the R1 stop (stroke(800, 15000) ended at −20.4)
SETTLE = 0.25  # s holding the start pose before anything moves


def live_machine(ball, seed: int = 0):
    """(plant, machine, link()) built as the live session builds them (host/live.py _build): drawn drive
    and G474 clocks, the F5 speed field at the host cap; link() the PC's tick and USB (call it once the
    machine is set: its first status)."""
    clocks, tim = machine_clocks(np.random.default_rng([seed, 2]))
    p = Plant(ball, clocks=clocks)
    sim = SimMachine(p, speed=RPM_MAX, tim=tim)
    return p, sim, lambda: Link(np.random.default_rng([seed, 3]), (tim[0], p.t + tim[1]), sim.status())


def sensed(truth, camera=None, seed: int = 0, level=(0.0, 0.0), ext=None, zero=None):
    """A trial's machine (live_machine), its hidden level error, its host and the camera on it:
    (plant, machine, host, sensor, link()) — catching/trial.py's and returning/trial.py's start.
    `ext` (balance/exttrack.py ExtOpt): external cameras too; `sensor` is then both on one runner (`Sensors`),
    the host's mode told to take the views (`mode.use_ext(ext.only)`: the trial builders do it)."""
    from balance.sensor import Sensor

    p, sim, link = live_machine(truth, seed)
    sim.level(*level, extra=zero)  # (zero: crank rad of homing residual on top of the tilt)
    host = Host(p.rig)  # (Host before Sensor, as the tuple always built them)
    sensor = Sensor(p, camera, seed)
    if ext is not None:
        from balance.exttrack import Sensors

        sensor = Sensors(sensor, ext.build(p, sensor.cam, seed))
    return p, sim, host, sensor, link


def rig(ball: str | None = "golf", seed: int = 0) -> tuple[Plant, Host, Runner]:
    p, sim, link = live_machine(ball, seed)
    host = Host(p.rig)
    return p, host, Runner(host, sim, link=link())


def go_to(p: Plant, host: Host, run: Runner, z: float, T: float = 0.5) -> None:
    """From pose 0 to (0, 0, z) on a quintic, then hold SETTLE s (the plant boots at pose 0)."""
    host.mode = Track(Path(0.0, p.t).to(p.t + T, (z, 0, 0)), 0.0)
    run.advance(p.t + T + SETTLE)


class Log:
    """Per-step truth rows [t, plate z, the ball's gap, its world vz, the
    ball–plate normal force (N)] (mm, s); the drives' peak load, their largest
    following error |0x39| (motor rad), the longest any drive stayed past
    FOLLOW_ERR (`over`, s) and whether any tripped."""

    def __init__(self, p: Plant):
        self.p = p
        self.rows: list = []
        if p.ball:
            self.bg, self.pg = p.m.geom("ball").id, p.m.geom("plate").id
        self.f6 = np.zeros(6)
        self.b: dict | None = None
        self.now = np.zeros(p.n)
        self.load: list = []  # per step: the highest drive load (1 = saturated)
        self.err = 0.0
        self.over, self._since = 0.0, np.full(p.n, np.nan)  # s past FOLLOW_ERR: longest, and since when now
        self.tripped = False

    def force(self) -> float:
        p, d = self.p, self.p.d
        for i in range(d.ncon):
            c = d.contact[i]
            if {c.geom1, c.geom2} == {self.bg, self.pg}:
                mujoco.mj_contactForce(p.m, d, i, self.f6)
                return float(self.f6[0])
        return 0.0

    def take(self) -> None:
        p = self.p
        z = p.pose()[2]
        row = [p.t, z]
        self.b = None  # this row's ball_state and |0x39| (a caller after `take` reads them, not the plant again)
        if p.ball and p.placed:
            b = self.b = p.ball_state()
            row += [b["pos"][2], b["world_vel"][2], self.force()]
        else:
            row += [np.nan, np.nan, 0.0]
        self.rows.append(row)
        self.load.append(float(p.take_load().max()))
        errs = self.now = np.array([abs(dv.read_err()) for dv in p.drives])
        self.err = max(self.err, float(errs.max()))
        past = errs > FOLLOW_ERR
        self._since[~past] = np.nan
        self._since[past & np.isnan(self._since)] = p.t
        if past.any():
            self.over = max(self.over, float(p.t - np.nanmin(self._since)))
        self.tripped |= any(dv.tripped for dv in p.drives)

    def array(self) -> np.ndarray:
        return np.array(self.rows)


class Track:
    """Host mode: the planned heave at absolute plant time, `lag` s ahead."""

    def __init__(self, path: Path, lag: float = LAG):
        self.path, self.lag = path, lag

    def pose(self, t: float, host) -> np.ndarray:
        return np.array([0, 0, self.path.at(t + self.lag), 0, 0, 0])


def stroke(u: float, a: float = A_MAX, z0: float = 60.0, cruise: float = 0.04, lag: float = LAG) -> dict:
    """Down-stroke from z0 at u mm/s (planned accel a): achieved velocity and load."""
    p, host, run = rig(None)
    go_to(p, host, run, z0)
    t0 = p.t + 0.02
    Ta = ramp_time(u, a)
    path = (Path(z0, t0).to(t0 + Ta, (z0 - u * Ta / 2, -u, 0)).cruise(t0 + Ta + cruise))
    zc = path.state[0]
    path.to(path.t + Ta, (zc - u * Ta / 2, 0, 0))
    _, (zs, vs, _) = path.span(t0)
    over_cap = bool((np.abs(vs) > 1.01 * heave_cap(zs, RPM_MAX) + 1).any())
    host.mode = Track(path, lag)
    p.take_load()
    log = Log(p)
    while p.t < path.t + 0.1:
        run.step()
        log.take()
    L, load = log.array(), np.array(log.load)
    v = np.gradient(L[:, 1], L[:, 0])
    t = L[:, 0]
    win = (t > t0 + Ta + lag) & (t < t0 + Ta + cruise)
    plan = np.array([path.at(x) for x in t])
    phases = {"accel": (t0, t0 + Ta), "cruise": (t0 + Ta, t0 + Ta + cruise), "brake": (t0 + Ta + cruise, path.t)}
    return {"u": u, "a": a, "z0": z0, "v_cruise_mean": float(-v[win].mean()), "v_cruise_min": float(-v[win].max()),
            "v_cruise_max": float(-v[win].min()), "track_mm": float(np.abs(L[:, 1] - plan).max()),
            "load": {k: {"max": float(load[(t >= a0) & (t < a1)].max()),
                         "saturated": float((load[(t >= a0) & (t < a1)] >= 0.999).mean())}
                     for k, (a0, a1) in phases.items()},
            "z_end": float(L[-1, 1]), "over_cap": over_cap, "on_stop": bool(L[:, 1].min() < Z_STOP)}


def ball_fall(p: Plant, height: float, v_imp: float) -> tuple[float, float]:
    """Place the ball `height` mm above the plate top (plate still), moving
    down so it would reach the plate at v_imp mm/s (drag included: the
    launch speed is solved). Returns (t of contact if the plate stays put, launch speed)."""
    b = p.ball
    assert b is not None
    vz = -math.sqrt(max(v_imp ** 2 - 2 * G_MM * height, 0.0))
    for _ in range(30):  # fixed-point on the launch speed: drag takes out ~err
        t, ps, vs = fly([0, 0, height * 1e-3], [0, 0, vz * 1e-3], b, dt=1e-4, t_max=1.0, z_stop=-1e-3)
        c = crossing(t, ps, vs, 0.0)
        err = -c["v"][0, 2] * 1e3 - v_imp
        if abs(err) < 0.05:
            break
        vz += err
    else:  # a drop from rest cannot reach v_imp through drag (impact speed is quadratic in a ~0 launch speed): that deficit is drag's, 0.02 % of v_imp
        if abs(err) > 1e-3 * v_imp:
            warnings.warn(f"ball_fall: launch speed off by {err:.2f} mm/s at the plate", stacklevel=2)
    p.place_ball((0, 0), height, (0, 0, vz))
    return p.t + float(c["t"][0]), vz


def free_fall(z_mm: float, vz_mm: float, ball, t_max: float = 3.0):
    """Ball bottom height (mm) and velocity of a vertical free flight with drag, from (z, vz)."""
    t, ps, vs = fly([0, 0, z_mm * 1e-3], [0, 0, vz_mm * 1e-3], ball, dt=1e-4, t_max=t_max)
    return t, ps[:, 0, 2] * 1e3, vs[:, 0, 2] * 1e3


def main() -> None:
    ap = argparse.ArgumentParser(description="heave strokes on the plant")
    ap.add_argument("-o", "--out", default="design/out/catching")
    out = FPath(ap.parse_args().out)
    out.mkdir(parents=True, exist_ok=True)
    rows = [stroke(u, a, z0=wait_z()) for u in (300, 500, 650, 800) for a in (15000.0, 30000.0, 60000.0)]
    (out / "stroke.json").write_text(json.dumps(rows, indent=1))
    for r in rows:
        print(r["u"], r["a"], round(r["v_cruise_mean"]), round(r["track_mm"], 2), r["load"]["cruise"],
              "over V(z)" * r["over_cap"], "on the R1 stop" * r["on_stop"])


if __name__ == "__main__":
    main()
