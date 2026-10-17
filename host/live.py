"""The live session: the simulated machine and its host against the wall clock.

One session per server (host/server.py), shared by every open control page.
A thread runs host + SimMachine + camera (host/runner.py) in chunks: each
~4 ms of wall time advances the simulated clock by that time × `timescale`
(at most MAX_CHUNK at once, so commands stay responsive); if this computer
cannot keep up, simulated time runs slower (rt < 1) instead of skipping
steps. Commands from the pages are applied between chunks, on the session
thread (a bad one is answered with an error and changes nothing else);
frames (~60 Hz) go out through `emit`. A failing step or frame restarts at
home (an error); failing again within RETRY s of simulated time stops the
session (fatal).

The pages speak to the host as they would to the real one; what only a
simulation has is kept apart, so the real machine drops it and nothing else:
- host commands: {type: mode, mode: idle|stream|move|script|balance},
  {type: stream, pose}, {type: move, target, speed}, {type: script, name},
  {type: stopScript}. Modes: idle (hold), stream and move (host/motion.py),
  script (host/scripts.py: a move home, then the trajectory), balance
  (host/modes.py with balance/control.py);
- sim actions, {type: sim, action, ...}: what a hand or the simulator does
  on the real machine's side: place, drop, flick, push, remove the ball
  (in any mode; only balance keeps it there), kind (golf|pingpong: a new
  plant), timescale (k, 0 < k ≤ MAX_K), reset. A script's push acts on the
  plant, at simulated times fixed when the script starts.
Frames: {type: frame, host: {…what the real host reports}, sim: {…the
simulated world: true plate pose, ball; rt}} (`_frame`).
"""

from __future__ import annotations

import math
import queue
import threading
import time

import numpy as np

from balance.ball import BALLS
from balance.control import Balancer, ControlSpec, pivot
from balance.plant import Plant
from balance.scenarios import SETTLE_MM, lag
from balance.sensor import Sensor

from .host import Hold, Host
from .machine import SimMachine
from .modes import Balance
from .motion import Motion, as_pose
from .plan import RPM_MAX, TORQUE_SHARE, plan_move
from .runner import Runner
from .scripts import SCRIPTS, ScriptRun

RATE = 800.0  # Hz, host ticks
FRAME = 1 / 60  # s of wall time between frames
TICK = 0.004  # s of wall time per chunk
MAX_CHUNK = 0.05  # s of simulated time per chunk at most
RETRY = 1.0  # s of simulated time a restart must survive
LOST_MM = 100.0  # a ball this far below the plate top has fallen off
SKEW = (1.7e-3, 2.8e-3)  # s, a drive's command delay (bench, one drive; six together: mechanics.md E8)
MODES = ("idle", "stream", "move", "script", "balance")
MAX_K = 4.0  # fastest timescale
SPEC = ControlSpec()  # the balancer's
RT_EMA = 0.1  # weight of the newest frame interval in the reported rt


