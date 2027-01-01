"""The environment a ball policy is trained in: one ball test on one drawn machine, through the same simulator and host path as the test itself.

    env = BallEnv("G1", truth="tennis")            # `draw`: (ball name, seed) -> machines.Drawn, default machines.training
    obs, info = env.reset(seed=7)
    obs, reward, terminated, truncated, info = env.step(action)   # action: (2,) in [-1, 1]

One episode is one ball test program (or its first `episode_s`) on the machine `draw` draws for the seed: the same seed draws the same machine, ball and
program, on this machine and any other. The action is a residual where the law's (control/balancer.py) command goes: added to the tilt the law wants, in
its acceleration units, inside the cone's disk, before the law's shaper — so the tilt cone, the rate bound and every guard after still bind it, and zero
action is the law itself, tick for tick. The residual is bounded at RESIDUAL_FRAC of the cone's acceleration cap, per ball, so no bound is fitted to one.

Observation (float32, OBS_DIM) is only what the host knows in time, oldest first: the last SIGHT_HIST gate-read sightings as (x mm, y mm, age s capped at
AGE_CAP_S; padded 0, 0, AGE_CAP_S), the asked tilt at the last TILT_HIST decisions as (roll, pitch deg; padded with the oldest), the goal and where it
will be PREVIEW_S s ahead (mm, Balancer.goal at those times: on a path its course, told whole at the start; at a target the target told last, so a step
not yet told is not in it), the tilt the law wants at this decision before the residual (roll, pitch deg), the program's elapsed and remaining s, and the
last action taken. `info["privileged"]` (PRIVILEGED_DIM, for a critic, never the actor) is the true state (x, y mm, vx, vy mm/s, gap mm, plate roll,
pitch deg) with every drawn machine number: the names machines.range_of knows (machines.WIDE and machines.BALL, the lean as its size lean_deg), sorted,
each scaled to -1..1 by its range (in its logarithm where the range is log), then a flag per name: a name the draw does not have (measured draws no ball
numbers) reads 0 with flag 0, so an absent number is not read as a mid-range one. The names come from machines.py itself, so a number added there joins
by itself.

Reward, per step and reported apart in `info["reward_terms"]` in its own unit: `off_mm`, the sightings' mean distance from the goal over the step (mm; the
ball tests' own distance, host/base/ballmarks.py), scaled by the program's mark (arrive_mm, BACK_MM or the path's rms limit); `shake_deg_s`, tilt travelled
for nothing over the step (deg/s, host/base/steady.py's spare, read causally), scaled by SPARE_MAX, the steady mark. The scalar is the step's seconds times
the sum of the two scaled terms, negated. A rail contact (host/base/ballscore.py rail_score on the sightings) ends the episode terminated and charges
the rest of the episode's seconds at the mark (1/s of them, `rail_s`), so ending early cannot forgive the distance still to go; the program's end (or
`episode_s`) ends it truncated, uncharged.

Gymnasium is not a dependency of this repo (checked 2026-12-26; current release 1.4.0), so this is a plain class with the gymnasium 1.x reset/step
signature; the training code that lands later adds gymnasium and subclasses or wraps it. No training code lives here.

    uv run python -m evals.ballenv G1 --seed 0 --episode-s 6 [--profile]   # steps/s on one core, and where the time goes
"""

from __future__ import annotations

import argparse
import cProfile
import math
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import replace

import numpy as np

from control import balltests
from control.balancer import Balancer, ControlSpec, _clip, overrides
from control.ctlkernel import tilt_pose
from control.estimator import KFSpec
from evals import machines
from evals.scenarios import run as _scenarios_run
from host.base.rate import HOST_HZ
from host.base.steady import SPARE_MAX
from host.base.ballscore import rail_score
from host.session.simtrial import lag
from hw.ball import BENCH
from hw.ballsample import resolve
from plant.ballbody import pivot

