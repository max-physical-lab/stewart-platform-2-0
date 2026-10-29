"""One catch on the simulated machine: the host (host/catch.py) alone sees the ball.

A fresh plant whose ball is `truth` (the host plans with the nominal one,
balance/ball.py BALLS: a randomized e, μ, Cd is a model error it does not
know), the hidden level error, the camera (latency, noise), the host at 800 Hz
in Catch mode with Balance behind it (balance/scenarios.py's balancer: the
ball's certified tilt cap, the fitted lag), all on the plant's clock
(host/runner.py), built as the live session builds it (host/live.py: drawn
drive and G474 clocks, the F5 speed field at the host cap, USB). The machine rises to the wait pose, WARMUP s later the ball
is let go at `xy` (plate frame mm from the center), `height` mm above the
plate top, moving at `v` (mm/s, world); with `hold`, it is held there in view for that long first.

Metrics (from the release on; mm, s):
- lost: off the plate (or below it) at the end;
- touches, holds: the planned events executed; plans, failed (no feasible plan), replan wall
  time (max, ms) and the Catch tick's (p99, max µs; the host's budget is 0.2 ms);
- landing: the first contact after the last flight the planner would plan
  (above SETTLED_HOP, before the hand-off; hops below Catch's HAND_HOP
  that follow it die out under Balance and count in `hop`), its closing speed land_v_rel
  (mm/s) and peak force (N); docked: it came within −20…+30 ms of a planned dock;
- hop: the largest gap after landing + 5 ms; settle: first contact until
  the gap stays < SEATED_MM (None: never); handoff: landing until Balance;
- plan_acc_max (mm/s²: the executed heave plan's), follow_err_deg (the
  drives' largest following error), tripped (0x9D), first_impulse (N·s:
  m(1+e)·v_rel of the first contact, the true e), r_end (mm from the
  balancer's target at the end).

    run({"xy": [20, 0], "height": 100, "v": [0, 0, 0]}, "golf") -> (metrics, log)
"""

from __future__ import annotations

import gc
import math
from dataclasses import replace

import numpy as np

from balance.ball import BALLS, Ball
from balance.certcap import certified
from balance.control import Balancer, ControlSpec, pivot
from balance.estimator import KFSpec
from balance.plant import Plant
from balance.scenarios import lag as fit_lag
from balance.sensor import CameraSpec
from host.catch import Catch, CatchSpec
from host.flight import FlightSpec
from host.modes import Balance
from host.machine import RPM_MAX
from host.runner import Runner

from .machine import assets
from .offtick import metrics as offtick_metrics, offtick, timed
from .oracle import SEATED_MM, SETTLED_HOP
from .plan import warm
from .steer import SteerCatch
from .stroke import Log, sensed
from . import worlderr
from .tickwarm import warm as tickwarm
from .worlderr import NOMINAL, WorldErr

WARMUP = 0.3  # s at the wait pose before the release
SAT_MS, OVER_MS = 20.0, 100.0  # a drive saturated this long, past 23° this long: a limit broken (catching/gates.py)
REST_R, REST_V, REST_GAP, REST_AVG = 5.0, 50.0, 2.0, 0.05  # at rest (quality): mm from the target, mm/s on the
# plate over REST_AVG s, mm above it (Balance holds the ball in a limit cycle of 1–2 mm, 1–25 mm/s)
DURATION = 2.5  # s after it