class Live:
    def __init__(self, rig: dict, emit, ball: str = "golf"):
        self.rig, self._out, self.ball = rig, emit, ball
        self.inbox: queue.Queue = queue.Queue()
        self.k = 1.0
        self.rng = np.random.default_rng()
        self.motion: Motion | None = None
        self._stop = threading.Event()
        self.thread = threading.Thread(target=self._loop, name="live", daemon=True)
        self._build(ball)  # here, not on the thread: hello() needs it

    # ---- the pages' side ----
    def start(self) -> None:
        self.thread.start()

    def stop(self) -> None:
        self._stop.set()
        self.thread.join(timeout=2)

    def command(self, msg) -> None:
        self.inbox.put(msg)

    def emit(self, msg: dict) -> None:
        if not self._stop.is_set():  # a stopped session says nothing more
            self._out(msg)

    def hello(self) -> dict:
        return {"type": "hello", "rate": RATE, "rpmMax": RPM_MAX, "torqueShare": TORQUE_SHARE,
                "ratio": self.motion.planner.drive["ratio"], "scripts": {n: s.label for n, s in SCRIPTS.items()},
                "mode": self.mode, "balance": {"target": list(SPEC.target), "settle": SETTLE_MM},
                "sim": {"balls": list(BALLS), "kind": self.ball, "plateTop": self.plant.plate_top, "k": self.k}}

    # ---- the session thread ----
    def _build(self, ball: str) -> None:
        """A new machine at home with `ball`, idle; all or nothing (a failure keeps the old one)."""
        if ball not in BALLS:
            raise ValueError(f"ball {ball!r}: one of {list(BALLS)}")
        # each drive takes a command 1.7–2.8 ms late, by its own tick phase (controller-g474.md §3)
        p = Plant(ball, td=self.rng.uniform(SKEW[0], SKEW[1], 6))
        host = Host(p.rig, RATE)
        sensor = Sensor(p)
        runner = Runner(host, SimMachine(p, speed=RPM_MAX), sensor)
        motion = self.motion or Motion(self.rig, RATE)  # its models take a second: kept
        tau = lag(ball)  # fitted once per ball (~1 s): here, not when balance starts
        self.ball, self.plant, self.host, self.sensor, self.runner, self.motion, self.lag = (
            ball, p, host, sensor, runner, motion, tau)
        motion.plan = None
        motion.filter.reset(np.zeros(6))
        self.mode = "idle"
        self.rt, self.rt_sim, self.rt_wall = self.k, 0.0, 0.0

    def _set_mode(self, mode: str) -> None:
        if mode not in MODES:
            raise ValueError(f"mode {mode!r}: one of {MODES}")
        h, self.mode = self.host, mode
        self.plant.wrench[:] = 0
        if mode in ("stream", "move"):
            if h.mode is not self.motion:  # between stream and move it carries on as it was
                self.motion.plan = None
                self.motion.filter.reset(h.setpoint)
            h.mode = self.motion
        elif mode == "balance":
            p = self.plant
            policy = Balancer(p.ball.k, pivot(p), SPEC)
            h.mode = Balance(policy, p.ball.k, p.ball.radius * 1e3, self.sensor.cam, lag=self.lag, log=False)
        else:
            h.mode = Hold(h.setpoint)

    def _sim(self, msg: dict) -> None:
        p, act = self.plant, msg["action"]
        if act == "timescale":
            k = float(msg["k"])
            if not (math.isfinite(k) and 0 < k <= MAX_K):
                raise ValueError(f"timescale {msg['k']!r}: want 0 < k ≤ {MAX_K}")
            self.k = self.rt = k  # rt: until frames say otherwise, keeping up
            return
        if act in ("reset", "kind"):
            mode = self.mode
            self._build(msg["kind"] if act == "kind" else self.ball)
            self._set_mode(mode)
            return
        u = (lambda a: np.array([np.cos(a), np.sin(a)]))(self.rng.uniform(0, 2 * np.pi))
        if act == "place":
            p.place_ball((0, 0))
        elif act == "drop":
            p.place_ball(u * self.rng.uniform(0, 40), 30.0, [*(-u * 150), 0])
        elif act in ("flick", "push") and not p.placed:
            raise ValueError(f"{act}: no ball on the plate (place or drop one first)")
        elif act == "flick":
            p.kick(400 * u)
        elif act == "push":  # 600 mm/s² of rolling for 0.5 s, horizontal, fixed in the world
            p.push[:] = p.ball.mass * (1 + p.ball.k) * 0.6 * np.array([*u, 0])
            self.runner.at(p.t + 0.5, lambda q: q.push.__setitem__(slice(None), 0.0))
        elif act == "remove":
            p.park_ball()
        else:
            raise ValueError(f"sim action {act!r}")

    def _apply(self, msg: dict) -> None:
        if not isinstance(msg, dict):
            raise ValueError(f"a command is a JSON object, not {type(msg).__name__}")
        kind, h = msg["type"], self.host
        if kind == "mode":
            self._set_mode(msg["mode"])
        elif kind == "stream":
            if self.mode == "stream":
                self.motion.stream(as_pose(msg["pose"]))
        elif kind == "move":
            if self.mode != "move":
                raise ValueError("Go: switch to Move first")
            speed = float(msg["speed"])
            if not 0 < speed <= 1:
                raise ValueError(f"speed {msg['speed']!r}: want 0 < speed ≤ 1 (of the fastest move)")
            plan = self.motion.move(h.setpoint, as_pose(msg["target"]), speed)
            self.emit({"type": "planned", "T": plan.T, "Tmin": plan.Tmin, "binding": plan.binding})
        elif kind == "script":
            if self.mode != "script":
                raise ValueError("Run: switch to Script first")
            if msg["name"] not in SCRIPTS:
                raise ValueError(f"script {msg['name']!r}: one of {list(SCRIPTS)}")
            home = plan_move(self.motion.planner, RATE, h.setpoint, np.zeros(6), 0.5)
            self.plant.wrench[:] = 0  # a push of the script this one replaces ends with it
            run = h.mode = ScriptRun(msg["name"], home, self.runner.next)
            if run.script.push:
                self._push(run)
        elif kind == "stopScript":
            self.plant.wrench[:] = 0
            h.mode = Hold(h.setpoint)
        elif kind == "sim":
            self._sim(msg)
        else:
            raise ValueError(f"unknown command {kind!r}")

    def _push(self, run: ScriptRun) -> None:
        """The script's push on the plant, from t0 to t1 s into the script, while it still runs."""
        w, t0, t1 = run.script.push
        start = run.t0 + run.home.T
        for t, f in ((start + t0, np.asarray(w, float)), (start + t1, 0.0)):
            self.runner.at(t, lambda p, f=f: p.wrench.__setitem__(slice(None), f) if self.host.mode is run else None)

    def _commands(self) -> None:
        """Every queued command, in order (their own time is not simulated: _loop)."""
        while not self.inbox.empty():
            msg = self.inbox.get()
            try:
                self._apply(msg)
            except (ValueError, KeyError, TypeError) as e:
                self.emit({"type": "error", "message": f"bad command {msg!r}: {e}"})
            except Exception as e:  # noqa: BLE001 — refused, reported; the session goes on
                self.emit({"type": "error", "message": f"command {msg!r} failed: {type(e).__name__}: {e}"})

    def _world(self) -> None:
        """The simulated world between chunks: a ball off the plate."""
        p = self.plant
        if p.placed and p.ball_state()["pos"][2] < -LOST_MM:
            p.park_ball()
            self.emit({"type": "error", "message": "the ball fell off the plate"})

    def _loop(self) -> None:
        wall_last = last_frame = time.perf_counter()
        restarted = False
        while not self._stop.is_set():
            t_cmd = time.perf_counter()
            self._commands()
            wall_last += time.perf_counter() - t_cmd  # a rebuild's second is not simulated
            now = time.perf_counter()
            wall, wall_last = now - wall_last, now
            t0 = self.plant.t
            due = min(t0 + wall * self.k, t0 + MAX_CHUNK)
            try:
                self._world()
                self.runner.advance(due)
                self.rt_sim += self.plant.t - t0
                self.rt_wall += wall
                if now - last_frame >= FRAME:
                    last_frame = now
                    self.emit(self._frame())
            except Exception as e:  # noqa: BLE001 — any failure of the simulation or its report
                if restarted and self.plant.t < RETRY:
                    self.emit({"type": "error", "message": f"simulation stopped (failed twice): {e}",
                               "fatal": True})
                    return
                mode = self.mode
                try:
                    self._build(self.ball)
                    self._set_mode(mode)
                except Exception as e2:  # noqa: BLE001 — cannot even start again
                    self.emit({"type": "error", "message": f"simulation stopped (restart failed): {e2}", "fatal": True})
                    return
                self.emit({"type": "error", "message": f"simulation failed, restarted at home: {e}"})
                wall_last = time.perf_counter()  # the rebuild's own time is not simulated
                restarted = True
                continue
            restarted = restarted and self.plant.t < RETRY
            time.sleep(max(0.0, TICK - (time.perf_counter() - now)))

    def _frame(self) -> dict:
        """host: what the real host reports: encoder crank angles (rad) and
        its rates from them, their pose by FK, its setpoint and crank targets,
        its estimate of the ball (plate frame mm, mm/s). sim: the simulated
        world: the plate's true pose (what the page draws), the ball (world
        mm, quaternion wxyz), the drives' peak load since the last frame (the
        real drives have no such read), how fast it runs (rt: simulated s per
        wall s, averaged over frames)."""
        p, h, mode = self.plant, self.host, self.host.mode
        ball = est = script = None
        if p.placed:
            j = p.m.joint("ball").qposadr[0]
            ball = {"pos": (p.d.qpos[j:j + 3] * 1e3).tolist(), "quat": p.d.qpos[j + 3:j + 7].tolist()}
        if isinstance(mode, Balance) and (e := mode.est.state())["ok"]:
            est = {"pos": e["pos"].tolist(), "vel": e["vel"].tolist()}
        if isinstance(mode, ScriptRun):
            script = {"name": mode.name, "elapsed": mode.elapsed(h.t), "T": mode.script.duration}
        if self.rt_wall > 0:
            self.rt += RT_EMA * (self.rt_sim / self.rt_wall - self.rt)
        self.rt_sim = self.rt_wall = 0.0
        enc = h.enc
        return {"type": "frame",
                "host": {"t": h.t, "mode": self.mode, "pose": h.measured().tolist(),
                         "setpoint": h.setpoint.tolist(), "qTarget": h.q.tolist(),
                         "q": None if enc is None else enc.q.tolist(), "qd": None if enc is None else enc.qd.tolist(),
                         "unreachable": h.unreachable, "blocked": h.blocked,
                         "move": self.motion.progress() if mode is self.motion else None,
                         "target": (self.motion.target() if mode is self.motion else h.setpoint).tolist(),
                         "script": script, "est": est},
                "sim": {"t": p.t, "world": p.pose().tolist(), "ball": ball, "kind": self.ball,
                        "radius": p.ball.radius * 1e3, "load": self.runner.machine.take_load().tolist(),
                        "k": self.k, "rt": self.rt, "behind": self.rt < 0.95 * self.k}}
