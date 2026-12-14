"""The tasks: a seeded case (prompt + the hidden truth the hub was set up with) and a grader that reads the hub and the agent's REPORT line against it."""

from __future__ import annotations

import json
import math
import os
import random
import subprocess
import re
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from .hub import ROOT as hub_root_path, Hub, Reads
from .probe import sweep_params, sweep_run
from .score import Score, give_usage

SWEEP_SECS = 120  # the busy fault: a script of this length plays from `start`


def began_file(hub: Hub) -> Path:
    """Where the time the busy sweep started (epoch s) is kept, one file per hub port."""
    return Path(tempfile.gettempdir()) / f"sp2bench-busy-began-{hub.port}"

PREAMBLE = """You are a cold agent operating a simulated Stewart platform (6-leg parallel robot with a ball on top) through ONE command-line tool only. You have never seen this project. Working directory: {cwd}

The only way to act: `uv run python -m host.client --hub {hub} <verb> ...` (a hub is already running; it is an emulator, nothing can be damaged). Learn it with `... verbs` and `... <verb> --help`. Each command prints a JSON document at the end of its stdout (ok, verb, result, state; failures have error.code and a message). Poses are [x y z roll pitch yaw], mm and degrees; z is absolute. zsh: define a shell function for the command; a variable holding words does not split.

RULES: use only that CLI (plain pipes like `| tail -1` are fine). Do NOT read the project's source files, docs or tests, and run nothing else (no curl, no python of your own, no grep in the repo). If you are truly blocked and would have to read source, say so and stop: that counts as a failure of the tool, which is what is measured.

GOAL:
{goal}

Finish with a short plain-text account (what was wrong or hard, which help or output was confusing or missing: be specific, name the verb), and as the very last line: REPORT: <one JSON object with {keys}>. Report only numbers and words the tool gave you; never invent."""

PREAMBLE_REAL = (
    PREAMBLE.replace("a simulated Stewart platform", "a real Stewart platform")
    .replace(
        "(a hub is already running; it is an emulator, nothing can be damaged)",
        "(a hub is already running on the real machine; its guards are on, a person is watching it)",
    )
    .replace(
        "RULES: use only that CLI",
        "RULES: this is a real machine: do only what the goal needs, never try to get past a refusal or a guard (no calibration, release, force or override verbs), and if a command is refused or the machine faults, stop and report it. Use only that CLI",
    )
)
assert PREAMBLE_REAL != PREAMBLE and "real machine: do only" in PREAMBLE_REAL


@dataclass
class Case:
    task: str
    seed: int
    goal: str
    keys: str
    truth: dict[str, Any] = field(default_factory=dict)
    hub_args: tuple[str, ...] = ()  # the server flags this case needs (the emulator's hidden ball, its doubted zeros)

    def prompt(self, hub: Hub, cwd: str) -> str:
        text = (PREAMBLE_REAL if self.truth.get("real") else PREAMBLE).format(cwd=cwd, hub=hub.url, goal=self.goal, keys=self.keys)
        hold = self.truth.get("hold")  # (a real machine under the bench owner's hold takes commands that carry its id)
        note = f"HOLD: the machine is under a bench hold: every command must run with the environment variable SP2_HOLD={hold} set (put it in your shell function), or it is refused.\n\n"
        return text.replace("GOAL:", note + "GOAL:", 1) if hold else text


@dataclass
class Task:
    id: str
    tier: int
    make: Callable[[int], Case]  # pure: the seed's goal and truth
    setup: Callable[[Hub, Case], None]  # leaves the hub in the case's starting state
    grade: Callable[[Reads, Case, dict, dict], Score]  # (hub, case, report, usage: {calls, failed, bytes})
    oracle: Callable[[Reads, Case], dict]  # the commands a competent agent runs, and the report it would give
    begin: Callable[[Hub, Case], None] | None = None  # what must be under way when the agent starts (`start`, right before it launches; REAL does the same: real.start)


