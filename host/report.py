"""The protocol between the control pages and the live session (host/live.py).

The pages speak to the host as they would to the real one; what only a
simulation has is kept apart, so the real machine drops it and nothing else:
- host commands: {type: power, action: enable|release|stop|clear} (the
  firmware's rules), {type: mode, mode: idle|stream|move|script|balance|catch}
  (only while the machine is on; it falls back to idle when it is not),
  {type: stream, pose} (clamped to the motion space: host/safety.py),
  {type: move, target, speed} (refused if it leaves the space), {type: script, name},
  {type: stopScript} (only while a script runs), {type: ranges, pose, box?} (the
  sliders' feasible intervals there, within box [lo, hi] (their tracks), space/project.py: answered later, host/wallgate.py). Modes: idle (hold), stream
  and move (host/motion.py; switching between them keeps the motion going),
  script (host/scripts.py: a move home, then the trajectory), balance
  (host/modes.py with balance/control.py), catch (host/catch.py: home, up to
  the wait pose; a ball coming down is docked, touched or held, then handed
  to Balance, and once it is gone the plate waits again);
- sim actions, {type: sim, action, ...}: what a hand or the simulator does
  on the real machine's side (host/world.py): place, drop, throw, flick,
  push, remove the ball (in any mode; only balance and catch keep it there; a drop
  may be aimed: xy, height, v; a throw is a release {p, v, spin?} or an aim
  {aim, height, azimuth, distance, speed|elevation|time|apex, arc?, spin?}:
  host/pitch.py; refused only when not physical, never for what the host
  can catch), preview (a throw's release and predicted flight answered to
  its page as {type: preview, throw}: nothing thrown; taken while paused), kind
  (golf|pingpong: a new plant, on at pose 0 with the mode kept if the machine
  was on, else cold), timescale (k, 0 < k <= live.MAX_K), pause (on: true |
  false; the simulation stops where it is, host/policy.py: while paused only
  Resume and the timescale are taken, the rest refused), reset
  (power-cycled: cold), disturb {kind, ...fields} and undisturb {id?} (the
  world's pushes, taps, loads and shaking on the machine: host/disturb.py). A
  script's push acts on the plant, at simulated times fixed when the script starts.
Each command comes from a page (`command(msg, page)`): one page drives at a
time, Stop, Release and Pause are every page's (hwc.serve.lease), and a Stop
or Release goes ahead of what waits, the driving before it dropped
(hwc.serve.inbox); what answers it goes
to that page only ({to: page, ...}): refused {re: its type, action (a sim one's), message},
planned {T, Tmin, binding} and ranges {pose, lo, hi (6 each: per axis the
connected interval around pose on the fast wall, the other five fixed), why
{lo, hi} (each end's stop; null: free to the box), us} or {pose, refused} (pose is off the wall). Everything else goes to every page: hello and
frames (below) and error {message, fatal?, restarted?} (the
world's or the session's: a ball off the plate, a restart).

What the session tells the pages: hello on every connect, a frame ~60
times a second. `host` is what the real host can
report; `sim` (and hello.sim) only a simulation has, and the real machine
leaves out.

The wire is hwc/1 (hw-console: hwc/schema/wire.schema.json; tests/test_page_contract.py checks every hello and frame with
hwc.wire.check). Its required keys sit at the top level; everything below is this machine's own, beside them.

hello {proto "hwc/1", robot, robot_hash, joints (the 36 names: host/robotjson.py, leg-major), q_home, scene, modes ([{name, label}]:
  host/modereg.py, the one registry), k, paused, rate {frame_hz, ctrl_hz} (the host's ticks), f5Hz (the F5 timer), clearWait (s, 0x3D to enabled), sim.hand {flick mm/s, pushS s}, rpmMax, torqueShare, ratio, scripts, mode, power (the state), home (the rest pose),
  crank ([{min, max}] deg per leg, motion_space.json: the timeline's bands), space: [lo, hi] (6 each: per pose axis the motion space's certified extremes, motion_space.json extents),
  balance: {target, settle, tiltMax (min(spec, the ball's certified cap at home))},
  sim: {balls, kind, plateTop, k, paused, kMax (the fastest timescale it takes), drop: {r_mm, height_mm, v_max_mm_s}
        (the drops Balance is verified for: the pitcher's label, not a bound), landed_mm, dwell,
        throw (the last throw's, below, or null)}}
throw (to every page, as a drop or throw lets go): {throw: {id, t (sim s), kind, p, v, spin (world mm, mm/s,
  rad/s), speed, verified (one of the drops Balance is verified for), aim {xy, miss} | null, arc [[t, x, y, z]…]
  (the host's free-flight prediction until the table), landing {t, xy (plate mm), p (world mm), v, onPlate} | null}}
frame host: the machine's power {state, drives, fault, clearable} (host/fwpower.py),
  encoder crank angles (rad) and its rates from them (null while any is
  unknown: a machine still booting; so are the crank targets), their pose
  by FK (`lost`: why it cannot drive from them, with `folded`: the legs past their
  toggle when that is why (a pose, on their other branch); the host then holds the cranks and
  Enable is refused), its setpoint and crank targets, the target (where it will drive: a stream's held one while its
  way into the space runs) and whose it is, a
  move's or script's progress, why the stream stops short (`limit`: the
  motion space, host/safety.py) and whether its latest target is still being
  walked (`walking`: its corners not all handed on; a page waits for it), its estimate of the ball (plate frame mm,
  mm/s) and in Balance `cam` {t exposure, px | null}: the camera's last
  frame that reached it (null before the first), and `tiltMax` (deg: the
  balancer's cap, per ball: hello's is the ball's at connect; in Catch the one in force: during
  the glide after a hand-off, host/catch.py tilt_cap), and what a way out
  being certified off the session thread is for (`certifying`: {move: target, mode: move} |
  {mode} | {script}, with the walk's `stage` and its `percent` once it reports
  one, null: none; host/certify.py); in Catch `catch` (host/catch.py state:
  phase approaching|waiting|watching|planned|seated|balancing, caught (hand-offs
  so far), events ahead {kind, t, v}, est {t, pos, vel (world mm, mm/s), landed});
  outside Stream and Move, `targetJoints`:
  the target's joint vector (6×6 rad [leg][A, Rc, R1, Rr, R2, R3], solved on
  the host: Drawn below; null if it does not close),
  the ghost the pages draw (in Stream and Move it is their sliders',
  host/place.py). The pages run no IK: they draw a pose from its joints.
frame top level: t (sim s), w, mode, paused (the user's Pause: the last frame until Resume says so), k (the timescale), rt
  (simulated s per wall s), base.pose (the plate's true pose, x y z mm, roll pitch yaw deg) and q (the machine's 36 joint
  angles flat in hello.joints order, read off the MuJoCo state, 1e-5 rad: balance/joints.py), what the page draws (a real
  machine's host would send host.joints, its IK at the measured pose, with host.pose).
frame sim: the ball (world mm,
  quaternion wxyz), the last throw's id (`throw`; its arc came once, above), the drives' peak load since the last frame (the real
  drives have no such read), how fast it could run (rtMax: its loop flat out, from the measured cost of advancing,
  of each chunk and of the frames; null before it is measured): the
  timescale's ceiling on this computer; behind (rt under 95 % of k); disturb (host/disturb.py): the newest events
  with their responses, the weight on the plate, what was applied since the
  last frame (its mean force and torque, the latest, the base's acceleration).
"""

