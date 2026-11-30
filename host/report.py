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
  angles flat in hello.joints order, read off the MuJoCo state, 1e-5 rad: balance/joints.py), what the page draws: the page
  draws `q` at `base.pose` and runs no IK. The real machine's `q` is its own solve at the measured pose (hostframe.drawn).
frame sim: the ball (world mm,
  quaternion wxyz), the last throw's id (`throw`; its arc came once, above), the drives' peak load since the last frame (the real
  drives have no such read), how fast it could run (rtMax: its loop flat out, from the measured cost of advancing,
  of each chunk and of the frames; null before it is measured): the
  timescale's ceiling on this computer; behind (rt under 95 % of k); disturb (host/disturb.py): the newest events
  with their responses, the weight on the plate, what was applied since the
  last frame (its mean force and torque, the latest, the base's acceleration).
"""

from __future__ import annotations

import time
import warnings


from balance import joints
from balance.ball import BALLS
from balance.scenarios import DROP, DROP_V, DWELL, LANDED_MM, SETTLE_MM
from space.platform import Platform

from . import clock, disturb, hostframe, leasing, modegate, modereg, robotjson
from .shadow import plantver
from .hostframe import Drawn, block, can, drawn, mode_keys  # noqa: F401 — Drawn, drawn: what the tests and pages name here
from .hostframe import known as _known  # noqa: F401
from .modes import Balance
from .scriptrun import ScriptRun
from .world import FLICK, PUSH_S

# the drops the Monte Carlo verified (balance/scenarios.py DROP): the pitcher's bounds
ENVELOPE = {"r_mm": DROP["r"], "height_mm": list(DROP["height"]), "v_max_mm_s": DROP_V}


def warm(rig: dict) -> None:
    """The target IK's kernels loaded (numba's cache: ~0.5 s the first time in a process), and the tick's (below), so the first frame
    does not wait on them: the server's, while it builds a session."""
    Platform(rig).solve([0, 0, 1, 0, 0, 0])
    try:  # (an optimisation: a failure is told, not fatal to the build)
        warm_tick(rig)
    except Exception as e:
        warnings.warn(f"The tick kernels not warmed ({type(e).__name__}: {e}): the first tick loads them", stacklevel=2)


def warm_tick(rig: dict) -> None:
    """Balance's filter, controller and camera kernels (balance/*kernel.py: first frame 14-60 ms, first pose 6-8 ms against the tick's
    1.25 ms), loaded from the cache here."""
    from balance.warm import warm_balance_kernels

    warm_balance_kernels(rig)


from .buildid import BUILD  # noqa: F401 (the commit this host runs: host/buildid.py)


def hello(live) -> dict:
    """hwc/1's required keys (wire.hello: proto, robot, robot_hash, rate, joints, q_home, scene, mode, modes, power, paused, k,
    build) and this machine's own at the top level."""
    return hostframe.hello_of(hostframe.HelloView(
        robot=robotjson.robot_of(live.rig), frame_hz=round(1 / clock.FRAME), ctrl_hz=live.rate, mode=live.mode,
        modes=modereg.hello_modes(), readiness=modegate.report(live), scene=robotjson.SCENE,
        power=live.runner.machine.status().state, paused=live.gate.paused, k=live.k, build=BUILD,
        kind="sim", rig="platform", spec="sim", device=None, shadow=None, calibrated=plantver.hello(getattr(live, "fit", None)),
        ratio=live.motion.planner.drive["ratio"], home=live.plant.home.tolist(), safety=live.safety,
        balance={"target": list(live.spec.target), "settle": SETTLE_MM, "tiltMax": live.spec.tilt_max},
        extra={"sim": _sim_hello(live)}))


def _sim_hello(live) -> dict:
    """hello.sim: what only a simulation has (the world's ball kind, plate, timescale ceiling, the hand, the drops, the disturbances)."""
    return {"balls": list(BALLS), "kind": live.ball, "plateTop": live.plant.plate_top, "k": live.k, "throw": live.throw,
            "paused": live.gate.paused, "hand": {"flick": FLICK, "pushS": PUSH_S},
            "kMax": live.max_k,
            "drop": ENVELOPE, "landed_mm": LANDED_MM, "dwell": DWELL, "disturb": disturb.hello(live.rate, BALLS[live.ball], live.spec.tilt_max)}


def frame(live) -> dict:
    p, h, motion = live.plant, live.host, live.motion
    mode = h.mode
    ball = est = script = None
    if p.placed:
        j = p.m.joint("ball").qposadr[0]
        ball = {"pos": (p.d.qpos[j:j + 3] * 1e3).tolist(), "quat": p.d.qpos[j + 3:j + 7].tolist()}
    if isinstance(mode, Balance) and (e := mode.est.state())["ok"]:
        est = {"pos": e["pos"].tolist(), "vel": e["vel"].tolist()}
    if isinstance(mode, ScriptRun):
        script = {"name": mode.name, "elapsed": mode.elapsed(h.t), "T": mode.script.duration}
    out = {"t": h.t, "mode": live.mode, **block(h, live.runner.machine.status()),
           "target": (live.held if live.held is not None  # a stream's target waiting for its way in: where it goes
                      else motion.target() if mode is motion else h.setpoint).tolist(),
           **mode_keys(move=motion.progress() if mode is motion else None, targetBy=live.target_by if mode is motion else None,
                       script=script, est=est, limit=live.safety.limit if mode is motion else None,
                       walking=live.mode == "stream" and live.safety.walking,
                       certifying=live.certifier.job.state() if live.certifier.busy else None)}
    if mode is not motion:  # in Stream and Move the pages draw their sliders' target (host/place.py)
        out["targetJoints"] = drawn(p).target(out["target"])
    if isinstance(mode, Balance):
        f = mode.seen
        out["cam"] = None if f is None else {"t": f.t, "px": None if f.px is None else f.px.tolist()}
        out["tiltMax"] = live.spec.tilt_max
    load = live.runner.machine.take_load()
    world = p.pose()
    # hwc/1's keys at the top level: t (sim s), w (sent at, s, the host's clock: web/control/playout.js), q (hello.joints order:
    # the machine's joint vector read off the MuJoCo state, leg-major, 1e-5 rad), base.pose (the plate's true pose), mode, paused,
    # k, rt; `host` is what the real host can report, `sim` what only a simulation has (hostframe.envelope builds the envelope)
    return hostframe.envelope(
        t=p.t, w=time.perf_counter(), q=[x for leg in joints.rounded(p.d.qpos[drawn(p).adr]) for x in leg], pose=world.tolist(),
        mode=live.mode, paused=live.gate.paused, k=live.k, rt=live.rt, driver=leasing.driver(live), lease=leasing.lease_frame(live),
        power_can=can(h, live.runner.machine, "sim", failed=getattr(live.runner, "failed", None)), machine=None, shadow=None, host=out,
        sim={"ball": ball, "kind": live.ball, "throw": live.throw and live.throw["id"],
             "radius": p.ball.radius * 1e3, "load": load.tolist(), "disturb": disturb.observe(live, world, load),
             "rtMax": live.rt_max, "behind": live.rt < 0.95 * live.k})