def run(case: dict, ball: str = "golf", truth: Ball | None = None, camera: CameraSpec | None = None,
        spec: CatchSpec = CatchSpec(), flight: FlightSpec = FlightSpec(), seed: int = 0,
        level=(0.0, 0.0), duration: float = DURATION, catch: type[Catch] = SteerCatch, hold: float = 0.0, ext=None,
        told: bool | str = False, on_step=None, planner: str = "tick",
        world: WorldErr = NOMINAL, hidden=None) -> tuple[dict, dict]:
    """`ext` (balance/exttrack.py ExtOpt): external cameras feed the flight filter (None: the camera under the plate
    alone, as ever). `told`: the host is told the release at once (host/extfeed.py `expect`: the exact release state on
    the nominal flight; "hold": and the cameras no longer correct it, the L3 ceiling); its decision is in the metrics' "told".
    `on_step(p, catch, t0)`: after every step from the release on (catching/trace.py). `planner`: "tick" (the plans in
    the frame's call) or catching/offtick.py's MODES. `world`: the real machine's calibration errors (catching/worlderr.py).
    `hidden`: a bring-up's machine and host (ident/sessions.py): see `setup`."""
    p, runner, live, control = setup(ball, truth, camera, spec, flight, seed, level, catch, ext, planner, world, hidden)
    enabled = gc.isenabled()
    try:
        return _play(p, runner, live, control, case, spec, duration, hold, told, on_step)
    finally:  # the caller's collector as it was; tickwarm's freeze of the setup undone (else every trial in a pool
        gc.unfreeze()  # worker stays frozen: its plant and cycles never collected, memory growing per trial)
        (gc.enable if enabled else gc.disable)()


def _play(p: Plant, runner: Runner, live, control: ControlSpec, case: dict, spec: CatchSpec, duration: float,
          hold: float, told, on_step) -> tuple[dict, dict]:
    runner.advance(p.t + spec.rise + WARMUP)
    p.place_ball(case["xy"], case["height"], case.get("v", (0.0, 0.0, 0.0)))
    if hold > 0:  # held still where it starts (a hand, a holder), in the camera's view, then let go
        at, until = p.ball_state()["world"].copy(), p.t + hold
        while p.t < until:
            runner.step()
            p.release_ball(at, case.get("v", (0.0, 0.0, 0.0)))
    t0 = p.t
    told_ = None
    if told:
        s0 = p.ball_state()
        told_ = live.expect(s0["world"], s0["world_vel"], runner.host.t, hold=told == "hold")
    p.take_load()
    live.stats["tick_s"].clear()  # from the release on
    if "rl_tick_s" in live.stats:
        live.stats["rl_tick_s"].clear()
    if "step_s" in live.stats:
        live.stats["step_s"].clear()
        live.stats["step_t"].clear()
        gc.disable()  # the real-time host's: no automatic collection while a ball is in play (a full one took 16–48 ms,
        # the first-generation one ~1 ms); `run` restores the caller's state after it, as the live host would when idle
    log = Log(p)
    xy, extra = [], []  # the ball's plate-frame xy; [the plate's tilt (deg), the ball's speed on it (mm/s)]
    tang = []  # |the ball's world xy velocity|, |its xy velocity relative to the plate| (mm/s), |its spin's xy| (rad/s)
    sent = []  # (host t, crank angles sent) per host tick
    while p.t < t0 + duration:
        runner.step()
        log.take()
        if on_step is not None:
            on_step(p, live, t0)
        if not sent or runner.host.t > sent[-1][0]:
            sent.append((runner.host.t, runner.host.q.copy()))
        b = p.ball_state() if p.placed else None
        xy.append(b["pos"][:2] if b is not None else np.full(2, np.nan))
        extra.append((float(np.hypot(*p.pose()[3:5])), float(np.linalg.norm(b["vel"])) if b is not None else np.nan))
        tang.append((float(np.hypot(*b["world_vel"][:2])), float(np.hypot(*b["vel"][:2])), float(np.hypot(*b["spin"][:2])))
                    if b is not None else (np.nan,) * 3)
    m = {**metrics(log, np.array(xy), live, p, t0, control.target), **limits(log, sent, p)}
    m["lost"] = m["lost"] or bool(m["violated"])  # a catch past the drives' limits is not one
    m = {**m, **quality(log, np.array(xy), np.array(extra), p, t0, control.target), "touch": touches(log, np.array(xy), np.array(tang), t0)}
    return (m if told_ is None else {**m, "told": told_}), {"log": log.array(), "xy": np.array(xy),
                                                           "events": live.events, "past": list(live.past), "t0": t0}


