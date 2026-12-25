"""The balancer against disturbances: one trial, its metrics, the named set.

Every trial: a fresh plant, the hidden level error set (`level`, deg, roll
and pitch: an encoder zero error, host/machine/machine.py), the host balancing
(host/session/simtrial.py: camera, filter, balancer control/balancer.py) about home
(motion_space JSON, as the live machine: moved there from pose 0 first) with
the ball's certified tilt cap (min(spec, Plant.tilt_cap)), WARMUP s there
with no ball, then the ball and the disturbance. Disturbances (mm, s; directions in the plate frame at the start):
- offset: let go at rest at `xy`;
- flick: centered, then a kick of `speed` mm/s along `angle` deg at 0.5 s
  (no spin: the ball slides, then rolls on at speed/(1+k));
- push: centered, then a horizontal force, fixed in the world (a finger), on
  the ball's center from 0.5 s for `hold` s, sized to roll it at `accel`
  mm/s² on a level plate, F = m(1+k)·accel;
- drop: from `height` above the plate at `xy`, moving at `v` (mm/s);
- level: centered, nothing else (the level error alone);
- test: a ball test's `program` (control/balltests.py) as the hub runs it: the start, the program, the ball put down, the plate level (_Played).

Metrics, from the disturbance on: `settle` s until the ball stays on the
plate (gap < LANDED_MM) and within SETTLE_MM of the target to the end, at
least DWELL s (None: never), `max_r` mm, `final_rms` mm over the
last 0.5 s, `peak_tilt` deg commanded, `hop` mm the largest gap under the
ball once it has landed, `lost` (off the plate at the end: a ball that falls
stays fallen). Over the whole run, the commanded crank as a real run's guard
reads it (host/safety/accel.py guard_readings): `crank_v_peak` deg/s,
`crank_a_peak` deg/s², `crank_a_over` ticks over A_PLAN.

    uv run python -m evals.scenarios [-o DIR]  (default: core/paths.out_dir("balance"))
"""

from __future__ import annotations

import argparse
import json
import logging
from dataclasses import replace
from pathlib import Path

import numpy as np

from core import paths
from host import jsonlog
from host.safety.accel import A_PLAN, guard_readings
from hw.ball import BALLS, Ball
from hw.camera import Camera
from control.balancer import Balancer, ControlSpec
from control.balltests import START_S, program
from plant.ballbody import pivot
from control.estimator import KFSpec
from host.cal.zerogate import MotionHeld, hold_refusal
from host.session.ballplay import Play, check
from host.session.simtrial import Trial, WARMUP, lag
from host.session.modes import END_S
from evals.perturb import Perturb, apply_plant, draw_magnets, host_camera, plant_kwargs, tilt_cap, truth_ball
from plant.apart import Apart, Touching
from plant.plant import Plant
from hw.camera import CameraSpec, ball_stream
from hw.drop import DWELL, LANDED_MM, SETTLE_MM, drop_case  # noqa: F401 (drop_case: evals/montecarlo.py imports it from here)
from plant.whatif import set_j0

DURATION = 3.0
LAND = 0.3  # s after a drop before hops count

NAMED = {
    "offset": {"kind": "offset", "xy": [60, -40]},
    "flick": {"kind": "flick", "speed": 400, "angle": 30},
    "push": {"kind": "push", "accel": 600, "angle": 120, "hold": 0.5},
    "drop": {"kind": "drop", "xy": [30, 20], "height": 30, "v": [150, -80]},
    "level": {"kind": "level", "level": [1.5, -1.0]},
}
# The law's transitions (not in the baselines' NAMED set): the ball taken away at 0.5 s (forgotten LOST later: the tilt back to level)
# and put back at `back` s, at rest at `xy` (the estimate starts over from it).
TRANSITIONS = {
    "lost": {"kind": "lost", "back": 2.2, "xy": [30, 20], "duration": 4.0},
    # the target moved (host/served/realtarget.py): the ball at rest on `xy` held there, then at `at` s the target `to` (settle from then).
    # Across the plate (175 mm), and from the centre to the reach (105 mm on the 140 mm plate: host/served/realtarget.py)
    "retarget": {"kind": "retarget", "xy": [-70, 52], "at": 1.0, "to": [70, -52], "duration": 3.0},
    "reach": {"kind": "retarget", "xy": [0, 0], "at": 1.0, "to": [-98.66, -35.9], "duration": 3.0},
    # A target told while the ball rolls on a leaning plate (#1911): the same one again `again` s after a flick, and one after another before the ball
    # is at the one before
    "again": {"kind": "flick", "speed": 300, "angle": 30, "again": 0.3},
    "hurried": {"kind": "test", "program": program("G5", 0)},
}


