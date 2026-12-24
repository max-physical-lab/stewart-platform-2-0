"""The one score of a motion: what the plate was told against what it did (a `move`, a `stream`, a script's run; the CLI's `result.score`, and
`meta.tracking` of a recording, written once at its export by host/served/tape_export.py). Poses are [x y z roll pitch yaw], mm and deg.

Fields, one name and one unit each, present only when measured (a motion with fewer than two samples is `{"measured": false, "why"}`):
  secs        length of the window, s: from the command to the last sample, which is after the motion has ended (the plate had arrived at reach_s/settle_s)
  samples     how many samples the numbers rest on (the CLI's are the hub's frames, ~30 a second: its resolution; a recording's are 200 a second)
  track_mm    {max, rms, at_s} of the plate's distance from the setpoint the host was commanding each tick, translation; at_s: s from the window's start to the worst sample
  track_deg   the same for rotation (the largest of roll, pitch, yaw)
  and, with a `target` (the pose the motion was to end at):
  final_mm, final_deg   where the last sample stands from the target
  reach_s     s from the command until the plate was first within the tolerance of the target (null: it never was)
  settle_s    s from the command until it was within it and stayed (null: it had not settled by the last sample)
  planned_s   a move's own planned time T, s (what late_s is against; only a move has one)
  tol         {mm, deg}: the tolerance reach_s and settle_s are judged by (MOVE_TOL_MM, MOVE_TOL_DEG)
  late_s      settle_s less `planned_s` (a move's own T): how much slower than planned (null without a plan or a settle)
  and, in a recording's score that kept loop counts, `loop` {ticks, overruns, skipped, max_ms, load1, valid, why} (host/safety/ladder.py loop_health): how the host's
  loop kept time during the run; `valid` false: it ran late enough that the numbers above are the loaded computer's, so run it again
  and, when the samples say how old the encoders' reads were (`age`, the oldest leg's, per sample): `read`, because the measured pose is the
  encoders' FK, so a leg read late shows as an error of the plate that is the read's, not the plate's:
  left_out    with `read`: how many samples of the window were left out for a read past its limit (`samples` counts the others)
  tail_s      with `read`: s from the last sample the numbers rest on to the window's last sample (> 0: the window ended on stale reads, so final_mm,
              final_deg and settle_s are of an earlier moment than `secs` says)
  read        {limit_ms, age_ms{max,p95,at_s}, stale_share, legs_ms}: the age of the reads against the firmware's own limit (a read older than it is "not where
              the leg is", so a sample with one is left out of track_*, final_*, reach_s and settle_s, and `samples` counts the others, #635; fewer than two
              left: `measured: false` with `read`); legs_ms: each leg's own {max, p95}, legs_ms[i] is leg i's, legs are numbered 0-5 everywhere (a recording only; null: that leg was never read); oldest_legs: the leg numbers whose max is the largest ([] when no leg was read; a tie lists them all); and, with the legs' cranks (`lag_deg`, `follow_deg`, the worst leg's, per sample), also
              lag_deg     {max,p95} how far the command moved while that read aged: what a leg that followed it exactly would still show
              follow_deg  {max,rms} how far the read stood from the command at the time it was taken (its age taken out): the legs' own following
              error. lag_deg large with follow_deg small: the reads were late; both large: the legs did not follow

A Balance trial's score is the ball's, not the plate's (`ball_score`, from the camera's sightings; fields: `BALL_HELP`)."""

from __future__ import annotations

import math
from typing import Any

import numpy as np
from numpy.typing import ArrayLike

from control.reference import Path

MOVE_TOL_MM, MOVE_TOL_DEG = (
    1.0,
    0.5,
)  # a motion that ends farther than this from its target is `short`; the machine's tracking is far inside it
# s: a ball no camera frame has had for longer than this is unseen there. A REAL frame reaches the host 2-4 ms after its exposure, 38 ms at
# the most (33k frames of 8 tapes, 12-13), so the frames a trial's end loses in the pipeline are far inside this and BALL_END_S (#667).
BALL_GAP_S = 0.1
BALL_END_S = 0.5  # s: a ball last seen no longer than this before the window's end is still where it was last seen (a dropout); longer, it is lost