from __future__ import annotations

import subprocess
import time
import warnings
import weakref
from pathlib import Path

import numpy as np

from balance import joints
from balance.ball import BALLS
from balance.scenarios import DROP, DROP_V, DWELL, LANDED_MM, SETTLE_MM
from catching import plan as catch_plan
from returning import plan as return_plan
from hwc import wire
from space.platform import Platform

from . import clock, commands, disturb, rallylive, robotjson
from .firmware import CLEAR_WAIT
from .firmware import TICK as F5_TICK
from .catch import Catch
from .returner import Return
from .modereg import MODES
from .modes import Balance
from .plan import RPM_MAX, TORQUE_SHARE
from .scripts import SCRIPTS, ScriptRun
from .world import FLICK, PUSH_S

# the drops the Monte Carlo verified (balance/scenarios.py DROP): the pitcher's bounds
ENVELOPE = {"r_mm": DROP["r"], "height_mm": list(DROP["height"]), "v_max_mm_s": DROP_V}


class Drawn:
    """What the pages draw without IK, per plant: its joint vector's qpos
    addresses, and the target's full IK on the host (space/platform.py, not
    the control loop's crank IK), its branch tracked from frame to frame (the
    gimbals nearest the last frame's). Not session state: a restored session
    walks from pose 0 again (the same branches: the cranks' kept by name)."""

    def __init__(self, plant):
        self.adr, self._aim = joints.addresses(plant.m, plant.rig), Platform(plant.rig)

    def target(self, pose) -> list | None:
        r = self._aim.solve(pose)
        if not r.ok:  # the way from the last target may be what fails (a flip, out of reach between): from pose 0
            self._aim.reset()
            r = self._aim.solve(pose)
        return joints.rounded(r.q) if r.ok else None  # unreachable: none (the pages keep the last)