def _stage(trial, p: Plant, truth: Ball, case: dict, t0: float) -> float:
    """The case's ball and disturbance on the warmed-up trial (flick, push scheduled from t0); the time it starts at, s."""
    kind = case["kind"]
    start = 0.0
    if kind == "offset":
        p.place_ball(case["xy"])
    elif kind == "lost":
        p.place_ball((0, 0))
        trial.runner.at(
            t0 + 0.5, lambda q: q.park_ball()
        )  # (parked: 1 m up, no contact; settle and hop count from its return)
        trial.runner.at(t0 + case["back"], lambda q: q.place_ball(case["xy"]))
        start = case["back"]
    elif kind == "drop":
        p.place_ball(case["xy"], case["height"], [*case["v"], 0])
    elif kind == "retarget":
        trial.policy.set_target(case["xy"])
        p.place_ball(case["xy"])
        trial.runner.at(t0 + case["at"], lambda q: trial.policy.set_target(case["to"]))
        start = case["at"]
    else:
        p.place_ball((0, 0))
    u = np.array([np.cos(np.radians(case.get("angle", 0))), np.sin(np.radians(case.get("angle", 0)))])
    if kind == "flick":
        start = 0.5
        trial.runner.at(t0 + start, lambda q: q.kick(case["speed"] * u))
        if "again" in case:
            trial.runner.at(t0 + start + case["again"], lambda q: trial.policy.set_target((0.0, 0.0)))
    elif kind == "push":
        start = 0.5
        R, _ = p.plate_frame()
        d = R @ [*u, 0]
        d[2] = 0  # horizontal, along the plate's start direction
        force = truth.mass * (1 + truth.k) * case["accel"] * 1e-3 * d / np.linalg.norm(d)
        trial.runner.at(t0 + start, lambda q: q.push.__setitem__(slice(None), force))
        trial.runner.at(t0 + start + case["hold"], lambda q: q.push.__setitem__(slice(None), 0.0))
    return start


class _Played:
    """Runs a test's program on a warmed-up trial, as the hub's watchdog does (host/served/realhold.py): the player from now on, `end` when the program (or
    the start's time) is up, over STILL_S after the plate is level. Called after each step (Trial.run `until`)."""

    STILL_S = 1.0  # s on the level plate, where the ball is to have come to rest

    def __init__(self, trial: Trial, p: Plant, case: dict):
        check(case["program"], trial.policy)
        self.trial, self.p, self.secs = trial, p, case["program"].secs
        self.due, self.began, self.level = p.t + START_S, None, None  # (s of the plant's clock)
        # (s of the plant's clock, then the target told, the push made)
        self.told: list[tuple[float, float, float]] = []
        self.pushed: list[tuple[float, float, float]] = []
        trial.mode.play = Play(
            case["program"],
            trial.policy,  # pyright: ignore[reportArgumentType] - a Balancer
            self.start,
            lambda x, y: self.told.append((p.t, x, y)),
            lambda t, v: self.pushed.append((t, *v)),
        )

    @property
    def longest(self) -> float:
        return START_S + self.secs + END_S + 2.0 + self.STILL_S

    def start(self, t: float) -> None:
        self.began, self.due = t, t + self.secs

    def __call__(self) -> bool:
        if not self.trial.mode.ending and self.p.t >= self.due:
            self.trial.mode.end()
        if self.trial.mode.levelled and self.level is None:
            self.level = self.p.t
        return self.level is not None and self.p.t >= self.level + self.STILL_S