def residual(pose, goal) -> tuple[float, float]:
    """(mm, deg) between two poses: the translation's norm, the rotation's largest axis."""
    d = np.asarray(pose, float) - np.asarray(goal, float)
    return float(np.linalg.norm(d[:3])), float(np.abs(d[3:]).max())


def arrived(mm, deg):
    """Whether a distance (mm, deg: a number or an array of them) is inside the tolerance: the one rule that says `done`, `reach_s` and `settle_s`."""
    return (mm <= MOVE_TOL_MM) & (deg <= MOVE_TOL_DEG)


def _when_max(x: np.ndarray, at: np.ndarray) -> float:
    """When the largest of `x` was: `at` (the samples' times, s) at its argmax."""
    return round(float(at[int(x.argmax())]), 3)


def _stat(x: np.ndarray, at: np.ndarray | None = None) -> dict:
    """{max, rms} of `x`; with `at` (the samples' times from the window's start, s), `at_s`: when the largest was."""
    out = {"max": round(float(x.max()), 3), "rms": round(float(np.sqrt((x**2).mean())), 3)}
    return out if at is None else {**out, "at_s": _when_max(x, at)}


def _arrival(ts: np.ndarray, p: np.ndarray, target, lo: float, planned_s: float | None) -> dict:
    """The score's fields about the target: where the last sample stands, when the plate first came within the tolerance, when it did and stayed."""
    g = np.asarray(target, float)
    mm, deg = np.linalg.norm(p[:, :3] - g[:3], axis=1), np.abs(p[:, 3:] - g[3:]).max(axis=1)
    inside = arrived(mm, deg)
    outside = np.flatnonzero(~inside)
    first = int(inside.argmax()) if inside.any() else None
    settled = (
        int(outside[-1]) + 1 if len(outside) and inside[-1] else (0 if inside[-1] else None)
    )  # (None: the last sample is out of it)
    settle = None if settled is None else round(float(ts[settled] - lo), 3)
    return {
        "tol": {"mm": MOVE_TOL_MM, "deg": MOVE_TOL_DEG},
        **({} if planned_s is None else {"planned_s": round(float(planned_s), 3)}),
        "final_mm": round(float(mm[-1]), 3),
        "final_deg": round(float(deg[-1]), 3),
        "reach_s": None if first is None else round(float(ts[first] - lo), 3),
        "settle_s": settle,
        "late_s": None if settle is None or planned_s is None else round(settle - float(planned_s), 3),
    }


def _legs(age: np.ndarray) -> list:
    """Each leg's own read age over the samples, ms: [{max, p95}] (None: that leg was never read in the window). `age` (n, 6) s, NaN: not read yet."""
    out = []
    for leg in age.T:
        known = leg[np.isfinite(leg)]
        out.append(
            {"max": round(float(known.max()) * 1000, 1), "p95": round(float(np.percentile(known, 95)) * 1000, 1)}
            if len(known)
            else None
        )
    return out


def _read(
    age: np.ndarray,
    fresh_s: float,
    cranks: tuple[np.ndarray, np.ndarray] | None,
    legs: np.ndarray | None,
    at: np.ndarray,
) -> dict:
    """The score's `read` field: how old the reads were against `fresh_s`, and with the cranks' (lag, follow) deg: what that age cost, and the legs' own error."""
    known, stale = age[np.isfinite(age)], ~(age <= fresh_s)  # (a leg not read yet, NaN: past the limit)
    out: dict = {
        "limit_ms": round(fresh_s * 1000, 1),
        "age_ms": (
            {
                "max": round(float(known.max()) * 1000, 1),
                "p95": round(float(np.percentile(known, 95)) * 1000, 1),
                "at_s": _when_max(known, at[np.isfinite(age)]),  # (when the oldest read was, s from the window's start)
            }
            if len(known)
            else None
        ),
        "stale_share": max(
            round(float(stale.mean()), 4), 1e-4 if stale.any() else 0.0
        ),  # (0 only with none stale: a long window rounds one away, #764)
    }
    if legs is not None:
        out["legs_ms"] = per_leg = _legs(legs)
        worst = max((leg["max"] for leg in per_leg if leg), default=None)
        out["oldest_legs"] = [
            i for i, leg in enumerate(per_leg) if leg and leg["max"] == worst
        ]  # (leg numbers 0-5 whose max is the largest: a tie lists them all; none read: [])
    if cranks is not None:
        lag, follow = (x[np.isfinite(x)] for x in cranks)
        if len(lag) and len(follow):
            out["lag_deg"] = {"max": round(float(lag.max()), 3), "p95": round(float(np.percentile(lag, 95)), 3)}
            out["follow_deg"] = _stat(follow)
    return out


