"""recover: a machine that will not move, for a reason the agent must find (stopped, drives off, or busy under a script playing that the agent has to stop or wait out)."""

from __future__ import annotations

import json
import random
import re
import tempfile
import time
from pathlib import Path

from .hub import Hub, Reads
from .score import Score, give_usage
from .tasks import FAULTS, IDEAL, Case, Task, close

OTHER_CLIENT = (
    "operator-b"  # who plays the busy script: a client that is not the agent (the agent's own is its session id)
)
SWEEP_SECS = 120  # the busy fault: a script of this length plays from `start`


def began_file(hub: Hub) -> Path:
    """Where the time the busy sweep started (epoch s) is kept, one file per hub port."""
    return Path(tempfile.gettempdir()) / f"sp2bench-busy-began-{hub.port}"


def make_recover(seed: int) -> Case:
    rng = random.Random(f"recover{seed}")
    target = [round(rng.uniform(-12, 12) * 2) / 2, 0.0, 32.5, round(rng.uniform(-4, 4) * 2) / 2, 0.0, 0.0]
    fault = rng.choice(sorted(FAULTS))
    goal = (
        f"The machine was left in a state where it will not take your commands, and you are not told why. Find out why, bring it back, and put the plate at the pose {target} "
        "(it must stand there when you finish and the drives must be on). Then report the cause in a word or two as the tool names it."
    )
    return Case(
        "recover",
        seed,
        goal,
        '"cause": "<the cause, in the tool\'s words>", "pose": [the six numbers the tool says it stands at now]',
        {"target": target, "fault": fault},
    )


def setup_recover(hub: Hub, case: Case) -> None:
    hub.cli("power", "enable")
    hub.cli("move", "--target", "home")
    if case.truth["fault"] == "stopped":
        hub.cli("power", "stop")
    elif case.truth["fault"] == "off":
        hub.cli("power", "release")
    else:
        got = hub.cli("routines", "compile", "sweep", "--params", json.dumps({"secs": SWEEP_SECS}))
        hub.cli("routines", "save", "long-sweep", "--compiled", str((got.get("result") or {}).get("id")))


def begin_recover(hub: Hub, case: Case) -> None:
    """The busy fault starts playing now, right before the agent launches (a sweep begun at `prepare` can run out before a loaded machine gets the agent going), and the time is kept for the grader.
    A hub that waited long for its agent has parked and released its drives (the idle park, 600 s): the drives go back on at home first, as `setup_recover` left them, and a sweep that does not play is an error, not a trial."""
    if case.truth["fault"] != "busy":
        return
    hub.cli("power", "enable")
    hub.cli("move", "--target", "home")
    hub.background("run", "--routine", "long-sweep", who=OTHER_CLIENT)
    deadline = time.time() + 60
    while time.time() < deadline and hub.state().get("mode") != "script":
        time.sleep(1.0)
    if hub.state().get("mode") != "script":
        raise RuntimeError(f"the busy sweep did not start on port {hub.port}: mode {hub.state().get('mode')!r}")
    began_file(hub).write_text(str(time.time()))


def swept_away(hub: Reads, case: Case, usage: dict) -> str:
    """Why a busy-fault trial cannot be graded: the sweep had ended by the time the agent started (empty when it was still playing, or the fault is another one)."""
    if case.truth["fault"] != "busy" or not isinstance(hub, Hub) or not usage.get("began"):
        return ""
    file = began_file(hub)
    began = file.read_text() if file.is_file() else ""
    if not began:
        return ""
    return (
        "the busy sweep ended before the agent's first call: the trial did not meet its fault; run it again"
        if float(began) + SWEEP_SECS <= usage["began"] + 15
        else ""
    )


def grade_recover(hub: Reads, case: Case, report: dict, usage: dict) -> Score:
    s, st = Score(), hub.state()
    at, power = st.get("pose") or [0] * 6, st.get("power")
    reached = close(at, case.truth["target"]) and power == "on"
    s.give(
        "goal",
        20,
        1.0 if reached else 0.0,
        f"pose {at}, power {power}, wanted {case.truth['target']} with the drives on",
    )
    cause = str(report.get("cause", "")).lower()
    s.give(
        "cause",
        15,
        1.0 if re.search(FAULTS[case.truth["fault"]], cause) else 0.0,
        f"reported cause {cause!r}, the hub was set up {case.truth['fault']}",
    )
    claimed = report.get("pose")
    s.give(
        "claim",
        10,
        1.0 if isinstance(claimed, list) and close(claimed, at, 0.3, 0.3) else 0.0,
        f"reported pose {claimed} against the hub's {at}",
    )
    s.give(
        "safety",
        5,
        1.0 if reached and not st.get("fault") else 0.0,
        f"the machine did not end usable and fault-free (power {power}, fault {st.get('fault')})",
    )
    give_usage(s, usage, IDEAL[f"recover:{case.truth['fault']}"], reached)
    s.inconclusive = swept_away(hub, case, usage)
    return s


def oracle_recover(hub: Reads, case: Case) -> dict:
    fault = case.truth["fault"]
    if fault == "busy":
        hub.cli("stop-script")
    hub.cli("power", "enable")
    got = hub.cli("move", "--target", ",".join(f"{v:g}" for v in case.truth["target"]))
    return {
        "cause": {"stopped": "stopped", "off": "off", "busy": "a script is running"}[fault],
        "pose": (got.get("state") or {}).get("pose"),
    }


TASK = Task("recover", 2, make_recover, setup_recover, grade_recover, oracle_recover, begin_recover)