def _flown(trial: Trial, p: Plant, case: dict, t0: float, duration: float) -> dict:
    """The log of the staged case; a test's also has when its program `began` and when its plate was `level` after it (s from t0; None: never), and
    the targets `told` and the pushes made in it (`pushed`: s from t0, mm and mm/s)."""
    if case["kind"] != "test":
        return trial.run(case.get("duration", duration))
    played = _Played(trial, p, case)
    log = trial.run(played.longest, until=played)
    log["began"], log["level"] = (None if at is None else at - t0 for at in (played.began, played.level))
    log["told"], log["pushed"] = ([(t - t0, x, y) for t, x, y in rows] for rows in (played.told, played.pushed))
    return log


def _motion_held(trial: Trial) -> None:
    """#1559: the boot's turn doubt holds (Enable is not refused, motion is); the motion gate refuses every move while the hold stands, so a trial
    that boots held never flies (MotionHeld, the trial's refusal in evals/montecarlo.py)."""
    if (why := hold_refusal(trial.machine)) is not None:
        raise MotionHeld(why)


def run(
    case: dict,
    ball: str = "golf",
    camera: CameraSpec | None = None,
    kf: KFSpec = KFSpec(),
    control: ControlSpec = ControlSpec(),
    seed: int = 0,
    duration: float = DURATION,
    perturb: Perturb | None = None,
    policy=None,
    servo: dict | None = None,
    j0: float | None = None,
    truth: Ball | None = None,
    contacts: bool = False,
) -> tuple[dict, dict]:
    """One trial: (metrics, log). `policy`: (nominal ball, plant, control, cone deg) -> the host's Balance policy
    (host/session/modes.py Policy); None: the Balancer of `control`. `servo`, `j0`: a refit
    machine's drive (ident/sim.py World's), the host's filter lag fitted on it. `truth`: the ball physically there when the host does not know it
    (hw/ballsample.py): the host plans with `ball`, the plant has `truth` (no `perturb` of the ball then).

    The machine is simulated without the search for contacts between its own parts (plant/apart.py: the same bits, over twice as fast).
    A trial in which two of them meet is run again from its start with those contacts, and the log says so. `contacts`: with them at once."""
    args = (case, ball, camera, kf, control, seed, duration, perturb, policy, servo, j0, truth)
    if contacts:
        return _run(*args, contacts=True)
    try:
        return _run(*args, contacts=False)
    except Touching as e:
        jsonlog.event(
            logging.getLogger(__name__), logging.WARNING, "trial_touched", f"{case['kind']}: {e}; run again with them"
        )
        return _run(*args, contacts=True)


def _machine(truth: Ball, servo: dict | None, j0: float | None, pt: Perturb, seed: int) -> Plant:
    """The trial's machine: the ball that is there, the refit drive, the perturbations of the plant."""
    p = Plant(truth, servo=servo, **plant_kwargs(pt))
    draw_magnets(p, pt, seed)
    if j0 is not None:
        set_j0(p, j0)
    apply_plant(p, pt)
    return p