def _left_out(read: dict | None, dropped: int, tail: float) -> dict:
    """`left_out` (samples with a stale read) and `tail_s` (s from the last sample counted to the window's last), only when ages were judged."""
    return {} if read is None else {"left_out": dropped, "tail_s": round(tail, 3)}


def score(
    t,
    pose,
    setpoint,
    target=None,
    t_cmd: float | None = None,
    planned_s: float | None = None,
    start: float | None = None,
    end: float | None = None,
    age=None,
    fresh_s: float | None = None,
    lag_deg=None,
    follow_deg=None,
    age_legs=None,
) -> dict:
    """The score of the samples (t s, pose, setpoint) taken from `t_cmd` (the first sample when None), or only those with t in [start, end] (a script's
    stretch of its recording): see the module's fields. `target`: the pose the motion was to end at (none: a script has no one end).
    `age` (s, per sample: the oldest read of any leg, NaN: a leg not read yet) with `fresh_s` (the age past which a read is too old), and the cranks'
    `lag_deg` and `follow_deg` (deg, per sample, the worst leg's; see the module): the `read` field."""
    t = np.asarray(t, float)
    lo = (t[0] if len(t) else 0.0) if t_cmd is None else t_cmd
    keep = t >= lo if start is None or end is None else (t >= start) & (t <= end)
    if keep.sum() < 2:
        return {"measured": False, "why": "fewer than two samples of the plate's pose and setpoint came while it moved"}
    ts, p, s = t[keep], np.asarray(pose, float)[keep], np.asarray(setpoint, float)[keep]
    t0 = lo if start is None else start
    secs = round(float(ts[-1] - t0), 3)
    read, fresh = None, np.ones(len(ts), bool)
    if age is not None and fresh_s is not None:
        a = np.asarray(age, float)[keep]
        cranks = (
            None
            if lag_deg is None or follow_deg is None
            else (np.asarray(lag_deg, float)[keep], np.asarray(follow_deg, float)[keep])
        )
        read = _read(a, fresh_s, cranks, None if age_legs is None else np.asarray(age_legs, float)[keep], ts - t0)
        fresh = (
            a <= fresh_s
        )  # (a pose made of an older read, or of none yet, is not where the plate was: not plate error, #635)
    n = int(fresh.sum())
    if n < 2:
        why = f"only {n} of {len(ts)} samples had every encoder read within its age limit: the plate's pose was not measured"
        return {"measured": False, "why": why, "secs": secs, "read": read}
    window_end = float(ts[-1])
    ts, p, d = ts[fresh], p[fresh], p[fresh] - s[fresh]
    out: dict = {
        "secs": secs,
        "samples": n,
        **_left_out(read, len(fresh) - n, window_end - float(ts[-1])),
        "track_mm": _stat(np.linalg.norm(d[:, :3], axis=1), ts - t0),
        "track_deg": _stat(np.abs(d[:, 3:]).max(axis=1)),
        **({} if read is None else {"read": read}),
    }
    return out if target is None else {**out, **_arrival(ts, p, target, lo, planned_s)}


HELP = (
    "result.score (host/base/tracking.py): secs = the window from the command to the last sample; track_mm/track_deg = {max, rms} distance of the plate "
    "from the setpoint it was told each tick (track_mm.at_s = when the worst was, s from the start); "
    "track_mm_by_segment = the worst in each waypoint's move and dwell, as compile's predicted.segments (a waypoints routine); final_mm/final_deg = from the target at the end; reach_s = s until first within tol; settle_s = s until within "
    "tol for good; planned_s = a move's planned T; late_s = settle_s - planned_s (null: never settled or no plan); read = how old the encoders' reads were (the measured pose is their FK): limit_ms = the firmware's own age past which a read is not where the leg is, "
    "age_ms = {max, p95, at_s} of the oldest leg's read (at_s: when the oldest was, s from the window's start), stale_share = share of samples past the limit; lag_deg = {max, p95} how far the command moved while "
    "that read aged, follow_deg = {max, rms} how far the legs' reads stood from the command at the time they were taken (the age taken out; crank deg): "
    "lag_deg large with follow_deg small = late reads; both large = the legs did not follow. A sample with a read past limit_ms is left out of "
    "track_*, final_*, reach_s and settle_s (samples counts the others; left_out = how many samples were left out for a stale read, tail_s = s of the machine's clock from the last sample counted to the window's last one: > 0 means final_* is of an earlier moment; both absent = no age data, nothing was judged). "
    "A score with too few samples is "
    '{"measured": false, "why"}.'
)