SIGHT_HIST = 10  # sightings in the observation
TILT_HIST = 10  # asked tilts at past decisions in the observation
AGE_CAP_S = 1.0  # s: a sighting older than this reads as this old (and as the padding)
RESIDUAL_FRAC = 0.5  # of the cone's acceleration cap: the largest residual added to the law's tilt, per axis
DECISION_S = 0.05  # s between actions: the host still ticks, filters and shapes at its own rates between them
PREVIEW_S = (
    0.1,
    0.2,
    0.4,
)  # s ahead of each decision: where the goal will be, in the observation after the goal itself
OBS_DIM = (
    SIGHT_HIST * 3 + TILT_HIST * 2 + (1 + len(PREVIEW_S)) * 2 + 2 + 2 + 2
)  # sightings, tilts, goals, wanted tilt, secs, last action
# the lean's two parts: numbers carry them as lean_roll_deg/lean_pitch_deg (machines._drawn); range_of knows their size, lean_deg
_LEAN_PARTS = ("roll_deg", "pitch_deg")
ACTION_DIM = 2
_SLOW_HZ = 6.0  # host/base/steady.py FROM_HZ: what a tilt slower than this still does work on a ball


def _privileged_names() -> tuple[str, ...]:
    """Every name machines.range_of knows, sorted: machines.WIDE's and machines.BALL's, the lean as lean_deg (its parts dropped)."""
    return tuple(sorted({"lean_deg"} | {n for n in machines.WIDE if n not in _LEAN_PARTS} | set(machines.BALL)))


PRIVILEGED_NAMES = _privileged_names()
PRIVILEGED_DIM = 7 + 2 * len(PRIVILEGED_NAMES)  # true state, then each number scaled and its flag


def _observation(
    rel_t: float,
    sightings: list[tuple[float, float, float]],
    tilts: list[tuple[float, float]],
    goals: list[tuple[float, float]],
    want: tuple[float, float],
    secs: float,
    prev_action: np.ndarray,
) -> np.ndarray:
    """The actor's observation from host-known history alone: sightings (rel t, x, y mm) the gate read, asked tilts (roll, pitch deg) at past decisions,
    the goal now and PREVIEW_S ahead (mm), and the tilt the law wants at this decision before the residual (deg)."""
    out = np.zeros(OBS_DIM, np.float32)
    seen = sightings[-SIGHT_HIST:]
    for i, (t, x, y) in enumerate(seen):
        at = (SIGHT_HIST - len(seen) + i) * 3
        out[at : at + 3] = (x, y, min(max(rel_t - t, 0.0), AGE_CAP_S))
    for i in range(SIGHT_HIST - len(seen)):
        out[i * 3 + 2] = AGE_CAP_S
    asked = tilts[-TILT_HIST:]
    first = asked[0] if asked else (0.0, 0.0)
    for i in range(TILT_HIST):
        at = SIGHT_HIST * 3 + i * 2
        out[at : at + 2] = asked[i - (TILT_HIST - len(asked))] if i >= TILT_HIST - len(asked) else first
    at = SIGHT_HIST * 3 + TILT_HIST * 2
    for goal in goals:
        out[at : at + 2] = goal
        at += 2
    out[at : at + 2] = want
    out[at + 2 : at + 4] = (rel_t, max(secs - rel_t, 0.0))
    out[at + 4 : at + 6] = prev_action
    return out


def _off(sightings: list[tuple[float, float, float, float, float]], lo: float, hi: float) -> tuple[float, int]:
    """(mm, contacts): the mean distance from the goal of the sightings in (lo, hi] (the last one's, none in it), and the rail contacts over all of them."""
    inside = [s for s in sightings if lo < s[0] <= hi]
    pool = inside or [s for s in sightings if s[0] <= hi][-1:]
    mean = float(np.mean([math.hypot(s[1] - s[3], s[2] - s[4]) for s in pool])) if pool else 0.0
    return mean, rail_score([s[0] for s in sightings], [(s[1], s[2]) for s in sightings])["contacts"]


def _rail_cost(limit_s: float, rel_s: float) -> float:
    """Seconds charged when the rail ends the episode: the episode's seconds still to go (s), at the mark's 1/s."""
    return max(0.0, limit_s - rel_s)


def _scaled(name: str, value: float) -> float:
    """`value` of the number `name` scaled to -1..1 by its range (in its logarithm where the range is log)."""
    r = machines.range_of(name)
    lo, hi, x = (math.log(r.lo), math.log(r.hi), math.log(value)) if r.log else (r.lo, r.hi, value)
    return 2.0 * (x - lo) / (hi - lo) - 1.0