def setup(ball: str = "golf", truth: Ball | None = None, camera: CameraSpec | None = None,
          spec: CatchSpec = CatchSpec(), flight: FlightSpec = FlightSpec(), seed: int = 0,
          level=(0.0, 0.0), kind: type = SteerCatch, ext=None, planner: str = "tick",
          world: WorldErr = NOMINAL, hidden=None) -> tuple[Plant, Runner, Catch, ControlSpec]:
    """The plant (its ball `truth`), and its host in Catch mode (`kind`: the live host's, SteerCatch, or a variant's) on the plant's
    clock. `hidden(plant, machine, host, sensor, ball) -> (camera, ball)` (ident/sessions.py): called on the built machine at rest, it
    sets a bring-up's hidden truth (zero error, drive, camera) and the calibration the host is given; the camera and ball it
    returns are the ones the host plans with."""
    warm()  # the planner's kernels loaded before the trial, as the live host does (else its first plan's wall
    # time is numba's cache load, 25–35 ms: plan_ms_max)
    nominal = BALLS[ball]
    p, sim, host, sensor, link = sensed(truth or nominal, camera, seed, level, ext)
    cam = sensor.cam  # the host's: nominal (`world` may move the one that sees)
    worlderr.apply(world, p, sim, sensor, level, seed)
    if hidden is not None:
        cam, nominal = hidden(p, sim, host, sensor, nominal)
    control = replace(ControlSpec(), tilt_max=min(ControlSpec().tilt_max, cap(p, ball)))
    home = np.asarray(p.home, float)
    bal = Balance(Balancer(nominal.k, pivot(p), control), nominal.k, nominal.radius * 1e3, cam, KFSpec(),
                  fit_lag(ball), base=home)
    catch = (kind if planner == "tick" else offtick(kind))(nominal, cam, bal, spec, flight)
    if planner != "tick":
        catch.offtick(planner)  # pyright: ignore[reportAttributeAccessIssue]
        timed(host, catch)
    if ext is not None:
        catch.use_ext(ext.only)
    host.mode = catch
    tickwarm(catch, host)
    return p, Runner(host, sim, sensor, link=link()), catch, control


def onsets(f: np.ndarray, gap: np.ndarray) -> np.ndarray:
    """Row indices where a ball–plate contact starts: the normal force read off MuJoCo's contacts (on the
    multirate plant only at macro steps: a short impact can read 0 N throughout) or the ball in the plate."""
    on = (f > 0) | (gap <= 0)
    return np.flatnonzero(on[1:] & ~on[:-1]) + 1


def limits(log: Log, sent: list, p: Plant) -> dict:
    """The drives' limits from the release on: rpm_max (the motor speed the host's crank angles ask: their
    rate × the gearbox, against the F5 cap RPM_MAX), load_max (1 = torque ceiling), follow_err_deg and
    over23_ms (metrics); violated: which of them broke (the speed cap, saturation for SAT_MS, 0x9D's
    23° for longer than OVER_MS, a trip)."""
    t = np.array([s for s, _ in sent])
    q = np.array([x for _, x in sent])
    ratio = p.rig["gearbox"]["ratio"]
    rpm = (np.abs(np.diff(q, axis=0)) / np.diff(t)[:, None]).max() * ratio * 60 / (2 * np.pi) if t.size > 1 else 0.0
    load = np.array(log.load)
    dt = float(np.median(np.diff(log.array()[:, 0])))
    sat = float(np.convolve(load >= 0.999, np.ones(max(int(SAT_MS * 1e-3 / dt), 1)), "valid").max(initial=0))
    out = {"rpm_max": float(rpm), "load_max": float(load.max(initial=0.0))}
    why = [w for w, bad in (("speed", rpm > 1.001 * RPM_MAX), ("saturated", sat >= max(int(SAT_MS * 1e-3 / dt), 1)),
                            ("follow", 1e3 * log.over > OVER_MS), ("tripped", log.tripped)) if bad]
    return {**out, "violated": why}


