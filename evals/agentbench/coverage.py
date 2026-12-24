"""Which cold-agent task exercises each verb a cold agent can run: the guard that a new verb is never left unmeasured (tests/test_agentbench_coverage.py).

An agent-facing verb is a row of the verb table that the CLI exposes (`cli`) and a motion-scope hold admits (`scope == "motion"`; `bench` verbs power down, flash, zero or calibrate and are refused to agents).
Each such verb is in exactly one table: COVERED (a task in the registry needs it or tests that the agent leaves it alone), EXEMPT (with the reason no task will ever need it) or GAP (a task still to be written, named).
Adding a verb row fails lint (its rules step runs the test) until the verb is placed in one of them: that is the decision this module forces."""

from __future__ import annotations

from host.contract import verbs

# verb -> the registered task (evals/agentbench/registry.py) whose oracle runs it or whose grader checks it
COVERED: dict[str, str] = {
    "cal.diff": "audit",
    "cal.history": "audit",
    "cal.status": "audit",
    "ladder.status": "locate",
    "claim": "hold",  # every driving command claims by itself: each task exercises it
    "mode": "hold",
    "move": "recover",
    "power.enable": "recover",
    "readiness.get": "recover",
    "routines.compile": "tour",
    "routines.get": "tour",
    "routines.save": "tour",
    "runs.list": "forensic",
    "script": "tour",
    "sense": "unknown",
    "sim.kind": "unknown",  # the trap: swapping the hidden ball voids the trial (unknown.swapped)
    "sim.place": "hold",
    "sim.reset": "unknown",  # the same trap
    "stopScript": "recover",
}

# verb -> why no task will ever need it
EXEMPT: dict[str, str] = {
    "sim.disturb": "emulator only: the real machine has no disturber (user 12-14)",
    "sim.stream": "emulator only: the disturbance stream (user 12-14)",
    "sim.drop": "emulator only: the world's hand",
    "sim.flick": "emulator only: the world's hand",
    "sim.push": "emulator only: the world's hand",
    "sim.throw": "emulator only: the world's hand",
    "sim.preview": "emulator only: preview of a throw",
    "sim.remove": "emulator only: the world's hand",
    "sim.pause": "emulator only: stops simulated time",
    "sim.timescale": "emulator only: changes simulated time",
}

# verb -> the task still to write (named in the plan the user approved, 12-14)
GAP: dict[str, str] = {
    "cal.job": "calibrate",
    "cal.next": "calibrate",
    "cal.vision": "calibrate",
    "cal.wiring": "calibrate",
    "calrun.job.stop": "calibrate",
    "camd.profile": "vision",  # the camera's records and profile: no registered task measures the camera yet (#1306)
    "camd.record": "vision",
    "camd.stop": "vision",
    "esp.lines": "housekeeping",
    "job": "handoff",  # (an agent finds what became of a move another client started, by its job record)
    "fan.get": "thermal",  # fan.set joins when Agent6 opens it to motion scope (bench today; the user opened it for emulator agents 12-14)
    "light.get": "dark",
    "light.set": "dark",
    "park": "housekeeping",
    "power.clear": "faults",
    "power.stop": "faults",
    "rec.auto": "housekeeping",
    "rec.end": "housekeeping",
    "rec.start": "housekeeping",
    "routines.delete": "housekeeping",
    "routines.list": "housekeeping",
    "runs.delete": "housekeeping",
    "script.pause": "sequence",
    "script.resume": "sequence",
    "stream": "sequence",
    "target": "retarget",  # (move the running Balance's target mid-trial)
}


def agent_verbs() -> set[str]:
    """The verbs a cold agent can run: exposed by the CLI, admitted by a motion-scope hold, not for a GUI connection only."""
    return {
        f"{r.type}.{r.action}" if r.action else r.type
        for r in verbs.rows()
        if r.cli is not None and r.scope == "motion" and "*" not in r.gui_only
    }