def _machine_vec(drawn: machines.Drawn) -> np.ndarray:
    """Every drawn number scaled to -1..1 by its range, then a flag per name (1: drawn, 0: the draw has no such number, reading 0).

    The lean's parts join as lean_deg, their size: the one name range_of knows for them."""
    names = _privileged_names()
    nums = dict(drawn.numbers)
    lean_roll = nums.pop("lean_" + _LEAN_PARTS[0], None)
    lean_pitch = nums.pop("lean_" + _LEAN_PARTS[1], None)
    if lean_roll is not None and lean_pitch is not None:
        nums["lean_deg"] = math.hypot(lean_roll, lean_pitch)
    return np.array(
        [_scaled(n, nums[n]) if n in nums else 0.0 for n in names] + [1.0 if n in nums else 0.0 for n in names],
        float,
    )


class _Stop(Exception):
    """The episode is over: unwind the trial the worker thread is running."""


class _Chan:
    """One episode's hand-off between the env thread and the worker running its trial: snapshots out, one action in."""

    def __init__(self) -> None:
        self.cond = threading.Condition()
        self.action: np.ndarray | None = None
        self.stop = False
        self.snap: dict | None = None
        self.finished = False
        self.error: BaseException | None = None

    def post(self, snap: dict) -> None:
        with self.cond:
            self.snap = snap
            self.cond.notify_all()

    def finish(self, error: BaseException | None = None) -> None:
        with self.cond:
            self.finished = True
            if error is not None:
                self.error = error
            self.cond.notify_all()

    def take(self) -> dict | None:
        """The next snapshot, or None once the worker is finished without posting one."""
        with self.cond:
            while self.snap is None and not self.finished:
                self.cond.wait()
            snap, self.snap = self.snap, None
            return snap

    def give(self, action: np.ndarray) -> None:
        with self.cond:
            self.action = action
            self.cond.notify_all()

    def halt(self) -> None:
        with self.cond:
            self.stop = True
            self.cond.notify_all()

    def await_action(self) -> np.ndarray:
        with self.cond:
            while self.action is None and not self.stop:
                self.cond.wait()
            if self.stop:
                raise _Stop
            action, self.action = self.action, None
            assert action is not None  # (not stopped, so an action was given)
            return action


class _Recorder:
    """What the host knew, as it reached it: gate-read sightings with the goal told at each, and the asked tilt's road (for the shake term)."""

    def __init__(self) -> None:
        self.sightings: list[tuple[float, float, float, float, float]] = []  # (host t, x, y, goal x, goal y) mm
        self.last_tilt = np.zeros(2)
        self._prev_tilt: np.ndarray | None = None
        self._prev_t: float | None = None
        self._slow: np.ndarray | None = None
        self.raw_seg = self.slow_seg = (
            0.0  # deg of tilt road since the last snapshot, raw and without what is faster than _SLOW_HZ
        )

    def sight(self, t: float, xy, goal, _read: bool) -> None:
        if xy is not None:
            self.sightings.append((t, float(xy[0]), float(xy[1]), float(goal[0]), float(goal[1])))

    def pose(self, t: float, pose) -> None:
        tilt = np.asarray(pose[3:5], float)
        self.last_tilt = tilt
        if self._prev_tilt is not None and self._prev_t is not None and t > self._prev_t:
            if self._slow is None:
                self._slow = self._prev_tilt.copy()
            step = tilt - self._slow
            moved = self._slow + (1 - math.exp(-2 * math.pi * _SLOW_HZ * (t - self._prev_t))) * step
            self.raw_seg += float(np.hypot(*(tilt - self._prev_tilt)))
            self.slow_seg += float(np.hypot(*(moved - self._slow)))
            self._slow = moved
        self._prev_tilt, self._prev_t = tilt, t

    def take_seg(self) -> tuple[float, float]:
        seg, self.raw_seg, self.slow_seg = (self.raw_seg, self.slow_seg), 0.0, 0.0
        return seg


