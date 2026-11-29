"""The legs bench's limits and the checks of what a client asks (pure: numbers in, numbers or `Refused` out). Moved here from host/legs/safety.py (00-R23).

Theta is a leg's crank angle as the bench calls it (90 = vertical up, 0 = horizontal out); q is the G474's crank rad/deg. The limits:
  HOLD_ERR / RAMP_ERR  deg a leg may read from its command (held / ramped) before Stop: the one limit of a hold or a `move`
  gate                 a run's own limit (`gate`, deg): without one a run is never stopped for tracking error, only recorded
  RUN_PEAK             deg/s: the one bound of a run's speed (a cosine's peak, a traj's fastest sample step)
  TH_MIN..TH_MAX       theta a `move` may ask for; a traj may span 0..TRAJ_TH_MAX
A traj must start where the legs are (TRAJ_START_TOL) and is sampled uniformly (TRAJ_DT)."""

from __future__ import annotations

import re
from dataclasses import dataclass

import numpy as np

from host import accel_bound

# the limits are data (host/rigdata.py: one definition each); re-exported here for the checks below
from host.rigdata import HOLD_ERR, MOVE_PEAK_MAX, RAMP_ERR, RUN_PEAK, TH_MAX, TH_MIN, TRAJ_DT, TRAJ_MIN_N, TRAJ_START_TOL, TRAJ_TH_MAX, TRIM_PEAK  # noqa: F401, E501 (re-exported: verbs.py imports the limits from here)
LEG_MOVES = ("arrive", "traj", "roundtrip")
LIVE = ("arming", "running", "pausing", "paused")  # a run's phases while it holds the legs
ACTIVE = LIVE[1:]  # ...and while it is being commanded
NUMBERS = "theta (one, or six) and peak speed (deg/s, > 0) are numbers"


class Refused(ValueError):
    """A request the bench will not carry out; the message is the page's."""


def th_q(i: int, th):
    return (16 - th) if i % 2 == 0 else (th - 16)


def q_th(i: int, q):
    return (16 - q) if i % 2 == 0 else (16 + q)


def err_limit(ramp_legs, leg: int, phase: str | None, gate: float | None) -> float | None:
    """deg that `leg` may read from its command before Stop. None: not gated (a run without a `gate` is only recorded)."""
    if phase in ACTIVE:
        return gate if gate else None
    return RAMP_ERR if leg in ramp_legs else HOLD_ERR


@dataclass(frozen=True)
class Start:
    mode: str
    to: np.ndarray | float  # one theta for all legs, or six
    peak: float
    gate: float | None
    traj: np.ndarray | None = None  # N x 6 theta samples
    dt: float | None = None  # their spacing, s
    cmd_sha1: str | None = None  # the identity of the command a traj stands for (host/tape.py command_hash), as the client labels it
    replay_of: str | None = None  # a replay's original root (host/tapestat.py identity): kept in the header, never checked against the file


def parse_start(args: dict, th_now: np.ndarray) -> Start:
    """The page's `start` {mode, to, peak[, gate][, traj, dt]} checked against where the legs are now (`th_now`, theta of each leg)."""
    try:
        peak = float(args["peak"])
        gate = None if args.get("gate") is None else float(args["gate"])
        mode = args.get("mode", "roundtrip")
        to = np.array(args["to"], float) if isinstance(args.get("to"), list) else float(args["to"]) if "to" in args else None
    except (KeyError, TypeError, ValueError) as e:
        raise Refused(f"{NUMBERS} ({e!r})") from e
    if mode not in LEG_MOVES:
        raise Refused(f"mode {mode!r}: arrive, roundtrip or traj")
    traj = dt = None
    if mode == "traj":
        try:
            traj, dt = np.array(args.get("traj", []), float), float(args.get("dt", 0))
        except (TypeError, ValueError) as e:
            raise Refused(f"traj: N x 6 theta samples (N >= {TRAJ_MIN_N}), dt {TRAJ_DT[0]}..{TRAJ_DT[1]} s") from e
        if not (traj.ndim == 2 and traj.shape[1] == 6 and len(traj) >= TRAJ_MIN_N and np.all(np.isfinite(traj)) and TRAJ_DT[0] <= dt <= TRAJ_DT[1]):
            raise Refused(f"traj: N x 6 theta samples (N >= {TRAJ_MIN_N}), dt {TRAJ_DT[0]}..{TRAJ_DT[1]} s")
        if traj.min() < 0.0 or traj.max() > TRAJ_TH_MAX:
            raise Refused(f"traj: theta {traj.min():.1f}..{traj.max():.1f} outside 0..{TRAJ_TH_MAX:g}")
        v = np.abs(np.diff(traj, axis=0)).max() / dt
        if np.abs(traj[0] - th_now).max() > TRAJ_START_TOL:
            raise Refused(f"traj starts {np.abs(traj[0] - th_now).max():.2f} deg from where the legs are: arrive at its start first")
        if v > min(peak, RUN_PEAK) * 1.0001:
            raise Refused(f"traj peak speed {v:.1f} deg/s > {min(peak, RUN_PEAK):g}")
        a, k, leg = accel_bound.sampled_peak_accel(traj, dt)
        if not accel_bound.within(a):
            raise Refused(f"traj: acceleration {a:.0f} deg/s² at sample {k} leg {leg} > the cap {accel_bound.A_LIM:g}")
        to = traj[-1]
    label = args.get("cmd_sha1")
    if label is not None and not (isinstance(label, str) and re.fullmatch("[0-9a-f]{40}", label)):
        raise Refused("cmd_sha1: 40 hex digits (tape.command_hash)")
    root = args.get("replay_of")
    if root is not None and not (isinstance(root, str) and re.fullmatch("[0-9a-f]{40}", root)):
        raise Refused("replay_of: 40 hex digits (tapestat.identity)")
    if to is None or not (np.all(np.isfinite(to)) and np.shape(to) in ((), (6,)) and np.isfinite(peak) and peak > 0 and (gate is None or gate > 0)):
        raise Refused(NUMBERS)
    return Start(mode, to, peak, gate, traj, dt, label, root)


def size_run(st: Start, th_now: np.ndarray) -> float:
    """The run's duration, s (a cosine's peak speed is far/2 * (pi or 2 pi) / dur); Refused: too fast, or nowhere to go."""
    if st.peak > RUN_PEAK:
        raise Refused(f"peak speed {st.peak:g} deg/s > {RUN_PEAK:g}")
    far = float(np.abs(st.to - th_now).max())
    if st.traj is not None:
        assert st.dt is not None
        return (len(st.traj) - 1) * st.dt
    if far < 0.05:
        raise Refused("already there: no move")
    dur = far * np.pi / st.peak / (2 if st.mode == "arrive" else 1)
    a = accel_bound.cosine_peak_accel(far, dur, 0.5 if st.mode == "arrive" else 1.0)
    if not accel_bound.within(a):
        raise Refused(f"{st.mode}: peak acceleration {a:.0f} deg/s² > the cap {accel_bound.A_LIM:g}: slower")
    return dur
