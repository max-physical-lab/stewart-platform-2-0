"""calrun.zero.apply{source:"slip"}: which legs slipped and by how much, found by the plate IMU and put back (layer 2 of the slip pipeline).

The truth a re-zero applies is the reads plus the offsets of the legs the solver names (host/calrun/slipsolve.py): the reads taken at the
rest the plate is at, then, while gravity alone leaves several explanations, probed: the drives on under the continuity hold's lift
(host/calrun/imuturn.py `held_lifted`, `probe_enable`: the whole-turn probe's), each probe a relative move of the cranks within PROBE_DEG a leg of
the first reads (every explanation's true pose inside TASK_BOX: a slip puts the plate where the reads do not say), gravity read at its rest, back to the
first reads and stopped after. The probe moves are relative in the encoder frame, safe whichever leg slipped. `legs`: the legs that may
have slipped (the pool). Refused, never guessed, when the reads already fit (nothing to correct), when no explanation fits or several still do
after ROUNDS probes, or when the one left spans more than APPLY_MAX_LEGS legs: the camera's (calrun.vision.apply); the Enable the slip guard holds stays held for it (host/calrun/slipguard.py)."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import replace

import numpy as np

from host import jsonlog
from host.base.refused import Refused
from host.cal import imucal
from host.calrun import imuturn, slipsolve

TASK_BOX = np.array(
    [25, 25, 25, 15, 15, 20.0]
)  # mm, deg about home: the task space (CLAUDE.md: ±25 mm, ±15°, yaw ±20°); a probe keeps every explanation's true pose in it


SETTLE_S = (
    1.5  # s at rest after a probe move before gravity is read (the holds' 1.0 s; a ±20° move rings the plate on its rods longer than the whole-turn probe's 8°)
)
APPLY_MAX_LEGS = 1  # a re-zero is written for at most this many legs; more are named in the refusal for the camera (sim 12-11, REAL-like model error: one leg 11/12 right and none wrong, two legs 4/12 right and 3/12 wrong, three 1/12 and 6/12)


def inside(ik, home_pose: np.ndarray, q) -> bool:
    """Whether the reads `q` (crank rad) put the plate within TASK_BOX of home (a pose that does not close is not)."""
    try:
        return bool(np.all(np.abs(ik.forward(np.asarray(q, float), np.zeros(6)) - home_pose) <= TASK_BOX))
    except ValueError:
        return False


def find(
    ik, cal: imucal.Cal, obs0: slipsolve.Obs, pool, probe: Callable[[np.ndarray], slipsolve.Obs], rounds: int = slipsolve.ROUNDS
) -> tuple[slipsolve.Verdict, list[slipsolve.Obs]]:
    """The verdict on `obs0` and, while it is ambiguous, on the poses `probe(move)` takes (a relative move of the cranks, rad; its Obs at rest)
    for at most `rounds` probes. Pure but for `probe`."""
    home_pose = ik.forward(np.zeros(6), np.zeros(6))  # (home: the task space is about it)
    obs = [obs0]

    def here(x) -> bool:  # (the plate was last in the task space: an explanation that puts it elsewhere is out)
        return inside(ik, home_pose, x)

    v = slipsolve.solve(ik, cal, obs, pool=pool, plausible=here)
    for r in range(rounds):
        if v.status != "ambiguous":
            break
        move, sep = slipsolve.plan_probe(ik, cal, obs[-1].q, v.survivors, home=obs0.q, seed=r, allowed=here)
        if sep <= 0:
            break
        obs.append(probe(move))
        v = slipsolve.solve(ik, cal, obs, pool=pool, plausible=here)
    return v, obs


def observe(s, cal: imucal.Cal) -> tuple[slipsolve.Obs, imuturn.Rest]:
    """The reads (calibrated, crank rad) and gravity, the plate at rest, and the IMU's rest window (its gyro bias, for the next hop)."""
    r = imuturn.rest(s.machine, cal)
    return slipsolve.Obs.of(cal, np.asarray(s.machine.status().q, float) + s.calib.zero_error, r.f), r


def _home(s, obs0: slipsolve.Obs, voided: Callable[[], bool]) -> None:
    """The cranks back to the reads of the first pose (relative, from where they are now). Best effort: it ends a probe that failed already."""
    try:
        now = np.asarray(s.machine.status().q, float) + s.calib.zero_error
        imuturn.step(s, obs0.q - now, voided, 0.0)
    except Exception as e:  # noqa: BLE001 the failure that brought us here is the one reported; the drives are stopped next either way
        jsonlog.event(
            logging.getLogger(__name__), logging.ERROR, "slip_probe_not_homed", f"slip probe: the plate was not brought back ({type(e).__name__}: {e})"
        )