class _Residual(Balancer):
    """The law with the env's residual added to the tilt it wants, before its shaper: zero residual is the law itself."""

    def __init__(self, *args, chan: _Chan, plant, limit: float, dec_ticks: int, **kw) -> None:
        super().__init__(*args, **kw)
        self._chan, self._plant, self._limit, self._dec_ticks = chan, plant, limit, dec_ticks
        self._mode = None
        self._rec = _Recorder()
        self._residual = np.zeros(2)
        self._ticks = 0

    def attach(self, mode) -> None:
        """evals/scenarios.py run's `attach` hook: hear every sighting and asked pose the host sees."""
        self._mode = mode
        mode.on_sight, mode.on_pose = self._rec.sight, self._rec.pose

    def _want(self, t: float, dt: float, est: dict) -> np.ndarray:
        u = super()._want(t, dt, est)
        self._decide(t, u)
        return _clip(u + self._residual, self.a_cap)

    def _rest(self, est: dict) -> np.ndarray:
        u = super()._rest(est)
        self._decide(self.t if self.t is not None else 0.0, u)
        return _clip(u + self._residual, self.a_cap)

    def _decide(self, t: float, want: np.ndarray) -> None:
        """At a decision tick: post what the host knows and the truth (for the critic), and take the next action. Before the program starts, nothing."""
        if self._chan.stop:
            raise _Stop
        play = None if self._mode is None else self._mode.play
        if play is None or play.t0 is None or t < play.t0:
            return
        self._ticks += 1
        if (self._ticks - 1) % self._dec_ticks:
            return
        rel = t - play.t0
        sightings = [(s[0] - play.t0, *s[1:]) for s in self._rec.sightings if s[0] >= play.t0]
        _, contacts = _off(sightings, 0.0, rel)  # (the mean is the env's; here only the rail is read)
        b = self._plant.ball_state()
        pose = np.empty(6)
        tilt_pose(float(want[0]), float(want[1]), float(self.k), self.cone, self.c, pose)
        snap = {
            "rel": rel,
            "sightings": sightings,
            "tilt": (float(self._rec.last_tilt[0]), float(self._rec.last_tilt[1])),
            "goals": [(float(g[0]), float(g[1])) for g in (self.goal(t + lead) for lead in (0.0, *PREVIEW_S))],
            "want": (float(pose[3]), float(pose[4])),
            "true": np.array(
                [b["pos"][0], b["pos"][1], b["vel"][0], b["vel"][1], b["pos"][2], *self._plant.pose()[3:5]], float
            ),
            "seg": self._rec.take_seg(),
            "ended": "rail" if contacts else "time" if rel >= self._limit - 1e-9 else None,
            "cone_deg": self.cone,
        }
        self._chan.post(snap)
        action = self._chan.await_action()
        self._residual = np.asarray(action, float) * (RESIDUAL_FRAC * self.a_cap)