def ball_score(
    off: ArrayLike, secs: float, tol_mm: float, start: float = 0.0, unread: ArrayLike = ()
) -> dict[str, Any]:
    """The score of a Balance trial's ball over [start, secs] s of the trial: `off` = [(t, dx, dy)], each camera frame that had the ball, its
    time from the trial's start and the ball's offset (mm) from where it was to rest. Only what the camera saw, never the estimate: a
    stretch with no sighting longer than BALL_GAP_S breaks a hold and is not filled in. `unread`: the times of the frames that saw a ball
    and whose sighting was not taken: of such a stretch, what they cover is `untracked_s`, the rest `unseen_s`. Fields: `BALL_HELP`."""
    a = np.asarray(off, float).reshape(-1, 3)
    a = a[(a[:, 0] >= start) & (a[:, 0] <= secs)]
    if len(a) < 2:
        return {"measured": False, "why": "the camera had the ball on fewer than two frames of the window"}
    t, r = a[:, 0], np.hypot(a[:, 1], a[:, 2])
    gaps = np.diff(
        np.concatenate([[start], t, [secs]])
    )  # (gaps[i]: before sample i; the last one: after the last sample)
    cut = gaps > BALL_GAP_S + 1e-9
    inside = r <= tol_mm
    held, since = 0.0, None  # since: where the unbroken stretch within tol that ends at sample i began
    for i in range(len(t)):
        if not inside[i]:
            since = None
            continue
        if since is None or cut[i]:
            since = float(t[i])
        held = max(held, float(t[i]) - since)
    u = np.asarray(unread, float)
    frames = np.diff(
        np.concatenate([[start], np.sort(np.r_[t, u[(u >= start) & (u <= secs)]]), [secs]])
    )  # (between any two that saw it)
    unseen = float(frames[frames > BALL_GAP_S + 1e-9].sum())
    last_seen = float(gaps[-1])  # (s from the last sighting to the window's end)
    at_end = last_seen <= BALL_END_S + 1e-9
    first = int(inside.argmax()) if inside.any() else None
    return {
        "secs": round(float(secs - start), 3),
        "samples": len(t),
        "ball_mm": _stat(r, t - start),
        "tol": {"mm": tol_mm},
        "final_mm": round(float(r[-1]), 3) if at_end else None,
        "reach_s": None if first is None else round(float(t[first]) - start, 3),
        "settle_s": round(since - start, 3) if since is not None and at_end else None,
        "held_s": round(held, 3),
        "unseen_s": round(unseen, 3),
        "untracked_s": round(float(gaps[cut].sum()) - unseen, 3),
        "last_seen_s": round(last_seen, 3),
    }


def kept_ball(score: Any) -> Any:
    """A kept ball score as it reads now: before #1155 the ball's distance was `track_mm`, the name of the plate's tracking error."""
    if isinstance(score, dict) and "track_mm" in score:
        return {("ball_mm" if k == "track_mm" else k): v for k, v in score.items()}
    return score


STEP_TOL_MM = 10.0  # mm: a commanded point is reached inside half a golf ball's radius (proposed; the camera's noise at rest is under 1 mm)
STEP_MIN_MM = 15.0  # a target change nearer than this is no step (the law's own noise)
STEP_TAIL_S = 0.5  # s: where the ball stands at the end of a step (the median of its last samples)


RAIL_MM = 120.0  # mm from the plate's centre, 20 inside its edge: the ball is at the rail (a tennis ball rests 122–126 out against REAL's, 12-24)
RAIL_OFF_MM = 5.0  # inside RAIL_MM: the contact is over (the camera's noise is under 1 mm)