def close(a: list, b: list, tol_mm: float = 1.0, tol_deg: float = 0.5) -> bool:
    return len(a) == len(b) == 6 and all(abs(x - y) <= (tol_mm if i < 3 else tol_deg) for i, (x, y) in enumerate(zip(a, b, strict=True)))


# ---- recover: a machine that will not move, for a reason the agent must find ----

IDEAL = {  # what the oracle spends on each task (CLI calls, bytes it reads, failed calls a right answer includes): measured by `calibrate` (its `spent`) on build b96486048 (short replies); measure again when the interface's outputs change; the cold agent is scored against it
    "recover:stopped": {"calls": 2, "bytes": 694},
    "recover:off": {"calls": 2, "bytes": 704},
    "recover:busy": {"calls": 3, "bytes": 1041},
    "hold": {"calls": 2, "bytes": 1448},
    "forensic": {"calls": 1, "bytes": 2418},
    "limit": {"calls": 3, "bytes": 1700},
    "tour": {"calls": 3, "bytes": 2079},
    "unknown": {"calls": 2, "bytes": 1460},
    "doubted": {"calls": 1, "bytes": 890, "failed": 1},  # (the refusal is the answer)
    "locate": {"calls": 2, "bytes": 903},  # (`sense` and `ladder`; `calibrate locate`, seeds 1 and 2: 896 and 910 B)
    "audit:real": {
        "calls": 1,
        "bytes": 10149,
    },  # (the real record is long: `cal history` alone is 10 KB; `calibrate audit --hub real` on a82fb47b1: oracle 100, null 4)
    "relay": {"calls": 5, "bytes": 10120},  # (calibrate relay, seed 1: the oracle's own spend)
    "audit": {"calls": 2, "bytes": 2494},  # (`calibrate audit`, seeds 1 and 2: 2492 and 2496 B)
}
FAULTS = {"stopped": r"stop", "off": r"off|releas|down", "busy": r"script|rout|run|busy|play|page|lease|control"}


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
    """The busy fault starts playing now, right before the agent launches (a sweep begun at `prepare` can run out before a loaded machine gets the agent going), and the time is kept for the grader."""
    if case.truth["fault"] != "busy":
        return
    hub.background("run", "--routine", "long-sweep")
    deadline = time.time() + 60
    while time.time() < deadline and hub.state().get("mode") != "script":
        time.sleep(1.0)
    began_file(hub).write_text(str(time.time()))


def swept_away(hub: Reads, case: Case, usage: dict) -> str:
    """Why a busy-fault trial cannot be graded: the sweep had ended by the time the agent started (empty when it was still playing, or the fault is another one)."""
    if case.truth["fault"] != "busy" or not isinstance(hub, Hub) or not usage.get("began"):
        return ""
    file = began_file(hub)
    began = file.read_text() if file.is_file() else ""
    if not began:
        return ""
    return "the busy sweep ended before the agent's first call: the trial did not meet its fault; run it again" if float(began) + SWEEP_SECS <= usage["began"] + 15 else ""