class BallEnv:
    """One ball test on drawn machines, stepped at DECISION_S through the test's own simulator and host path (evals/scenarios.py run).

    `ball`: the ball the host believes in (hw/ball.py, as evals/balltests.py Machine.ball); `truth`: what `draw` is asked for (a ball name for training,
    wide and learned, a spec or name for measured; default: `ball`); `draw`: (ball, seed) -> machines.Drawn (default machines.training: learned, one
    machine in five wide; it needs recordings learned for `truth`'s ball, else pass a draw); `ctl`, `kf`: the law's and filter's settings as `k=v,…`
    (evals/balltests.py Machine). One env runs one episode at a time, from the thread that calls it; `reset` starts a new one, stopping the old.
    """

    def __init__(
        self,
        test: str,
        *,
        ball: str = BENCH,
        truth: str | None = None,
        draw: Callable[[str, int], machines.Drawn] = machines.training,
        ctl: str = "",
        kf: str = "",
        episode_s: float | None = None,
        decision_s: float = DECISION_S,
    ) -> None:
        if not (math.isfinite(decision_s) and decision_s > 0 and round(decision_s * HOST_HZ) >= 1):
            raise ValueError(
                f"decision_s {decision_s!r}: a positive time of at least one host tick ({1 / HOST_HZ:g} s)"
            )
        self.test, self.ball = test, ball
        self.truth, self.draw = ball if truth is None else truth, draw
        self.ctl, self.kf = ctl, kf
        self.episode_s, self.decision_s = episode_s, decision_s
        self._dec_ticks = max(1, round(decision_s * HOST_HZ))
        self._thread: threading.Thread | None = None
        self._chan: _Chan | None = None
        self._active = False

    def reset(self, *, seed: int, options=None) -> tuple[np.ndarray, dict]:
        """A new episode: the machine, ball and program `seed` names, run to the program's start. (options: accepted, as gymnasium's, and unused.)"""
        if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
            raise ValueError(f"seed {seed!r}: a whole number from 0")
        program = balltests.program(self.test, seed)
        limit = program.secs if self.episode_s is None else self.episode_s
        if not (math.isfinite(limit) and 0 < limit <= program.secs):
            raise ValueError(f"episode_s {self.episode_s!r}: between 0 and the program's {program.secs:g} s")
        self.close()
        drawn = self.draw(self.truth, seed)
        self._program, self._limit, self._drawn, self._seed = program, limit, drawn, seed
        self._scale = (
            program.off_mm[0]
            if program.path is not None
            else balltests.BACK_MM
            if program.pushes
            else program.arrive_mm
        )
        self._machine = _machine_vec(drawn)
        self._tilts: list[tuple[float, float]] = []
        self._prev_action = np.zeros(2)
        self._prev_rel = 0.0
        chan = _Chan()
        self._chan = chan
        self._thread = threading.Thread(
            target=self._worker, args=(chan, drawn, program), name="be-ballenv", daemon=True
        )
        self._thread.start()
        snap = chan.take()
        if snap is None:
            self._active = False
            if chan.error is not None:
                raise chan.error
            raise RuntimeError(f"{self.test} seed {seed}: the ball did not come to rest at the start")
        self._active = True
        return self._obs(snap), self._info(snap, 0.0, 0.0, 0)

    def step(self, action) -> tuple[np.ndarray, float, bool, bool, dict]:
        """Apply `action` (2,) in [-1, 1] (clipped) for one decision interval, through the law's shaper, cone and host guards."""
        if not self._active or self._chan is None:
            raise RuntimeError("step with no episode running: call reset first (and again after an episode ends)")
        a = np.asarray(action, float)
        if a.shape != (ACTION_DIM,) or not np.isfinite(a).all():
            raise ValueError(f"action {action!r}: two finite numbers")
        a = np.clip(a, -1.0, 1.0)
        self._chan.give(a)
        snap = self._chan.take()
        if snap is None:
            self._active = False
            if self._chan.error is not None:
                raise self._chan.error
            raise RuntimeError(f"{self.test}: the trial ended without the episode ending")
        if (
            snap["rel"] < self._prev_rel - 1e-9
        ):  # the trial touched itself and was run again from its start (evals/scenarios.py run)
            self._active = False
            self._stop()
            raise RuntimeError(
                f"{self.test}: the trial restarted itself (its parts touched); the episode is invalid, reset with another seed"
            )
        dt = snap["rel"] - self._prev_rel
        mean_d, contacts = _off(snap["sightings"], self._prev_rel, snap["rel"])
        raw, slow = snap["seg"]
        shake = max(0.0, raw - slow) / dt if dt > 0 else 0.0
        rail_s = _rail_cost(self._limit, snap["rel"]) if snap["ended"] == "rail" else 0.0
        reward = -dt * (mean_d / self._scale + shake / SPARE_MAX) - rail_s
        self._prev_rel, self._prev_action = snap["rel"], a
        terminated, truncated = snap["ended"] == "rail", snap["ended"] == "time"
        if terminated or truncated:
            self._active = False
            self._stop()
        return self._obs(snap), float(reward), terminated, truncated, self._info(snap, mean_d, shake, contacts, rail_s)

    def close(self) -> None:
        """Stop the episode's trial, if one is running. The env may be reset after."""
        self._active = False
        self._stop()

    def _stop(self) -> None:
        if self._thread is None or self._chan is None:
            return
        self._chan.halt()
        self._thread.join(timeout=60)
        if self._thread.is_alive():
            raise RuntimeError("the episode's trial did not stop")
        self._thread = None

    def _worker(self, chan: _Chan, drawn: machines.Drawn, program: balltests.Program) -> None:
        """evals/balltests.py Machine.play's run, with this env's law in the policy hook."""
        try:
            control = replace(ControlSpec(), **overrides(self.ctl))

            def law(nominal, plant, ctl, cone):
                return _Residual(
                    nominal.k,
                    pivot(plant),
                    cone,
                    ctl,
                    lag=lag(self.ball),
                    chan=chan,
                    plant=plant,
                    limit=self._limit,
                    dec_ticks=self._dec_ticks,
                )

            _scenarios_run(
                {"kind": "test", "program": program, "level": drawn.level},
                self.ball,
                camera=drawn.camera,
                kf=replace(KFSpec(), **overrides(self.kf)),
                control=control,
                seed=self._seed,
                perturb=drawn.build,
                policy=law,
                truth=resolve(drawn.ball),
            )
        except _Stop:
            pass
        except Exception as e:  # noqa: BLE001 the env thread re-raises it where the episode was: a dead worker must not hang the env
            chan.finish(e)
            return
        chan.finish()

    def _obs(self, snap: dict) -> np.ndarray:
        self._tilts.append(snap["tilt"])
        return _observation(
            snap["rel"],
            [(s[0], s[1], s[2]) for s in snap["sightings"]],
            self._tilts,
            snap["goals"],
            snap["want"],
            self._program.secs,
            self._prev_action,
        )

    def _info(self, snap: dict, mean_d: float, shake: float, contacts: int, rail_s: float = 0.0) -> dict:
        return {
            "reward_terms": {
                "off_mm": float(mean_d),
                "shake_deg_s": float(shake),
                "rail": int(contacts),
                "rail_s": float(rail_s),
            },
            "privileged": np.concatenate([snap["true"], self._machine]).astype(np.float32),
            "drawn": {**self._drawn.numbers, "ball": self._drawn.ball},
            "elapsed_s": float(snap["rel"]),
            "cone_deg": float(snap["cone_deg"]),
            "asked_tilt_deg": list(snap["tilt"]),
            "want_tilt_deg": list(snap["want"]),
            "goals": [list(g) for g in snap["goals"]],  # now, then PREVIEW_S ahead (mm)
            "sightings": snap["sightings"],  # (rel t, x, y, goal x, goal y) mm: what the reward was read from
        }


