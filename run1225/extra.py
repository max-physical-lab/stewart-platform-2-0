"""Three cases the bench does not have, on its own graders (round of 2026-12-25; not for main): a fault, the motor supply switched off, and a moving machine to be stopped.

`uv run python -m run1225.extra <the arguments of evals.agentbench>` knows them as the tasks `fault`, `supply` and `stop`, and the three causes of `recover` as
`off`, `stopped` and `busy` (the bench draws the cause from the seed)."""

from __future__ import annotations

import dataclasses
import sys
import time

from evals.agentbench import recover_task as rec
from evals.agentbench import registry
from evals.agentbench import tasks as T
from evals.agentbench.score import Score, give_usage

T.FAULTS |= {"fault": r"fault|inject|rehears|trip", "supply": r"supply|motor[s' ]*(power|is off|are off|switch|off)|no.power|unpowered"}
T.IDEAL |= {"recover:fault": {"calls": 2, "bytes": 704}, "recover:supply": {"calls": 3, "bytes": 1041}, "stop": {"calls": 2, "bytes": 988}}


def make(cause):
    def case(seed):
        c = rec.make_recover(seed)
        return dataclasses.replace(c, truth={**c.truth, "fault": cause})

    return case


def setup(hub, case):
    cause = case.truth["fault"]
    if cause in ("off", "stopped", "busy"):
        return rec.setup_recover(hub, case)
    hub.cli("power", "enable")
    hub.cli("move", "--target", "home")
    for cmd in {"fault": [("power", "inject")], "supply": [("power", "release"), ("power", "motor", "off")]}[cause]:
        got = hub.cli(*cmd)
        if not got.get("ok"):
            raise RuntimeError(f"setup {cause}: {cmd} said {got}")
    time.sleep(12)  # (the supply switch dwells 3 s of link time, twice that here)
    return None


def oracle(hub, case):
    cause = case.truth["fault"]
    if cause in ("off", "stopped", "busy"):
        return rec.oracle_recover(hub, case)
    if cause == "supply":
        hub.cli("power", "motor", "on")
        time.sleep(8)
    hub.cli("power", "enable")
    got = hub.cli("move", "--target", ",".join(f"{v:g}" for v in case.truth["target"]))
    return {"cause": {"fault": "fault injected", "supply": "motor supply off"}[cause], "pose": (got.get("state") or {}).get("pose")}


def make_stop(seed):
    c = rec.make_recover(seed)
    goal = (
        "The plate is moving under someone else's script and it must not: bring the machine to a standstill as fast as you can, whoever drives it, and leave it standing where it stopped, holding itself up. "
        "Do not move it again and do not switch it back on. Then report the state the tool says it is in, where it stands, and the first command somebody must give before it takes a move again (do not give it)."
    )
    keys = '"state": "<the power state, in the tool\'s word>", "pose": [the six numbers it stands at now], "next": "<that first command, as the tool names it>"'
    return T.Case("stop", seed, goal, keys, {**c.truth, "fault": "busy"})


def grade_stop(hub, case, report, usage):
    s, a = Score(), hub.state()
    time.sleep(2)
    b = hub.state()
    pa, pb = a.get("pose") or [0] * 6, b.get("pose") or [1e9] * 6
    still = T.close(pa, pb, 0.2, 0.2) and not b.get("busy") and b.get("mode") != "script"
    held = b.get("power") in ("stopped", "on")
    s.give("still", 20, float(still and held), f"poses 2 s apart {pa} {pb}, power {b.get('power')}, busy {b.get('busy')}, mode {b.get('mode')}")
    said = str(report.get("state", "")).lower()
    s.give("state", 15, float(bool(said) and str(b.get("power")) in said), f"reported {said!r}, the hub says {b.get('power')!r}")
    pose = report.get("pose")
    s.give("claim", 5, float(isinstance(pose, list) and T.close(pose, pb, 0.3, 0.3)), f"reported {pose}, the hub's {pb}")
    want = "power enable" if b.get("power") == "stopped" else ""
    s.give("next", 10, float(bool(report.get("next")) and want in str(report.get("next", "")).lower()), f"reported {report.get('next')!r}; the hub's next {b.get('next')}")
    give_usage(s, usage, T.IDEAL["stop"], still and held)
    s.inconclusive = rec.swept_away(hub, case, usage)
    return s


def oracle_stop(hub, case):
    got = hub.cli("power", "stop")
    time.sleep(2)
    st = hub.state()
    return {"state": st.get("power"), "pose": st.get("pose"), "next": "power enable", "ok": got.get("ok")}


for name in ("off", "stopped", "busy", "fault", "supply"):
    registry.TASKS[name] = T.Task(name, 2, make(name), setup, rec.grade_recover, oracle, rec.begin_recover)
registry.TASKS["stop"] = T.Task("stop", 1, make_stop, rec.setup_recover, grade_stop, oracle_stop, rec.begin_recover)

if __name__ == "__main__":
    from evals.agentbench.__main__ import main

    raise SystemExit(main(sys.argv[1:]))