# plant -> Drawn, not the session's state (never written to a snapshot). Each plant's frames are built
# on one thread (its session's, simulate.py's, a restore's before it starts); entries are GIL-atomic
_drawn: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()


def warm(rig: dict) -> None:
    """The target IK's kernels loaded (numba's cache: ~0.5 s the first time in a process: the
    platform and its walk), so the first frame does not wait on them: the server's, while it builds a session."""
    Platform(rig).solve([0, 0, 1, 0, 0, 0])
    try:  # Catch's planner (catching/nbmeet.py): its first plan would wait ~2 s after a deploy; only an
        catch_plan.warm()  # optimisation, so a failure is told, not fatal to the build
    except Exception as e:
        warnings.warn(f"Catch's planner not warmed ({type(e).__name__}: {e}): its first plan compiles", stacklevel=2)
    try:  # the tick thread's kernels (below), so no mode's first tick loads one: tests/test_tick_warm.py checks every first call
        warm_tick(rig)
    except Exception as e:
        warnings.warn(f"The tick kernels not warmed ({type(e).__name__}: {e}): the first tick loads them", stacklevel=2)
    try:  # Return's (returning/plan.py): its rate table (~10 s once per motion space) and kernels
        return_plan.warm()
    except Exception as e:
        warnings.warn(f"Return's planner not warmed ({type(e).__name__}: {e})", stacklevel=2)
    try:  # Rally's (host/rallylive.py): its modules and kernels, so the first serve's frames do not load them
        rallylive.warm()
    except Exception as e:
        warnings.warn(f"Rally's planner not warmed ({type(e).__name__}: {e})", stacklevel=2)


def warm_tick(rig: dict) -> None:
    """Every numba kernel a mode's tick calls, loaded from the cache here (each ~3-120 ms on its first call, against the tick's 1.25 ms):
    the flight filter's, shared by Catch, Return and Rally (host/flightkernel.py: first frame 2.8 ms, first prediction 7.4 ms), and Catch's
    shield projection and drive filter (catching/filtered.py warm_kernels: ~40-120 ms), and Balance's filter, controller and camera (balance/*kernel.py: first frame 14-60 ms, first pose 6-8 ms)."""
    from balance.camera import Camera
    from catching.filtered import warm_kernels
    from catching.machine import assets, wait_z
    from catching.shield import Shield
    from catching.slew import frozen
    from catching.tickwarm import warm_balance_kernels, warm_flight_kernels

    def shield() -> None:
        base = np.asarray(assets()[1]["home"]["pose"], float).copy()
        base[2] = wait_z()
        warm_kernels(Shield(base), frozen(RPM_MAX))

    for name, f in (("flight", lambda: warm_flight_kernels(Camera(rig), BALLS["golf"])), ("balance", lambda: warm_balance_kernels(rig)),
                    ("shield", shield)):
        try:  # (each group alone: one failing does not leave the others cold)
            f()
        except Exception as e:
            warnings.warn(f"The {name} tick kernels not warmed ({type(e).__name__}: {e}): their first tick loads them", stacklevel=2)


def drawn(plant) -> Drawn:
    """The plant's Drawn (built on its first frame: ~1 ms, the first in a process ~0.5 s)."""
    if (d := _drawn.get(plant)) is None:
        d = _drawn[plant] = Drawn(plant)
    return d


