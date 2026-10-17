"""The live session: the simulated machine and its host against the wall clock.

One session per server (host/server.py), shared by every open control page.
A thread runs host + SimMachine + camera (host/runner.py) in chunks: each
~4 ms of wall time advances the simulated clock by that time × `timescale`
(at most MAX_CHUNK at once, so commands stay responsive); if this computer
cannot keep up, simulated time runs slower (rt < 1) instead of skipping
steps. Commands from the pages are applied between chunks, on the session
thread; frames (~60 Hz) go out through `emit`. A failing step restarts at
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
  plant), timescale (k), reset. A script's disturbance acts on the plant.
Frames: {type: frame, host: {…what the real host reports}, sim: {…the
simulated world: true plate pose, ball; rt}} (`_frame`).
"""

from __future__ import annotations

import queue
import threading
import time

import numpy as np

from balance.ball import BALLS
from balance.control import Balancer, pivot
from balance.plant import Plant
from balance.scenarios import lag
from balance.sensor import Sensor

from .host import Hold, Host
from .machine import SimMachine
from .modes import Balance
from .motion import Motion
from .plan import RPM_MAX, TORQUE_SHARE, plan_move
from .runner import Runner
from .scripts import SCRIPTS

RATE = 800.0  # Hz, host ticks
FRAME = 1 / 60  # s of wall time between frames
TICK = 0.004  # s of wall time per chunk
MAX_CHUNK = 0.05  # s of simulated time per chunk at most
RETRY = 1.0  # s of simulated time a restart must survive
LOST_MM = 100.0  # a ball this far below the plate top has fallen off
SKEW = (1.7e-3, 2.8e-3)  # s, a drive's command delay (bench, one drive; six together: mechanics.md E8)
MODES = ("idle", "stream", "move", "script", "balance")


class ScriptRun:
    """Host mode: a planned move home, then a script from its start."""

    def __init__(self, name: str, home_plan):
        self.name, self.script, self.home = name, SCRIPTS[name], home_plan
        self.t0 = None

    def elapsed(self, t: float) -> float:
        """s into the script itself (negative while going home)."""
        return -np.inf if self.t0 is None else t - self.t0 - self.home.T

    def pose(self, t: float, host) -> np.ndarray:
        self.t0 = t if self.t0 is None else self.t0
        s = self.elapsed(t)
        return self.home(t - self.t0) if s < 0 else self.script.trajectory(min(s, self.script.duration))