def quality(log: Log, xy: np.ndarray, extra: np.ndarray, p: Plant, t0: float, target) -> dict:
    """The catch's quality from the release on: tilt_max (deg, the plate's), rest (s: from the release until
    the ball is on the plate (gap < REST_GAP) within REST_R of the balancer's target, moving < REST_V over
    REST_AVG, for the rest of the run; None: never), impulse_max (N·s: m(1+e)·v_rel at each contact's onset, the largest)."""
    L = log.array()
    t, gap, vz, f = L[:, 0], L[:, 2], L[:, 3], L[:, 4]
    v_plate = np.gradient(L[:, 1], t)
    onset = onsets(f, gap)
    v_rel = v_plate[onset - 1] - vz[onset - 1]
    near = np.hypot(*(xy - np.asarray(target)).T) < REST_R
    k = max(int(round(REST_AVG / np.median(np.diff(t)))), 1)  # the speed over REST_AVG: one step's is the drives' chatter
    sp = np.nan_to_num(extra[:, 1], nan=np.inf)  # each step's mean over the REST_AVG ending there (trailing: a centred
    v = np.lib.stride_tricks.sliding_window_view(np.r_[np.full(k - 1, sp[0]), sp], k).mean(1)  # one read the end low)
    still = (gap < REST_GAP) & near & (v < REST_V)
    moving = np.flatnonzero(~still)
    rest = None if not still[-1] else float(t[moving[-1] + 1] - t0) if moving.size else 0.0
    ball = p.ball
    assert ball is not None
    return {"tilt_max": float(np.nanmax(extra[:, 0])), "rest": rest,
            "impulse_max": float(ball.mass * (1 + ball.restitution) * v_rel.max() * 1e-3) if onset.size else None}


def touches(log: Log, xy: np.ndarray, tang: np.ndarray, t0: float, n: int = 6) -> list[dict]:
    """The first n contacts from the release on, each just before its onset: t (s from the release), r (mm from the
    plate center), vw (the ball's world xy speed: what a plate riding along matches), vr (its xy speed relative to the
    plate: what friction acts on), w (its spin about the plate's xy axes, rad/s); mm/s."""
    L = log.array()
    out = []
    for i in onsets(L[:, 4], L[:, 2])[:n]:
        j = max(i - 1, 0)
        out.append({"t": round(float(L[i, 0] - t0), 4), "r": round(float(np.hypot(*xy[j])), 1),
                    "vw": round(float(tang[j, 0]), 1), "vr": round(float(tang[j, 1]), 1), "w": round(float(tang[j, 2]), 2)})
    return out


def cap(p: Plant, ball: str) -> float:
    """The certified tilt cap the host balances this ball with: the nominal ball's
    (a randomized e, μ, Cd leaves the pivot, (1+k)·r, and so the certificate as it was)."""
    if p.tilt_cap is not None:
        return p.tilt_cap
    rec = assets()[1]["home"]["balance"]["balls"][ball]
    if abs(rec["pivot"] - pivot(p)[2]) > 1e-6:
        raise RuntimeError(f"{ball}: the plant's pivot is not the certified one: run `npm run space`")
    return certified(rec, ball)  # (the pivot: checked above)