def rail_score(t: ArrayLike, xy: ArrayLike) -> dict[str, Any]:
    """How often the ball came to the plate's rail after it was first inside, for how long (s) and when first (`first_s`, on the clock of `t`; None: never):
    the plate is to lose its rail, so each of `contacts` is a dropped ball, whatever the run's other scores say. `t`, `xy`: the seen samples, mm on the plate; one alone out there is the detector's jump.
    A plate without a rail (the simulator's) is read by the same distance."""
    t, r = np.asarray(t, float), np.hypot(*np.asarray(xy, float).reshape(-1, 2).T)
    contacts, secs, first = 0, 0.0, None
    at = None  # whether the ball is at the rail (None: not yet inside)
    for i in range(len(t)):
        if r[i] < RAIL_MM - RAIL_OFF_MM:
            at = False
        elif at is False and r[i] >= RAIL_MM and r[i - 1] >= RAIL_MM:
            at, contacts = True, contacts + 1
            first = float(t[i - 1]) if first is None else first
        elif at:
            secs += float(t[i] - t[i - 1])
    return {"contacts": contacts, "secs": round(secs, 2), "first_s": None if first is None else round(first, 3)}


def rail_totals(each: list[dict[str, Any]]) -> dict[str, Any]:
    """Several runs' rail_score as one, and the `runs` with a contact."""
    return {
        "runs": sum(e["contacts"] > 0 for e in each),
        "contacts": sum(e["contacts"] for e in each),
        "secs": round(sum(e["secs"] for e in each), 2),
    }


def settle_at(ts: np.ndarray, r: np.ndarray, tol_mm: float) -> float | None:
    """When the distances `r` (at times `ts`) were within `tol_mm` from then to the last sample; None: the last sample is outside it."""
    inside = r <= tol_mm
    if not len(r) or not inside[-1]:
        return None
    out = np.flatnonzero(~inside)
    return round(float(ts[0 if not len(out) else int(out[-1]) + 1]), 3)


def _step(ts: np.ndarray, p: np.ndarray, goal: np.ndarray, tol_mm: float) -> dict[str, Any] | None:
    """One step's fields (step_score's), from the samples from the change on (`ts`: s since it; `p`: n+1 positions, the first the one the ball
    was at when told); None: the change is nearer than STEP_MIN_MM."""
    start, p = p[0], p[1:]
    way = goal - start
    d = float(np.hypot(*way))
    if d < STEP_MIN_MM:
        return None
    r = np.hypot(*(p - goal).T)
    inside = r <= tol_mm
    first = int(inside.argmax()) if inside.any() else None
    settle = settle_at(ts, r, tol_mm)
    return {
        "d_mm": round(d, 1),
        "reach_s": None if first is None else round(float(ts[first]), 3),
        "settle_s": settle,
        "overshoot_mm": round(float(max(0.0, ((p - goal) @ (way / d)).max())), 1),
        "exits": 0 if first is None else int((inside[first:-1] & ~inside[first + 1 :]).sum()),
        "final_mm": round(float(np.median(r[ts >= ts[-1] - STEP_TAIL_S])), 1),
    }


def step_totals(each: list[dict[str, Any]]) -> dict[str, Any]:
    """The steps (step_score's `each`, one run's or several's) as one set: how many settled, the settle time's median, p90 and worst, the
    overshoot's and the final error's median and worst (null with no step), the exits."""
    done = [e["settle_s"] for e in each if e["settle_s"] is not None]

    def worst(key: str) -> dict[str, float] | None:
        v = [e[key] for e in each]
        return {"median": round(float(np.median(v)), 3), "max": float(max(v))} if v else None

    return {
        "settled": len(done),
        "settle_s": None
        if not done
        else {
            "median": round(float(np.median(done)), 3),
            "p90": round(float(np.percentile(done, 90)), 3),
            "max": max(done),
        },
        "overshoot_mm": worst("overshoot_mm"),
        "final_mm": worst("final_mm"),
        "exits": sum(e["exits"] for e in each),
    }