class Live:
    def __init__(self, rig: dict, emit, ball: str = "golf"):
        self.rig, self.emit, self.ball = rig, emit, ball
        self.inbox: queue.Queue = queue.Queue()
        self.k = 1.0
        self.rng = np.random.default_rng()
        self.motion: Motion | None = None
        self._stop = threading.Event()
        self.thread = threading.Thread(target=self._loop, name="live", daemon=True)
        self._build()  # here, not on the thread: hello() needs it

    # ---- the pages' side ----
    def start(self) -> None:
        self.thread.start()

    def stop(self) -> None:
        self._stop.set()
        self.thread.join(timeout=2)

    def command(self, msg: dict) -> None:
        self.inbox.put(msg)

    def hello(self) -> dict:
        return {"type": "hello", "rate": RATE, "rpmMax": RPM_MAX, "torqueShare": TORQUE_SHARE,
                "ratio": self.plant.ratio, "scripts": {n: s.label for n, s in SCRIPTS.items()},
                "mode": self.mode, "sim": {"balls": list(BALLS), "kind": self.ball, "plateTop": self.plant.plate_top}}

    # ---- the session thread ----
    def _build(self) -> None:
        # each drive takes a command 1.7–2.8 ms late, by its own tick phase (controller-g474.md §3)
        p = self.plant = Plant(self.ball, td=self.rng.uniform(SKEW[0], SKEW[1], 6))
        self.host = Host(p.rig, RATE)
        self.sensor = Sensor(p)
        self.runner = Runner(self.host, SimMachine(p, speed=RPM_MAX), self.sensor)
        self.motion = self.motion or Motion(self.rig, RATE)  # its models take a second: kept
        self.motion.plan = None
        self.motion.filter.reset(np.zeros(6))
        self.mode = "idle"
        self.rt_sim = self.rt_wall = 0.0

    def _set_mode(self, mode: str) -> None:
        if mode not in MODES:
            raise ValueError(f"mode {mode!r}: one of {MODES}")
        h, self.mode = self.host, mode
        self.plant.wrench[:] = 0
        if mode in ("stream", "move"):
            self.motion.plan = None
            self.motion.filter.reset(h.setpoint)
            h.mode = self.motion
        elif mode == "balance":
            p = self.plant
            policy = Balancer(p.ball.k, pivot(p))
            h.mode = Balance(policy, p.ball.k, p.ball.radius * 1e3, self.sensor.cam, lag=lag(self.ball))
        else:
            h.mode = Hold(h.setpoint)

    def _sim(self, msg: dict) -> None:
        p, act = self.plant, msg["action"]
        if act == "timescale":
            self.k = float(msg["k"])
            return
        if act in ("reset", "kind"):
            self.ball = msg.get("kind", self.ball) if act == "kind" else self.ball
            if self.ball not in BALLS:
                raise ValueError(f"ball {self.ball!r}: one of {list(BALLS)}")
            mode = self.mode
            self._build()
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
        kind, h = msg["type"], self.host
        if kind == "mode":
            self._set_mode(msg["mode"])
        elif kind == "stream":
            if self.mode == "stream":
                self.motion.stream(msg["pose"])
        elif kind == "move":
            if self.mode != "move":
                raise ValueError("Go: switch to Move first")
            plan = self.motion.move(h.setpoint, msg["target"], msg["speed"])
            self.emit({"type": "planned", "T": plan.T, "Tmin": plan.Tmin, "binding": plan.binding})
        elif kind == "script":
            if self.mode != "script":
                raise ValueError("Run: switch to Script first")
            home = plan_move(self.motion.planner, RATE, h.setpoint, np.zeros(6), 0.5)
            h.mode = ScriptRun(msg["name"], home)
        elif kind == "stopScript":
            self.plant.wrench[:] = 0
            h.mode = Hold(h.setpoint)
        elif kind == "sim":
            self._sim(msg)
        else:
            raise ValueError(f"unknown command {kind!r}")

    def _world(self) -> None:
        """The simulated world between chunks: the script's disturbance, a lost ball."""
        p, mode = self.plant, self.host.mode
        if isinstance(mode, ScriptRun) and mode.script.disturb:
            w = mode.script.disturb(mode.elapsed(p.t))
            p.wrench[:] = 0 if w is None else w
        if p.placed and p.ball_state()["pos"][2] < -LOST_MM:
            p.park_ball()
            self.emit({"type": "error", "message": "the ball fell off the plate"})

    def _loop(self) -> None:
        wall_last = last_frame = time.perf_counter()
        restarted = False
        while not self._stop.is_set():
            while not self.inbox.empty():
                msg = self.inbox.get()
                try:
                    self._apply(msg)
                except (ValueError, KeyError) as e:
                    self.emit({"type": "error", "message": str(e)})
            now = time.perf_counter()
            wall, wall_last = now - wall_last, now
            t0 = self.plant.t
            due = min(t0 + wall * self.k, t0 + MAX_CHUNK)
            try:
                self._world()
                self.runner.advance(due)
            except Exception as e:  # noqa: BLE001 — any failure of the simulation
                if restarted and self.plant.t < RETRY:
                    self.emit({"type": "error", "message": f"simulation stopped (failed twice): {e}",
                               "fatal": True})
                    return
                self.emit({"type": "error", "message": f"simulation failed, restarted at home: {e}"})
                self._build()
                restarted = True
                continue
            restarted = restarted and self.plant.t < RETRY
            self.rt_sim += self.plant.t - t0
            self.rt_wall += wall
            if now - last_frame >= FRAME:
                last_frame = now
                self.emit(self._frame())
            time.sleep(max(0.0, TICK - (time.perf_counter() - now)))

    def _frame(self) -> dict:
        """host: what the real host reports: encoder crank angles (rad) and
        rates, their pose by FK, its setpoint and crank targets, the drives'
        peak load since the last frame, its estimate of the ball (plate frame
        mm, mm/s). sim: the simulated world: the plate's true pose (what the
        page draws), the ball (world mm, quaternion wxyz), how fast it runs."""
        p, h = self.plant, self.host
        st, mode = h.status, h.mode
        ball = est = script = None
        if p.placed:
            j = p.m.joint("ball").qposadr[0]
            ball = {"pos": (p.d.qpos[j:j + 3] * 1e3).tolist(), "quat": p.d.qpos[j + 3:j + 7].tolist()}
        if isinstance(mode, Balance) and (e := mode.est.state())["ok"]:
            est = {"pos": e["pos"].tolist(), "vel": e["vel"].tolist()}
        if isinstance(mode, ScriptRun):
            script = {"name": mode.name, "elapsed": mode.elapsed(p.t), "T": mode.script.duration}
        rt = self.rt_sim / self.rt_wall if self.rt_wall > 0 else 1.0
        out = {"type": "frame",
               "host": {"t": h.t, "mode": self.mode, "pose": h.measured().tolist(),
                        "setpoint": h.setpoint.tolist(), "q": st.q.tolist(), "qTarget": h.q.tolist(),
                        "qd": st.qd.tolist(), "load": h.load.tolist(), "unreachable": h.unreachable,
                        "blocked": h.blocked, "move": self.motion.progress() if mode is self.motion else None,
                        "script": script, "est": est},
               "sim": {"t": p.t, "world": p.pose().tolist(), "ball": ball, "kind": self.ball,
                       "radius": p.ball.radius * 1e3, "rt": rt, "behind": rt < 0.95 * self.k}}
        h.load = np.zeros_like(h.load)
        self.rt_sim = self.rt_wall = 0.0
        return out