def metrics(log: Log, xy: np.ndarray, catch: Catch, p: Plant, t0: float, target) -> dict:
    L = log.array()
    t, gap, vz, f = L[:, 0], L[:, 2], L[:, 3], L[:, 4]
    edge = p.m.geom("plate").size[0] * 1e3
    lost = bool(not np.isfinite(gap[-1]) or gap[-1] < -5 or np.hypot(*xy[-1]) > edge)
    handed = catch.hand_offs[0] if catch.hand_offs else None  # (a ball lost after it: Catch waits again)
    events = [ev for _, evs in catch.past for ev in evs] + catch.events  # every catch's, re-arms included
    onset = onsets(f, gap)
    out = {"lost": lost, "touches": sum(ev["kind"] == "touch" for ev in events),
           "holds": sum(ev["kind"] == "hold" for ev in events),

           "plans": catch.stats["plans"], "failed": catch.stats["failed"], "jumps": catch.stats["jumps"],
           "steer_tilt_max": math.degrees(math.asin(min(catch.stats.get("steer_n_max", 0.0), 1.0))),  # deg planned (TILT_MAX 4)
           "steer_clamps": catch.stats.get("steer_clamps", 0),  # ticks the planned tilt was past TILT_MAX (clamped)
           "steer_drive_max": catch.stats.get("steer_drive_max", 0.0),  # the largest drive share a passing plan read (tick planner)
           "cert_clamps": [catch.stats.get(k, 0) for k in ("steer_cert_clamps", "glide_cert_clamps")],  # ticks past home.tilt (catching/tiltcap.py fit)
           "cert_over": catch.stats.get("cert_over", [0, 0.0]),  # [ticks the guard's fall left a pose past the caps' certificate, the most by deg]
           "plan_over": [catch.stats.get(f"plan_over_{ph}", [0, 0.0]) for ph in ("steer", "glide")],  # per phase [ticks the pose asked was past g (the guard acted), the most by deg]
           "env_over": catch.stats.get("env_over", [0, 0.0]),  # [the same past the guard's envelope g (a smaller cap), the most by deg]
           "shield_cut": catch.stats.get("rl_cut"),  # [ticks asked > 0.5° of tilt, ticks the shield cut it by > 0.05°, the deg cut] (catching/filtered.py)
           "counts": {k: catch.stats[k] for k in getattr(catch, "COUNTS", ())},  # the mode's paths (catching/steer.py)
           "steer_off": catch.stats.get("steer_off"), "steer_off4": catch.stats.get("steer_off4"),  # (mm, pose) tilted > 1°, > 4°
           "plan_ms_max": 1e3 * max(catch.stats["plan_s"], default=0.0),
           "plan_ms_p99": 1e3 * float(np.percentile(catch.stats["plan_s"], 99)) if catch.stats["plan_s"] else 0.0,
           "tick_us_p99": 1e6 * float(np.percentile(catch.stats["tick_s"], 99)),
           "tick_us_max": 1e6 * max(catch.stats["tick_s"]),
           **({"filter_us_p99": 1e6 * float(np.percentile(catch.stats["rl_tick_s"], 99)),  # FilteredCatch's own share of the tick: shield + drive filter
               "filter_us_max": 1e6 * max(catch.stats["rl_tick_s"])} if catch.stats.get("rl_tick_s") else {}),
           "follow_err_deg": float(np.degrees(log.err)), "over23_ms": 1e3 * log.over, "tripped": log.tripped,
           "handed_at": None if handed is None else handed - t0, **offtick_metrics(catch, t0)}
    if not onset.size:
        return {**out, "lost": True, "landing": None}
    first = onset[0]
    v_rel1 = float(-vz[first - 1] + np.gradient(L[:, 1], t)[first - 1])
    end = handed if handed is not None else t[-1]
    flew = np.flatnonzero((gap > SETTLED_HOP) & (t <= end))  # the last flight the planner would plan
    after = onset[onset > (flew[-1] if flew.size else -1)]
    if not after.size:
        return {**out, "landing": None}
    land = after[0]
    v_plate = np.gradient(L[:, 1], t)
    held = t >= t[land] + 0.005
    unseated = np.flatnonzero(gap > SEATED_MM)
    acc = np.concatenate([np.zeros(1)] + [[path.at(x, 2) for x in np.arange(path.segs[0].t0, path.t, 1e-3)]
                                          for path in [pa for pa, _ in catch.past] + [catch.path]])
    assert p.ball is not None
    e = p.ball.restitution  # the true one
    dock = [ev["t"] for ev in events if ev["kind"] == "dock"]
    return {**out, "landing": float(t[land] - t0), "docked": any(-0.02 <= t[land] - d <= 0.03 for d in dock), "land_v_rel": float(v_plate[land - 1] - vz[land - 1]),
            "land_peak_N": float(f[(t >= t[land]) & (t < t[land] + 0.01)].max()),
            "hop": float(gap[held].max()) if held.any() else None,
            "settle": (None if gap[-1] > SEATED_MM else
                       float(t[unseated[-1]] - t[first]) if unseated.size and unseated[-1] > first else 0.0),
            "handoff": None if handed is None else float(handed - t[land]),
            "first_v_rel": v_rel1, "first_impulse": p.ball.mass * (1 + e) * v_rel1 * 1e-3,
            "plan_acc_max": float(np.abs(acc).max()),
            "r_end": float(np.hypot(*(xy[-1] - np.asarray(target))))}