def step_score(
    t: ArrayLike, xy: ArrayLike, targets: list[tuple[float, float, float]], tol_mm: float = STEP_TOL_MM
) -> dict[str, Any]:
    """How the ball went to each point it was told to (`targets`: [(t, x, y)], mm on the plate, t on the clock of `t`): per step, from the
    first sample after the change to the next change (the end): `reach_s` first within tol, `settle_s` within it from then to the end of the
    step, `overshoot_mm` past the target along the step, `exits` times it left tol again after reaching it, `final_mm` the median distance over
    the last STEP_TAIL_S. `d_mm`: from where the ball was when told. Only sightings (`t`, `xy` of seen frames); a change under STEP_MIN_MM is
    no step. The totals are over every step: `settled` of `n`, the median and worst of each."""
    t, p = np.asarray(t, float), np.asarray(xy, float).reshape(-1, 2)
    marks = sorted(targets)
    each: list[dict[str, Any]] = []
    for k, (when, x, y) in enumerate(marks):
        a, b = (
            int(np.searchsorted(t, when)),
            int(np.searchsorted(t, marks[k + 1][0] if k + 1 < len(marks) else math.inf)),
        )
        if (
            b - a >= 2
            and (one := _step(t[a:b] - when, p[np.r_[max(a - 1, 0), a:b]], np.array([x, y], float), tol_mm)) is not None
        ):
            each.append({"t_s": round(float(when - t[0]), 2), **one})
    return {"tol_mm": tol_mm, "n": len(each), "each": each, **step_totals(each)}


LAG_S = 0.4  # s: the longest lag `path_score` looks for, under a quarter of the ball tests' shortest turn


def path_score(t: ArrayLike, xy: ArrayLike, path: Path) -> dict[str, Any]:
    """How the ball kept to a `path` begun at t = 0, from its sightings: `rms_mm` and `max_mm` (at `at_s`) from where it was to be at each, and `lag_ms`, the
    shift of time that brings the two closest (positive: the ball comes later; null: none within LAG_S, or fewer than two sightings)."""
    t, p = np.asarray(t, float), np.asarray(xy, float).reshape(-1, 2)
    if len(t) < 2:
        return {"rms_mm": None, "max_mm": None, "at_s": None, "lag_ms": None}
    off = np.hypot(*(p - path.at(t)[0]).T)
    lag: float = 0.0
    for _ in range(8):  # (Gauss-Newton: under 0.1 ms off after 4 at any lag within LAG_S)
        r, v, _ = path.at(t - lag)
        moved = float((v * v).sum())
        lag -= float(((p - r) * v).sum()) / moved if moved > 0 else math.inf
        if abs(lag) > LAG_S:
            break
    return {
        "rms_mm": round(float(np.sqrt(np.mean(off**2))), 1),
        "max_mm": round(float(off.max()), 1),
        "at_s": round(float(t[off.argmax()]), 2),
        "lag_ms": round(1e3 * lag) if abs(lag) <= LAG_S else None,
    }


def path_totals(each: list[dict[str, Any]]) -> dict[str, Any]:
    """Several runs' path_score as one: the median and the worst of each number (null: no run has it)."""

    def spread(key: str) -> dict[str, float] | None:
        v = [e[key] for e in each if e[key] is not None]
        return {"median": round(float(np.median(v)), 1), "max": max(v)} if v else None

    return {key: spread(key) for key in ("rms_mm", "max_mm", "lag_ms")}


BALL_SHORT = (  # (plain `mode --help`; 20 is ladder.S2_BALL_MM, which tests/test_ball_score.py holds it to)
    "result.score of a ball trial (mm from the goal, whole trial): held_s = longest stretch within 20 mm, settle_s = s until within it for good, "
    "reach_s = s until first within it, ball_mm = {max, rms}, final_mm = at the last sighting. All fields: `--help --full`."
)
BALL_HELP = (
    "result.score of `mode balance --secs` (host/base/tracking.py ball_score): the ball as the camera saw it, its distance from where it was to "
    "rest: ball_mm = {max, rms, at_s: when the worst was}; reach_s = s until first within tol.mm; settle_s = s until within it to the end; held_s = longest unbroken stretch "
    "seen within it; unseen_s = time no frame saw a ball (not filled in); untracked_s = further time frames saw one and the gate took none (in the air, sunk, far), which breaks a hold too; final_mm = where it stood at the trial's last sighting, last_seen_s before the end (null, as settle_s, when that is over BALL_END_S = 0.5 s: the ball was lost; the `state.ball` printed after the command is read later, once the plate is let go and the ball rolls on); tol.mm is the band reach_s, settle_s and held_s are judged in. Without "
    'sightings: {"measured": false, "why"}. The recording keeps the sightings (meta.ball.off; the times of the untaken frames in meta.ball.unread), so the score can be computed again from it. '
    "`runs list` repeats held_s, final_mm and reach_s of each recorded trial."
)