def _drive(s, cal: imucal.Cal, first: tuple[slipsolve.Obs, imuturn.Rest], legs: list[int], voided: Callable[[], bool]):
    """(verdict, poses): the solver's probes run with the drives on, the plate back at its first pose and the drives stopped after,
    whatever happened (a failure on the way and a Stop included). Each probe's pose carries the gyro's hop from the one before."""
    obs0, rest0 = first
    state = {"driving": False, "rest": rest0}

    def probe(move: np.ndarray) -> slipsolve.Obs:
        lines: list[str] = []
        with imuturn.listening(s, lines):  # (from before the first Enable: the plate settling onto the drives is part of the hop)
            if not state["driving"]:
                state["driving"] = True  # (before the Enable: whatever comes on is stopped below, a wait that timed out included)
                imuturn.probe_enable(s)
                if not s.wait("on", 10.0):
                    raise Refused("zero.apply slip: the drives did not come on for the probe")
                with s.runner.lock:
                    s.host.trim_frozen = True
            imuturn.step(s, move, voided, SETTLE_S)
        o, now = observe(s, cal)
        hop = imuturn.spin(lines, state["rest"], now, cal)
        _hop_evidence(s, move, lines, state["rest"], now, hop)
        state["rest"] = now
        return replace(o, spin=hop)

    try:
        with imuturn.held_lifted(s):
            try:
                return find(s.host.ik, cal, obs0, legs, probe)
            finally:
                if state["driving"] and not voided() and s.runner.failed is None:
                    _home(s, obs0, voided)  # (a failure on the way, too: the plate is not left at a probe pose)
    finally:
        if state["driving"]:
            s.drive_power("stop")
            s.wait("stopped", 10.0)


def _hop_evidence(s, move: np.ndarray, lines: list[str], before: imuturn.Rest, after: imuturn.Rest, hop: np.ndarray | None) -> None:
    """The raw record of one probe hop (the sample lines the gyro was integrated from, both rest windows): a hop that disagrees with FK can be
    replayed offline (REAL 12-12: one live hop was 1.05° off FK, the 273 recorded ones at most 0.38°)."""
    if s.log is None:
        return
    s.log.add(
        "slip_hop",
        move=np.asarray(move, float).tolist(),
        lines=lines,
        before={"w": before.w.tolist(), "f": before.f.tolist(), "first": before.first, "last": before.last},
        after={"w": after.w.tolist(), "f": after.f.tolist(), "first": after.first, "last": after.last},
        spin_ok=hop is not None,
    )


def _evidence(s, cal: imucal.Cal, legs: list[int], v: slipsolve.Verdict, obs: list[slipsolve.Obs], took: float) -> None:
    """Every pose and what the solver made of it: P5's evidence."""
    if s.log is None:
        return
    s.log.add(
        "slip_solve",
        status=v.status,
        legs=[int(g) for g in legs],
        q=[o.q.tolist() for o in obs],
        g=[o.g.tolist() for o in obs],
        spin=[None if o.spin is None else o.spin.tolist() for o in obs],
        best=None if v.best is None else {"legs": list(v.best.legs), "delta_deg": np.degrees(v.best.delta).round(3).tolist()},
        survivors=[
            {
                "legs": list(h.legs),
                "delta_deg": np.degrees(h.delta).round(2).tolist(),
                "misfit": round(h.misfit, 3),
                "spin_chi": round(h.spin_chi, 2),
                "per_pose_deg": [
                    round(slipsolve.tilt_rms(s.host.ik, cal, [o], h.legs, h.delta) * o.weight, 3) for o in obs
                ],  # (unweighted: each pose's own angle)
            }
            for h in v.survivors
        ],
        imu_rev=cal.rev,
        took=round(took, 2),
    )


def _judged(v: slipsolve.Verdict, n_poses: int) -> slipsolve.Hyp:
    """The one hypothesis a re-zero may write; Refused as the module says for every other verdict."""
    if v.status == "clean":
        raise Refused(f"zero.apply slip: the reads fit gravity (tilt {v.baseline:.2f}°): nothing to correct")
    if v.status != "slip" or v.best is None:
        raise Refused(
            f"zero.apply slip: {v.status} after {n_poses - 1} probes (best {[(list(h.legs), np.degrees(h.delta).round(1).tolist()) for h in v.survivors[:3]]}): the camera's"
        )
    if len(v.best.legs) > APPLY_MAX_LEGS:
        raise Refused(
            f"zero.apply slip: legs {list(v.best.legs)} by {np.degrees(v.best.delta).round(1).tolist()}° fit, but more than {APPLY_MAX_LEGS} leg is not written from gravity: the camera's"
        )
    return v.best


def truth(s, legs: list[int], voided: Callable[[], bool] = lambda: False) -> np.ndarray:
    """The session's calibrated reads with the slip the IMU names put back on `legs` (the pool), as the six crank angles a re-zero applies.
    `voided`: a Stop since the command was admitted (the probes end at their next step). Refused as the module says."""
    from host.calrun.calreads import store  # lazy: the store

    if imucal.stale(store(s).history()):  # (it would write zeros the newer calibration disagrees with, #789)
        raise ValueError("calrun.zero.apply slip: the IMU calibration is older than the zeros: measure it again (imurec level) first")
    cal = imucal.of(store(s).read())
    t0 = time.time()
    v, obs = _drive(s, cal, observe(s, cal), legs, voided)
    _evidence(s, cal, legs, v, obs, time.time() - t0)
    best = _judged(v, len(obs))
    here = np.asarray(s.machine.status().q, float) + s.calib.zero_error  # (the reads now: back where they were found)
    return best.corrected(here)