def _build() -> str | None:
    """The commit this host runs (a deploy's check that it took), None outside git."""
    try:
        out = subprocess.run(["git", "rev-parse", "HEAD"], cwd=Path(__file__).resolve().parent,
                             capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() or None


BUILD = _build()


def hello(live) -> dict:
    """hwc/1's required keys (wire.hello: proto, robot, robot_hash, rate, joints, q_home, scene, mode, modes, power, paused, k,
    build) and this machine's own at the top level."""
    return wire.hello(robotjson.robot_of(live.rig), rate={"frame_hz": round(1 / clock.FRAME), "ctrl_hz": live.rate}, mode=live.mode,
                      modes=[{"name": n, "label": m.label} for n, m in MODES.items()], scene=robotjson.SCENE,
                      power=live.runner.machine.status().state, paused=live.gate.paused, k=live.k, build=BUILD, **_hello(live))


def _hello(live) -> dict:
    return {"rpmMax": RPM_MAX, "torqueShare": TORQUE_SHARE,
            "ratio": live.motion.planner.drive["ratio"], "scripts": {n: s.label for n, s in SCRIPTS.items()},
            "f5Hz": round(1 / F5_TICK), "clearWait": CLEAR_WAIT,  # the page's words: the F5 timer; 0x3D to enabled again
            "home": live.plant.home.tolist(), "space": live.safety.extent, "crank": live.safety.crank,
            "balance": {"target": list(live.spec.target), "settle": SETTLE_MM, "tiltMax": live.spec.tilt_max},
            "ret": {"aim": dict(live.return_aim), "range": {k: list(v) for k, v in commands.AIM_RANGE.items()}},
            "rally": {"aim": dict(live.rally_aim), "range": {k: list(v) for k, v in rallylive.RANGE.items()}, "ball": rallylive.BALL},
            "sim": {"balls": list(BALLS), "kind": live.ball, "plateTop": live.plant.plate_top, "k": live.k, "throw": live.throw,
                    "paused": live.gate.paused, "hand": {"flick": FLICK, "pushS": PUSH_S},
                    "kMax": live.max_k,
                    "drop": ENVELOPE, "landed_mm": LANDED_MM, "dwell": DWELL, "disturb": disturb.hello(live.rate, BALLS[live.ball], live.spec.tilt_max)}}


def frame(live) -> dict:
    p, h, motion = live.plant, live.host, live.motion
    mode = h.mode
    ball = est = script = None
    if p.placed:
        j = p.m.joint("ball").qposadr[0]
        ball = {"pos": (p.d.qpos[j:j + 3] * 1e3).tolist(), "quat": p.d.qpos[j + 3:j + 7].tolist()}
    catch = mode.state(h.t) if isinstance(mode, Catch) else None
    ret = mode.state(h.t) if isinstance(mode, Return) else None
    if isinstance(mode, Catch) and mode.handed is not None:
        mode = mode.balance  # Balance's own from the hand-off on
    if isinstance(mode, Balance) and (e := mode.est.state())["ok"]:
        est = {"pos": e["pos"].tolist(), "vel": e["vel"].tolist()}
    if isinstance(mode, ScriptRun):
        script = {"name": mode.name, "elapsed": mode.elapsed(h.t), "T": mode.script.duration}
    enc, st = h.enc, live.runner.machine.status()
    out = {"t": h.t, "mode": live.mode, "power": {"state": st.state, "drives": list(st.drives), "fault": st.fault,
                                                  "clearable": st.clearable}, "pose": h.measured().tolist(),
           "setpoint": h.setpoint.tolist(), "qTarget": _known(h.q),
           "q": None if enc is None else _known(enc.q), "qd": None if enc is None else _known(enc.qd),
           "unreachable": h.unreachable, "lost": h.lost, "folded": h.folded,
           "move": motion.progress() if mode is motion else None,
           "target": (live.held if live.held is not None  # a stream's target waiting for its way in: where it goes
                      else motion.target() if mode is motion else h.setpoint).tolist(),
           "targetBy": live.target_by if mode is motion else None,
           "script": script, "est": est, "catch": catch, "ret": ret,
           "limit": live.safety.limit if mode is motion else None,
           "walking": live.mode == "stream" and live.safety.walking,
           "certifying": live.certifier.job.state() if live.certifier.busy else None}
    if mode is not motion:  # in Stream and Move the pages draw their sliders' target (host/place.py)
        out["targetJoints"] = drawn(p).target(out["target"])
    if isinstance(mode, (Balance, Catch, Return)):
        f = mode.seen
        out["cam"] = None if f is None else {"t": f.t, "px": None if f.px is None else f.px.tolist()}
    if isinstance(mode, (Balance, Catch)):
        out["tiltMax"] = mode.tilt_cap(live.spec.tilt_max) if isinstance(mode, Catch) else live.spec.tilt_max
    load = live.runner.machine.take_load()
    world = p.pose()
    # hwc/1's keys at the top level: t (sim s), w (sent at, s, the host's clock: web/control/playout.js), q (hello.joints order:
    # the machine's joint vector read off the MuJoCo state, leg-major, 1e-5 rad), base.pose (the plate's true pose), mode, paused,
    # k, rt; `host` is what the real host can report, `sim` what only a simulation has
    return {"type": "frame", "t": p.t, "w": time.perf_counter(), "q": [x for leg in joints.rounded(p.d.qpos[drawn(p).adr]) for x in leg],
            "base": {"pose": world.tolist()}, "mode": live.mode, "paused": live.gate.paused, "k": live.k, "rt": live.rt, "host": out,
            "sim": {"ball": ball, "kind": live.ball, "throw": live.throw and live.throw["id"],
                    "radius": p.ball.radius * 1e3, "load": load.tolist(), "disturb": disturb.observe(live, world, load),
                    "rtMax": live.rt_max, "behind": live.rt < 0.95 * live.k}}


def _known(a) -> list | None:
    """Crank angles or rates for a page; None while any is unknown (a machine still booting: JSON has no NaN)."""
    return a.tolist() if np.isfinite(a).all() else None
