"""Sim-vs-real validation (docs/bringup.md §6): the same host scripts on both machines, the same metrics from the
logs, compared.

`script_metrics` reads one Run (host/tapes/runlog.py) of a host script (host/session/scenarios.py: the stream about home) with the
marker camera on (host/sense/marker.py): per leg the crank tracking error against the targets sent (after the drives' own
delay: the fitted td, so what is left is the response, not the delay), the encoders' peak speed, and the plate's
pose against the setpoint, about its mean (the constant part is the zero's residual), from the markers (host/sense/marker.py `pose_from_pixels`: the camera's frame, where the ball
is). `balance_metrics` is evals/scenarios.py `metrics` of a Balance trial's log (the real machine's: the host's own
estimate stands for the truth, as `pos`). `compare` lines two metric dicts up with the tolerance each has."""

from __future__ import annotations

import numpy as np

from host.cal.calibrate import HOME
from host.sense.marker import pose_from_pixels
from host.rules.excite import square
from core.profile import smoothstep

# metric -> (relative tolerance, absolute floor): sim and real agree when |a − b| ≤ max(rel·|b|, floor)
TOL = {
    "crank_rms_deg": (0.25, 0.02),
    "crank_max_deg": (0.30, 0.05),
    "speed_peak": (0.15, 0.2),
    "plate_rms_mm": (0.30, 0.15),
    "plate_rms_deg": (0.30, 0.03),
    "settle": (0.30, 0.15),
    "final_rms": (0.30, 0.3),
    "peak_tilt": (0.20, 0.3),
    "max_r": (0.25, 3.0),
    "hop": (0.30, 0.3),
    "misfit": (0.0, 0.03),
}  # the hold-out tap's waveform against the refit sim's (ident/tapfit.py `mismatch`)
# (case, metric) -> its own (relative, floor), where repeats spread wider than TOL: a limit under the mean difference + 3 sigma of the repeats
# is not a test (#986: the sim, 12 camera-noise draws of the selftest's hidden machine against its refit)
CASE_TOL = {
    # the lean the platform balances against is the camera zero's residual (up to 0.26 deg a crank), which no refit carries: 0.37 +- 0.11 deg
    # of tilt against the refit's 0.21
    ("balance:level", "peak_tilt"): (0.20, 0.5),
    # a saturated, ringing drive: rounding puts the refit at 0.26 or 0.33 deg (a 10 urad offset, trimmed out, moves it between them)
    ("script:ring", "crank_rms_deg"): (0.25, 0.12),
}


LEAD = 1.5  # s: the min-jerk move from pose 0 to home before a script
RING = (2.0, 0.3, 0.263, 0.347)  # heave mm, roll deg, their square-wave periods s


def _ring(t: float) -> np.ndarray:
    """Small square waves about home: every edge is a step the loop answers, whose ringing is what kv sets (the host's
    scripts are all slow: ≤ 3 Hz, kv does not show; docs/bringup.md §3)."""
    z, r, pz, pr = RING
    return np.array([0.0, 0.0, z * square(t, pz), r * square(t, pr), 0.0, 0.0])


EXTRA = {
    "ring": (_ring, 2.0)
}  # name -> (trajectory about home, seconds): suite-only scripts, beside host/session/scenarios.py


def scripted(name: str):
    """(pose_of_t, seconds): host/session/scenarios.py's `name` streamed about home after a LEAD s move there from pose 0."""
    from host.session.scenarios import SCENARIOS

    trajectory, duration = EXTRA[name] if name in EXTRA else (SCENARIOS[name].trajectory, SCENARIOS[name].duration)

    def pose_of_t(t: float) -> np.ndarray:
        return HOME * smoothstep(t / LEAD) + (trajectory(min(t - LEAD, duration)) if t > LEAD else 0.0)

    return pose_of_t, LEAD + duration + 0.3