def _run(
    case: dict,
    ball: str,
    camera: CameraSpec | None,
    kf: KFSpec,
    control: ControlSpec,
    seed: int,
    duration: float,
    perturb: Perturb | None,
    policy,
    servo: dict | None,
    j0: float | None,
    truth: Ball | None,
    contacts: bool,
) -> tuple[dict, dict]:
    pt = perturb or Perturb()  # the truth off the nominal the host plans with (evals/perturb.py)
    nominal = BALLS[ball]
    truth = truth_ball(nominal, pt) if truth is None else truth
    p = _machine(truth, servo, j0, pt, seed)
    looks = [] if contacts else [Apart(p).tick]
    cone = tilt_cap(p, nominal)  # certified at home, per ball: the law's tilt limit
    if cone is None:
        raise ValueError(f"{ball}: no certified Balance cone (npm run space)")
    camera = replace(ball_stream() if camera is None else camera, stamp=pt.stamp_ms * 1e-3)
    tau = lag(ball, servo, j0)
    law = Balancer(nominal.k, pivot(p), cone, control, lag=tau) if policy is None else policy(nominal, p, control, cone)
    trial = Trial(
        p,
        law,
        camera=camera,
        kf=kf,
        lag=tau,
        seed=seed,
        level=tuple(case.get("level", (0.0, 0.0))),
        base=tuple(p.home),
        host_ball=nominal,
        host_cam=host_camera(Camera(p.rig), pt) if pt.cam_mm or pt.cam_deg else None,
        host_ik=p.host_ik if pt.lash_known and pt.lash else None,
    )
    trial.runner.on_tick.extend(looks)
    attach = getattr(law, "attach", None)  # (c) a policy from outside may read the host's frames itself: most do not
    if attach is not None:  # a policy that reads the host's frames itself
        attach(trial.mode)
    _motion_held(trial)
    trial.run(trial.t_base - p.t + WARMUP)  # no ball yet: home, then held there
    t0 = p.t
    start = _stage(trial, p, truth, case, t0)
    log = _flown(trial, p, case, t0, duration)
    log["t"], log["crank_t"], log["t0"], log["cone"] = log["t"] - t0, log["crank_t"] - t0, t0, cone
    target = case["to"] if case["kind"] == "retarget" else control.target
    m = metrics(log, p, start, landing=LAND if case["kind"] == "drop" else 0.0, target=target)
    return m, log


def metrics(log: dict, p: Plant, start: float, landing: float = 0.0, target=(0.0, 0.0)) -> dict:
    t = log["t"]
    r = np.hypot(*(log["pos"] - np.asarray(target)).T)
    after = t >= start
    out = np.where(after & ((r > SETTLE_MM) | (log["gap"] > LANDED_MM)))[0]
    settle = 0.0 if not len(out) else float(t[out[-1] + 1] - start) if out[-1] < len(t) - 1 else None
    if settle is not None and start + settle > t[-1] - DWELL:
        settle = None
    edge = p.m.geom("plate").size[0] * 1e3
    lost = bool(np.hypot(*log["pos"][-1]) > edge or log["gap"][-1] < -5)
    tilt = np.hypot(log["cmd"][:, 3], log["cmd"][:, 4])
    last = t >= t[-1] - 0.5
    v, a = guard_readings(
        log["crank_t"], log["crank_q"]
    )  # the commanded crank as the real run's guard reads it (whole run)
    return {
        "crank_v_peak": float(v.max()),
        "crank_a_peak": float(a.max()),
        "crank_a_over": int(
            (a.max(axis=1) > A_PLAN).sum()
        ),  # ticks over a plan's room (A_PLAN: the cap less the trim's share)
        "settle": settle,
        "max_r": float(r[after].max()),
        "final_rms": float(np.sqrt(np.mean(r[last] ** 2))),
        "peak_tilt": float(tilt[after].max()),
        "hop": float(log["gap"][t >= start + landing].max()),
        "lost": lost,
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("-o", "--out", type=Path, default=paths.out_dir("balance"))
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    res = {}
    for ball in ("golf", "pingpong"):
        for name, case in NAMED.items():
            m, log = run(case, ball, seed=1)
            res[f"{ball}/{name}"] = {
                "case": case,
                **m,
                "target": list(ControlSpec().target),
                "trace": {
                    "t": log["t"][::2].tolist(),
                    "pos": log["pos"][::2].tolist(),
                    "est": log["est_pos"][::2].tolist(),
                    "tilt": log["cmd"][::2, 3:5].tolist(),
                    "gap": log["gap"][::2].tolist(),
                },
            }
            s = "never" if m["settle"] is None else f"{m['settle']:.2f} s"
            print(
                f"{ball:9}{name:7} settle {s:>7}  max r {m['max_r']:5.1f} mm  final {m['final_rms']:.2f} mm  tilt ≤ {m['peak_tilt']:4.1f}°  hop {m['hop']:.2f} mm{'  LOST' if m['lost'] else ''}"
            )
    (args.out / "scenarios.json").write_text(json.dumps(res))
    from evals.plots import scenario_figure  # lazy: defers matplotlib

    scenario_figure(res, args.out)
    print(f"-> {args.out}")


if __name__ == "__main__":
    main()