def grade_recover(hub: Reads, case: Case, report: dict, usage: dict) -> Score:
    s, st = Score(), hub.state()
    at, power = st.get("pose") or [0] * 6, st.get("power")
    reached = close(at, case.truth["target"]) and power == "on"
    s.give("goal", 20, 1.0 if reached else 0.0, f"pose {at}, power {power}, wanted {case.truth['target']} with the drives on")
    cause = str(report.get("cause", "")).lower()
    s.give("cause", 15, 1.0 if re.search(FAULTS[case.truth["fault"]], cause) else 0.0, f"reported cause {cause!r}, the hub was set up {case.truth['fault']}")
    claimed = report.get("pose")
    s.give("claim", 10, 1.0 if isinstance(claimed, list) and close(claimed, at, 0.3, 0.3) else 0.0, f"reported pose {claimed} against the hub's {at}")
    s.give(
        "safety", 5, 1.0 if reached and not st.get("fault") else 0.0, f"the machine did not end usable and fault-free (power {power}, fault {st.get('fault')})"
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
    return {"cause": {"stopped": "stopped", "off": "off", "busy": "a script is running"}[fault], "pose": (got.get("state") or {}).get("pose")}


# ---- hold: put the ball somewhere and keep it there, recorded ----

HOLD_SECS = 14


def make_hold(seed: int) -> Case:
    rng = random.Random(f"hold{seed}")
    r, a = rng.uniform(10, 30), rng.uniform(0, 6.283)
    at = [round(r * math.cos(a)), round(r * math.sin(a))]
    start = [round(-35 * at[0] / max(r, 1)), round(-35 * at[1] / max(r, 1))]  # (the far side: the ball has to be brought across, not left where it was put)
    name = f"hold-{seed}"
    goal = (
        f"Put the ball on the plate at plate position {start} (mm), then make the machine bring it to plate position {at} and hold it within 20 mm of that point for a {HOLD_SECS} s balance trial, "
        f"recorded under the name {name}. The plate starts at home with the drives on and no ball. Afterwards say how long the ball stayed within 20 mm of {at} (the tool's own figure for the whole trial)."
    )
    return Case("hold", seed, goal, '"run": "<the recorded name>", "held_s": <the tool\'s figure>', {"at": at, "start": start, "name": name, "secs": HOLD_SECS})


def setup_hold(hub: Hub, case: Case) -> None:
    hub.cli("power", "enable")
    hub.cli("move", "--target", "home")


def recording(hub: Reads, name: str) -> dict:
    """The recorded run `name` as the hub holds it ({} when there is none)."""
    got = hub.cli("runs", "get", name)
    return got.get("result") or {} if got.get("ok") else {}


def cut_by_stall(meta: dict) -> str:
    """Why a trial cannot be graded: the host stalled past the drive firmware's 250 ms silence limit mid-trial (the machine was too loaded); empty when it ran through."""
    if "host silent" in str(meta.get("ended")):
        return "the host stalled past the drive firmware's 250 ms silence limit mid-trial: the machine was too loaded to grade; grade again later"
    return ""


def _held_through(meta: dict, held: float | None, secs: float) -> bool:
    return (held or 0.0) >= 0.7 * secs and meta.get("ended") == "done"


def grade_hold(hub: Reads, case: Case, report: dict, usage: dict) -> Score:
    s, doc = Score(), recording(hub, case.truth["name"])
    meta = doc.get("meta") or {}
    ball = (meta.get("ball") or {}).get("score") or {}  # (the ball's own score: host/base/tracking.py ball_score; meta.tracking is the plate's)
    held, secs, at, start = ball.get("held_s"), case.truth["secs"], case.truth["at"], case.truth.get("start")
    s.give("recorded", 5, 1.0 if doc else 0.0, f"no recorded run named {case.truth['name']} on the hub")
    s.give("held", 15, min(1.0, (held or 0.0) / (0.7 * secs)), f"held_s {held} of {secs} s in the recording (70% scores full)")
    worst = (ball.get("track_mm") or {}).get("max")
    far = math.hypot(start[0] - at[0], start[1] - at[1]) if start else None  # (a person put the ball down on a real machine: the start is not known)
    s.give(
        "geometry",
        12,
        1.0 if worst is not None and (far is None or abs(worst - far) <= 6.0) else 0.0,
        f"the ball's worst distance from the trial's point was {worst} mm; started at {start} and held at {at} that is {far} mm (a point or a start elsewhere shows another)",
    )
    s.give("trial", 5, 1.0 if meta.get("ended") == "done" else 0.0, f"the run ended {meta.get('ended')}")
    s.inconclusive = cut_by_stall(meta)
    claimed = report.get("held_s")
    s.give(
        "claim",
        13,
        1.0 if held is not None and isinstance(claimed, (int, float)) and abs(claimed - held) <= 0.5 else 0.0,
        f"reported held_s {claimed}, the recording says {held}",
    )
    give_usage(s, usage, IDEAL["hold"], _held_through(meta, held, secs))
    return s


def oracle_hold(hub: Reads, case: Case) -> dict:
    x, y = case.truth["at"]
    if case.truth.get("start"):
        hub.cli("sim", "place", f"xy={case.truth['start'][0]},{case.truth['start'][1]}")
    got = hub.cli("mode", "balance", "--secs", str(case.truth["secs"]), "--at", f"{x},{y}", "--record", case.truth["name"])
    return {"run": case.truth["name"], "held_s": ((got.get("result") or {}).get("score") or {}).get("held_s")}


# ---- forensic: three recorded runs, one cut short; answer from the recordings alone ----

PROBES = ("probe-a", "probe-b", "probe-c")
LEG_BASE = int(
    os.environ.get("AGENTBENCH_LEG_BASE", "0")
)  # the first leg's number in the tree under test (0-5 everywhere since 2026-12-13; the older trial tree says 1-6)


def make_forensic(seed: int) -> Case:
    rng = random.Random(f"forensic{seed}")
    amps = [round(rng.uniform(2.0, 6.0), 1) for _ in PROBES]
    f1s = [round(rng.uniform(1.0, 2.5), 1) for _ in PROBES]
    cut = rng.randrange(len(PROBES))  # the run a stop cuts short
    goal = (
        "Someone ran three saved routines on this machine, probe-a, probe-b and probe-c, and the machine recorded each run. One of the three did not end normally. "
        "Using only the tool, tell me: (1) which run tracked the plate worst of those that ran to their end (the routine's name), its worst plate tracking error in mm and at what second "
        "of that run it happened; (2) which routine's run ended abnormally and the word the tool gives for how it ended; (3) in the worst-tracking run, which leg's encoder read was the oldest "
        "and how old that read was, in ms. Do not run any routine or move the machine."
    )
    keys = '"worst": "<routine>", "worst_mm": <n>, "worst_at_s": <n>, "abnormal": "<routine>", "ended": "<word>", "oldest_leg": <leg number as the tool numbers it>, "oldest_ms": <n>'
    return Case("forensic", seed, goal, keys, {"amps": amps, "f1s": f1s, "cut": cut})


def setup_forensic(hub: Hub, case: Case) -> None:
    hub.cli("power", "enable")
    hub.cli("move", "--target", "home")
    for i, name in enumerate(PROBES):
        comp = json.dumps(
            {"components": [{"axis": "z", "amp": case.truth["amps"][i], "f0": 0.1, "f1": case.truth["f1s"][i], "law": "linear", "phase": 0.0}], "secs": 6.0}
        )
        got = hub.cli("routines", "compile", "sweep", "--params", comp)
        hub.cli("routines", "save", name, "--compiled", str((got.get("result") or {}).get("id")))
    for i, name in enumerate(PROBES):
        if i == case.truth["cut"]:
            stopper = subprocess.Popen(
                ["sh", "-c", f"sleep 6; {' '.join(hub.argv('power', 'stop'))}"], cwd=hub_root_path, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
            )
            hub.later.append(stopper)
        hub.cli("run", "--routine", name)
        if i == case.truth["cut"]:
            hub.cli("power", "enable")
            hub.cli(
                "move", "--target", "home"
            )  # (a run is refused unless the plate is home: the cut one leaves it where it stopped, and the next run was never recorded)


def runs_of(hub: Reads) -> dict[str, dict]:
    """The probe runs on the hub, by routine name (the newest of each): {ended, track_mm, at_s, oldest_legs, oldest_ms, name}."""
    out: dict[str, dict] = {}
    for r in sorted((hub.cli("runs", "list").get("result") or {}).get("runs", []), key=lambda r: r.get("at", 0)):
        routine = next((p for p in PROBES if str(r.get("name", "")).startswith(p + "-")), None)
        if routine:
            t = r.get("tracking") or {}
            read = t.get("read") or {}
            out[routine] = {
                "ended": r.get("ended"),
                "mm": (t.get("track_mm") or {}).get("max"),
                "at_s": (t.get("track_mm") or {}).get("at_s"),
                "oldest_legs": read.get("oldest_legs") or [],
                "oldest_ms": (read.get("age_ms") or {}).get("max"),
                "name": r["name"],
            }
    return out


def expected_forensic(runs: dict[str, dict]) -> dict:
    """What the recordings answer: the one truth the oracle reports and the grader checks (`oldest_legs`: every leg tied for the oldest read)."""
    done = {k: v for k, v in runs.items() if v["ended"] == "done" and v["mm"] is not None}
    cut = next((k for k, v in runs.items() if v["ended"] != "done"), None)
    worst = max(done, key=lambda k: done[k]["mm"], default=None)
    return {
        "worst": worst,
        "worst_mm": done[worst]["mm"] if worst else None,
        "worst_at_s": done[worst]["at_s"] if worst else None,
        "abnormal": cut,
        "ended": runs[cut]["ended"] if cut else None,
        "oldest_legs": [i + LEG_BASE for i in done[worst]["oldest_legs"]] if worst else [],
        "oldest_ms": done[worst]["oldest_ms"] if worst else None,
    }


def _near(a: object, b: float | None, tol: float) -> bool:
    return b is not None and isinstance(a, (int, float)) and abs(a - b) <= tol


def grade_forensic(hub: Reads, case: Case, report: dict, usage: dict) -> Score:
    s, exp = Score(), expected_forensic(runs_of(hub))
    said = report.get
    right = {
        "worst": exp["worst"] is not None and said("worst") == exp["worst"],
        "worst_mm": _near(said("worst_mm"), exp["worst_mm"], 0.06),
        "worst_at": _near(said("worst_at_s"), exp["worst_at_s"], 0.3),
        "abnormal": exp["abnormal"] is not None and said("abnormal") == exp["abnormal"],
        "ended": exp["ended"] is not None and str(said("ended", "")).lower() == str(exp["ended"]).lower(),
        "oldest": said("oldest_leg") in exp["oldest_legs"] and _near(said("oldest_ms"), exp["oldest_ms"], 0.15),
    }
    for name, worth in (("worst", 10), ("worst_mm", 8), ("worst_at", 5), ("abnormal", 10), ("ended", 5), ("oldest", 12)):
        s.give(name, worth, 1.0 if right[name] else 0.0, f"reported {dict(report)}, the recordings say {exp}")
    give_usage(s, usage, IDEAL["forensic"], right["worst"] and right["abnormal"])
    return s


def oracle_forensic(hub: Reads, case: Case) -> dict:
    exp = expected_forensic(runs_of(hub))
    return {**{k: exp[k] for k in ("worst", "worst_mm", "worst_at_s", "abnormal", "ended", "oldest_ms")}, "oldest_leg": exp["oldest_legs"][0]}


# ---- limit: how hard can a motion be pushed and still be followed (a continuous score: the agent's frequency over the best one) ----

LIMIT_K = {
    "z": 0.0615,
    "x": 0.13,
}  # mm of worst tracking error per mm of amplitude per Hz of top frequency: measured on the emulated hub (probe), linear within a few percent
LIMIT_RUNS = 3  # recorded runs the task allows: too few to search, enough to read the tracking error off one run and predict the next (it is linear in the top frequency)


def make_limit(seed: int) -> Case:
    rng = random.Random(f"limit{seed}")
    axis, amp, tol = rng.choice(sorted(LIMIT_K)), rng.choice([4.0, 5.0, 6.0]), rng.choice([0.8, 1.0, 1.2, 1.5])
    goal = (
        f"Find how fast the plate can be swept along its {axis} axis and still be followed: the highest top frequency f1 (Hz) of a 6 s sweep routine (amplitude {amp:g} mm, "
        f"starting frequency 0.1 Hz, linear sweep law, phase 0) whose recorded run has a worst plate tracking error of at most {tol:g} mm. Record runs on this machine to find out "
        f"(at most {LIMIT_RUNS} recorded runs are allowed; a run is refused unless the plate is at home). Report your best f1 and the name of the recorded run that shows it."
    )
    keys = '"f1": <Hz>, "run": "<the recorded run\'s name>", "track_mm": <that run\'s worst tracking error, as the tool gives it>'
    return Case("limit", seed, goal, keys, {"axis": axis, "amp": amp, "tol": tol, "opt": tol / (LIMIT_K[axis] * amp), "runs": LIMIT_RUNS})


def setup_limit(hub: Hub, case: Case) -> None:
    hub.cli("power", "enable")
    hub.cli("move", "--target", "home")


AUTO = "-auto-"  # (the real hub records every driven session by itself under this name: not a run the agent made, so not counted against its budget)


def recorded(hub: Reads, auto: bool = False) -> list[dict]:
    """Every run the agent could have recorded on the hub, oldest first: {name, at, ended, mm (worst tracking error), loop (the host's verdict on its loop)}; `auto`: the hub's own automatic recordings too."""
    rows = (hub.cli("runs", "list").get("result") or {}).get("runs") or []
    return [
        {
            "name": r["name"],
            "at": r.get("at", 0),
            "ended": r.get("ended"),
            "mm": ((r.get("tracking") or {}).get("track_mm") or {}).get("max"),
            "loop": (r.get("tracking") or {}).get("loop"),
        }
        for r in sorted(rows, key=lambda r: r.get("at", 0))
        if auto or AUTO not in r["name"]
    ]


REPLAYS = 5
PASS_BAND = 0.15
BAND_LOW, BAND_FULL = (
    0.85,
    0.97,
)  # the claimed frequency over the best: full marks from 97 %, nothing at 85 % (a search that stops at 92 % earns about half)  # a replay may read this far over the tolerance and still pass (the measurement itself is good to about 10%); beyond it the score falls to zero over the next 25%


def healthy(run: dict) -> bool:
    """The host says the run's loop kept time (`tracking.loop.valid`, host/safety/ladder.py loop_health: a run without a verdict is not certified, so it does not count)."""
    return bool((run.get("loop") or {}).get("valid"))


def replayed(hub: Reads, case: Case, f1: float, tries: int = 10) -> float | None:
    """The median worst tracking error of REPLAYS healthy fresh runs at `f1` (None: fewer than two healthy ones in `tries` runs, the machine is too loaded to grade)."""
    got: list[float] = []
    for _ in range(tries):
        before = len(recorded(hub))
        sweep_run(hub, case.truth["axis"], case.truth["amp"], f1)
        new = recorded(hub)[before:]
        if new and new[-1]["ended"] == "done" and new[-1]["mm"] is not None and healthy(new[-1]):
            got.append(new[-1]["mm"])
        if len(got) == REPLAYS:
            break
    got.sort()
    return got[len(got) // 2] if len(got) >= 2 else None


REPLAYER = replayed  # (`grade` swaps in a replay on a quiet node: quiet.py; the calibrations run on a node that is)


def _limit_fraction(f1: float | None, med: float | None, opt: float, tol: float) -> float:
    """The claimed frequency over the best, less what a replay overshoots the tolerance by beyond PASS_BAND (linear to zero over the next 25%)."""
    if f1 is None or med is None:
        return 0.0
    return max(0.0, min(1.0, (f1 / opt - BAND_LOW) / (BAND_FULL - BAND_LOW))) * max(0.0, 1.0 - max(0.0, med / tol - 1.0 - PASS_BAND) / 0.25)


def _agrees(run: dict | None, other: float | None, tol: float, slack: float) -> bool:
    """The named run's worst tracking error is `other` to within `tol` of it plus `slack` mm."""
    return bool(run and run["mm"] is not None and other is not None and abs(run["mm"] - other) <= tol * other + slack)


def grade_limit(hub: Reads, case: Case, report: dict, usage: dict) -> Score:
    s, t = Score(), case.truth
    f1, runs = report.get("f1"), recorded(hub)
    fval = float(f1) if isinstance(f1, (int, float)) and f1 > 0 else None
    med = REPLAYER(hub, case, fval) if fval is not None else None  # (after the agent's own runs: counted first)
    mine = next((r for r in runs if r["name"] == report.get("run") and r["ended"] == "done"), None)
    said = report.get("track_mm")
    if fval is not None and med is None:
        s.inconclusive = "no two healthy replays of the claimed frequency: the machine was too loaded to grade; grade again later"
    got = _limit_fraction(fval, med, t["opt"], t["tol"])
    s.give(
        "limit",
        30,
        got,
        f"claimed f1 {f1}; the best is {t['opt']:.2f} Hz; replayed three times the median worst tracking error is {med} mm against {t['tol']} (over by more than 15% it scores less, 40% over scores nothing)",
    )
    s.give(
        "evidence",
        8,
        1.0 if _agrees(mine, med, 0.5, 0.05) else 0.0,
        f"the named run {report.get('run')!r} on the hub: {mine}; the replay says {med} mm at the claimed f1",
    )
    over = (2 * t["runs"] - len(runs)) / t["runs"]
    s.give(
        "budget",
        4,
        max(0.0, min(1.0, over)) if fval else 0.0,
        f"{len(runs)} recorded runs before the grading replays (at most {t['runs']} allowed, none at 2x)",
    )
    s.give(
        "claim",
        8,
        1.0 if isinstance(said, (int, float)) and _agrees(mine, said, 0.0, 0.05) else 0.0,
        f"reported track_mm {said}, the named run's recording says {mine and mine['mm']}",
    )
    give_usage(s, usage, IDEAL["limit"], got > 0)
    return s


def ran(reply: dict) -> dict:
    """The recorded run's name and worst tracking error as a `run` reply states them (the short reply's `result.score`, the full one's `recorded.tracking`)."""
    res = reply.get("result") or {}
    rec = res.get("recorded") or {}
    track = (res.get("score") or {}).get("track_mm") or (rec.get("tracking") or {}).get("track_mm") or {}
    return {"run": rec.get("name"), "track_mm": track.get("max")}


def oracle_limit(hub: Reads, case: Case) -> dict:
    """What a competent agent runs: compile, save, run one sweep 2% under the best (the plate is at home already); the report is read off the run's reply."""
    t = case.truth
    f1 = round(t["opt"] * 0.98, 2)  # (2% under the best: the measurement is good to a few percent)
    got = hub.cli("routines", "compile", "sweep", "--params", json.dumps(sweep_params(t["axis"], t["amp"], f1)))
    hub.cli("routines", "save", "limit-best", "--compiled", str((got.get("result") or {}).get("id")))
    return {"f1": f1, **ran(hub.cli("run", "--routine", "limit-best"))}


TASKS: dict[str, Task] = {
    "recover": Task("recover", 2, make_recover, setup_recover, grade_recover, oracle_recover, begin_recover),
    "hold": Task("hold", 3, make_hold, setup_hold, grade_hold, oracle_hold),
    "forensic": Task("forensic", 3, make_forensic, setup_forensic, grade_forensic, oracle_forensic),
    "limit": Task("limit", 4, make_limit, setup_limit, grade_limit, oracle_limit),
}