def crank_error(run, ratio: float, td: float) -> tuple[float, float]:
    """(rms, max) deg over the legs of the encoders' crank angle against the target sent td earlier (ZOH)."""
    err = []
    for i in range(run.sent.shape[1]):
        t, q = run.reads(i)
        keep = t > run.tick_t[0] + LEAD
        k = np.searchsorted(run.tick_t, t[keep] - td, side="right") - 1
        err.append(np.degrees(q[keep] - run.sent[np.clip(k, 0, None), i]))
    e = np.concatenate(err)
    return float(np.sqrt(np.mean(e**2))), float(np.abs(e).max())


def _speed_peak(t, q, start: float) -> float:
    """The encoders' peak speed (crank rad/s) from `start` on, as the crank error is read: not the host's take-over at the
    first ticks, where a machine with a zero error steps by it (the trim; 12-01, the hidden selftest machine: 2.36 rad/s at
    9 ms, its refit twin has no zero error to step by)."""
    keep = t > start
    return float(np.abs(np.diff(q[keep]) / np.diff(t[keep])).max())


def script_metrics(run, marks, cam, setpoint_of_t, ratio: float, td: float, latency: float, sd_px: float = 0.3) -> dict:
    """Metrics of a streamed script: setpoint_of_t(s from the first tick) -> pose (mm, deg)."""
    rms, mx = crank_error(run, ratio, td)
    speed = max(_speed_peak(t, q, run.tick_t[0] + LEAD) for t, q in (run.reads(i) for i in range(run.sent.shape[1])))
    t0, err = run.tick_t[0], []
    for t, px in zip(run.frame_t, run.frame_px, strict=True):
        s = t - latency - t0
        if px is None or s < LEAD:
            continue
        sp = np.asarray(setpoint_of_t(s - td), float)
        pose, _ = pose_from_pixels(px, cam, marks, sp, sd_px)
        err.append(pose - sp)
    e = np.array(err)
    e = (
        e - e.mean(0)
    )  # the motion's error: a constant offset is the camera zero's residual (its own step gates it), which no refit carries
    return {
        "crank_rms_deg": rms,
        "crank_max_deg": mx,
        "speed_peak": speed,
        "plate_rms_mm": float(np.sqrt((e[:, :3] ** 2).mean())),
        "plate_rms_deg": float(np.sqrt((e[:, 3:] ** 2).mean())),
    }


def balance_metrics(log: dict, start: float = 0.0) -> dict:
    """evals/scenarios.py metrics of a Balance log (t from the disturbance's start, pos mm, cmd, gap)."""
    t = log["t"]
    r = np.hypot(*log["pos"].T)
    after = t >= start
    last = t >= t[-1] - 0.5
    tilt = np.hypot(log["cmd"][:, 3], log["cmd"][:, 4])
    out = np.where(after & (r > 5.0))[0]
    settle = 0.0 if not len(out) else float(t[min(out[-1] + 1, len(t) - 1)] - start)
    out = {
        "settle": settle,
        "max_r": float(np.nanmax(r[after])),
        "final_rms": float(np.sqrt(np.nanmean(r[last] ** 2))),
        "peak_tilt": float(tilt[after].max()),
    }  # (the estimate has no value before the first frame: NaN)
    if "gap" in log:  # only the simulated world sees the gap under the ball
        out["hop"] = float(log["gap"][after].max())
    return out


def compare(sim: dict, real: dict, case: str | None = None) -> dict:
    """{metric: {sim, real, diff, tol, ok}} for the metrics both have, at TOL's limits or the case's own (CASE_TOL)."""
    out = {}
    for k in sim.keys() & real.keys():
        rel, floor = CASE_TOL.get((case or "", k), TOL[k])
        lim = max(rel * abs(real[k]), floor)
        out[k] = {
            "sim": sim[k],
            "real": real[k],
            "diff": sim[k] - real[k],
            "tol": lim,
            "ok": abs(sim[k] - real[k]) <= lim,
        }
    return out