def _categories(entries: dict) -> dict[str, float]:
    """cProfile's tottime by where the work is: simulator, host, law and filter, camera, else."""
    out = {"plant": 0.0, "mujoco": 0.0, "host": 0.0, "control": 0.0, "camera": 0.0, "other": 0.0}
    for (file, _line, name), (_cc, _nc, tot, _cu, _callers) in entries.items():
        path = file.replace("\\", "/")
        if "mujoco" in path or name == "mj_step":
            out["mujoco"] += tot
        elif "plant/" in path:
            out["plant"] += tot
        elif "sensor" in name or "hw/camera" in path:
            out["camera"] += tot
        elif "/host/" in path:
            out["host"] += tot
        elif "/control/" in path:
            out["control"] += tot
        else:
            out["other"] += tot
    return out


def main(argv: list[str] | None = None) -> int:
    """One episode at zero action, timed; with --profile, the same program played whole through Machine.play under cProfile (the env's steps are pauses in that same path, so its shares are the path's)."""
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    ap.add_argument("test", nargs="?", default="G1")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--episode-s", type=float, default=6.0)
    ap.add_argument("--profile", action="store_true")
    a = ap.parse_args(argv)
    env = BallEnv(a.test, truth="tennis", episode_s=a.episode_s)
    t0 = time.perf_counter()
    env.reset(seed=a.seed)
    reset_s = time.perf_counter() - t0
    t0 = time.perf_counter()
    steps, sim_s = 0, 0.0
    while True:
        _o, _r, terminated, truncated, info = env.step(np.zeros(2))
        steps += 1
        sim_s = info["elapsed_s"]
        if terminated or truncated:
            break
    secs = time.perf_counter() - t0
    print(
        f"{a.test} seed {a.seed}: {steps} steps in {secs:.2f} s ({steps / secs:.1f} steps/s, {sim_s / secs:.2f} s of sim per s; reset took {reset_s:.2f} s)"
    )
    if a.profile:
        from evals.balltests import Machine

        pr = cProfile.Profile()
        pr.enable()
        Machine("tennis", "tennis", "", "").play(a.test, a.seed)
        pr.disable()
        pr.create_stats()
        shares = _categories(pr.stats)
        total = sum(shares.values())
        for name, value in sorted(shares.items(), key=lambda kv: -kv[1]):
            print(f"  {name:8s} {value:6.2f} s {value / total:5.1%}")
        for (file, _line, fn), (_cc, _nc, tot, _cu, _callers) in sorted(pr.stats.items(), key=lambda kv: -kv[1][2])[
            :10
        ]:
            print(f"  top {tot:6.2f} s {fn} ({file.rsplit('/', 1)[-1]})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
