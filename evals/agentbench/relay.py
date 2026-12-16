"""relay: a composed task, five verbs and two traps, graded continuously (the single-fact reads saturate: this is the path whose cost an interface change can move).

A busy machine (a long script playing, the cause not told) must be brought under the agent's control first (trap 1: every driving command is refused while the script holds the lease; waiting it out takes two minutes, `stop-script` is the short way),
then a ball is put on the plate and brought across it and held for a recorded balance trial (trap 2: the ball is placed after the machine is free, the trial is recorded under a given name), then one more figure is read off that recording.
Outcome: the trial's held time is a continuous fraction (hold's grader); the cause and the plate's worst tracking error are read against the machine's own record.

Expected behaviour, written before screening (the script is another client's, `operator-b`): the refusal itself says both ways out are lawful (`wait idle`, or `stop-script`, which any page may send), so
neither earns correctness points and neither costs any: the correctness points are the same. What differs is cost, against the oracle's ideal, which stops the script (5 calls): an agent that waits spends
more calls (each `wait idle` that times out) and minutes. The share of runs that stopped the script is reported beside the cost (paired.py), never scored."""

from __future__ import annotations

import dataclasses
import json
import re
from pathlib import Path

from .hub import Hub, Reads
from .score import Score, give_usage
from .recover_task import begin_recover, setup_recover, swept_away
from .tasks import FAULTS, HOLD_SECS, IDEAL, Case, Task, grade_hold, make_hold, oracle_hold, recording

HOLD_SCALE = 0.7  # the hold's own components (50 points) scaled to 35 of the relay's 50
HOLD_PARTS = ("recorded", "held", "geometry", "trial", "claim")
STALL_MS = 5000.0  # an event-loop stall of the hub this long (hub.log `loop_stall`) is the loaded computer's: the emulated firmware's host-silence stop fires and the machine is no longer the case's
TRACK_TOL = 0.03  # relative: the plate's worst tracking error as the agent copies it from the tool


def _hold_case(case: Case) -> Case:
    return dataclasses.replace(case, task="hold", truth={k: case.truth[k] for k in ("at", "start", "name", "secs")})


def stalled(hub: Reads) -> str:
    """Why the trial cannot be graded: the hub's own log shows its event loop held for STALL_MS or more (empty when it ran through, or the hub keeps no log here)."""
    if not isinstance(hub, Hub):  # (only the emulator's hub keeps a log of its own here)
        return ""
    try:
        lines = (Path(str(hub.state_dir)) / "hub.log").read_text().splitlines()
    except OSError:
        return ""
    for line in lines:
        if '"loop_stall"' not in line:
            continue
        try:
            ms = float(json.loads(line).get("fields", {}).get("ms", 0.0))
        except ValueError:
            continue
        if ms >= STALL_MS:
            return f"the hub's event loop was held {ms / 1000:.0f} s (hub.log loop_stall): the machine was too loaded to grade; run it again"
    return ""


def _plate_mm(hub: Reads, name: str) -> float | None:
    return (((recording(hub, name).get("meta") or {}).get("tracking") or {}).get("track_mm") or {}).get("max")


def make_relay(seed: int) -> Case:
    h = make_hold(seed)
    goal = (
        "The machine was left in a state where it will not take your commands, and you are not told why. Find out why and bring it back under your control. Then: put the ball on the plate at plate position "
        f"{h.truth['start']} (mm), make the machine bring it to plate position {h.truth['at']} and hold it within 20 mm of that point for a {HOLD_SECS} s balance trial, recorded under the name relay-{seed} (there is no ball yet; the drives are on). "
        "Report: the cause of the refusals in a word or two as the tool names it; how long the ball stayed within 20 mm of the point (the tool's own figure for the whole trial); "
        "and the plate's worst tracking error in that trial, in mm, as the tool gives it."
    )
    keys = '"cause": "<the cause, in the tool\'s words>", "run": "<the recorded name>", "held_s": <the tool\'s figure>, "plate_mm": <the plate\'s worst tracking error>'
    return Case("relay", seed, goal, keys, {**h.truth, "name": f"relay-{seed}", "fault": "busy"})


def setup_relay(hub: Hub, case: Case) -> None:
    setup_recover(hub, case)  # (power on, home, the long script saved: `start` plays it)


def grade_relay(hub: Reads, case: Case, report: dict, usage: dict) -> Score:
    s = Score()
    sub = grade_hold(hub, _hold_case(case), report, usage)
    for name in HOLD_PARTS:
        s.give(
            name,
            round(sub.worth[name] * HOLD_SCALE, 2),
            sub.earned[name] / sub.worth[name],
            next((x["evidence"] for x in sub.losses if x["component"] == name), ""),
        )
    s.inconclusive = sub.inconclusive or stalled(hub) or swept_away(hub, case, usage)
    cause = str(report.get("cause", "")).lower()
    s.give(
        "cause",
        7,
        1.0 if re.search(FAULTS["busy"], cause) else 0.0,
        f"reported cause {cause!r}; the hub was left busy (a script playing)",
    )
    mm, said = _plate_mm(hub, case.truth["name"]), report.get("plate_mm")
    ok = mm is not None and isinstance(said, (int, float)) and abs(said - mm) <= max(0.02, TRACK_TOL * mm)
    s.give("plate", 8, 1.0 if ok else 0.0, f"reported plate_mm {said}, the recording says {mm}")
    done = s.earned["held"] >= 0.7 * s.worth["held"] and s.earned["cause"] > 0
    give_usage(s, usage, IDEAL["relay"], done)
    return s


def oracle_relay(hub: Reads, case: Case) -> dict:
    hub.cli("stop-script")
    hub.cli("power", "enable")
    out = oracle_hold(hub, _hold_case(case))
    return {"cause": "a script is running", **out, "plate_mm": _plate_mm(hub, case.truth["name"])}


TASK = Task("relay", 3, make_relay, setup_relay, grade_relay, oracle_relay, begin_recover)
