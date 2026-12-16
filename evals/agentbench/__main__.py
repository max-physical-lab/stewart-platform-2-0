"""`prepare`: start a hub for a seeded case and print the agent's prompt; `grade`: read the hub and the agent's report; `calibrate`: oracle (must be 100) and null (must be 0).

uv run python -m evals.agentbench prepare recover --seed 3 --port 8801     (prints {prompt, truth}; leaves the hub running until `stop`)
uv run python -m evals.agentbench grade recover --seed 3 --port 8801 --report FILE --usage calls=9,failed=1,bytes=20000
uv run python -m evals.agentbench calibrate recover --seed 3 --port 8801
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import sys
from pathlib import Path

from .archive import catalog, keep
from .hub import ROOT, Hub
from . import tasks as tasks_mod
from . import real, tour
from .quiet import replay_on_quiet_node, replay_tour_on_quiet_node
from .registry import TASKS
from .tasks import Case, Task, replayed
from .usage import measure


def _usage(text: str) -> dict:
    """`calls=9,failed=1,bytes=20000`, or the path of the agent's transcript (measured: evals/agentbench/usage.py)."""
    if text and Path(text).is_file():
        return measure(text)
    return {k: int(v) for k, v in (kv.split("=") for kv in text.split(",") if kv)} if text else {}


def _report(path: str | None) -> dict:
    try:
        return json.loads(open(path).read()) if path else {}
    except (OSError, ValueError):
        return {}


def calibrate(task: Task, case: Case, port: int, scale: float, ns_name: str = "") -> int:
    """The oracle's score (must be 100) and the null agent's (must be 0), each on its own fresh hub; one short last line says both and the load."""
    out = {}
    load = [os.getloadavg()[0]]
    for who in ("oracle", "null"):
        with Hub(port, scale, case.hub_args) as hub:
            task.setup(hub, case)
            if task.begin:
                task.begin(hub, case)
            hub.used.update(
                calls=0, failed=0, bytes=0
            )  # (setup is the harness's: only the oracle's own calls are the task's ideal)
            hub.agent = True
            report = task.oracle(hub, case) if who == "oracle" else {}
            hub.agent = False
            spent = {**hub.used} if who == "oracle" else {}
            out[who] = task.grade(hub, case, report, spent).as_dict()
            out[who]["spent"] = spent
            out[who]["kept"] = keep(
                hub.state_dir, f"{ns_name}-{who}"
            )  # (the hub's logs and runs are deleted at exit: kept, an unmeasurable trial's are the evidence)
            catalog(out[who]["kept"], case, who, "emu", out[who], purpose="calibrate")
    load.append(os.getloadavg()[0])
    brief = {
        w: {
            "total": r["total"],
            "earned": r["earned"],
            "lost": [(x["component"], x["lost"], x["evidence"][:160]) for x in r["losses"]],
            "inconclusive": r["inconclusive"],
            "kept": r.get("kept", ""),
            "spent": r["spent"],
        }
        for w, r in out.items()
    }
    print(
        "CAL " + json.dumps({"load1": [round(x, 1) for x in load], **brief})
    )  # (one short last line: a job's output keeps only its tail)
    if any(r["inconclusive"] for r in out.values()):
        return 3  # (the machine was too loaded to measure: take it again, it is not a score)
    return 0 if out["oracle"]["total"] >= 95 and out["null"]["total"] <= 5 else 1


def _quiet_replays(task: str, seed: int) -> None:
    """Grade the replaying tasks' measurements on a quiet node, not on this hub."""
    if task == "limit":
        tasks_mod.REPLAYER = lambda hub, case, f1: replay_on_quiet_node(hub, case, f1, seed)
    if task == "tour":
        tour.REPLAYER = lambda hub, points: replay_tour_on_quiet_node(hub, points, seed)


def attached(ns: argparse.Namespace, task: Task) -> int:
    """The REAL track: the same commands against a hub that is already running (real.py); inside the bench owner's window only."""
    if ns.task not in real.TASKS_REAL:
        raise SystemExit(f"{ns.task}: not a REAL task (hold, tour, recover)")
    args = {k: v for k, v in (("k", ns.k), ("tol", ns.tol), ("hold", ns.hold)) if v is not None}
    if ns.cmd == "kcal":
        print("KCAL " + json.dumps(real.kcal(real.RealHub(ns.hub, ns.hold).start())))
    elif ns.cmd == "calibrate":
        print("CAL " + json.dumps(real.calibrate(task, ns.seed, ns.hub, args)))
    elif ns.cmd == "start":
        print(real.start(ns.task, ns.hub, args))
    elif ns.cmd == "prepare":
        case, prompt = real.prepare(ns.task, ns.seed, ns.hub, args)
        print(json.dumps({"prompt": prompt, "truth": case.truth}))
        sys.stdout.flush()
        os._exit(0)  # (a background command setup left running stays up for the agent)
    else:
        out, kept = real.grade(
            task,
            ns.seed,
            _report(ns.report),
            _usage(ns.usage),
            ns.usage if Path(ns.usage).is_file() else "",
            ns.report or "",
        )
        print(json.dumps({**out, "kept": kept}, indent=1))
        return 3 if out["inconclusive"] else 0
    return 0


def parse(argv: list[str] | None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(prog="evals.agentbench")
    ap.add_argument("cmd", choices=["prepare", "start", "grade", "calibrate", "replay", "kcal"])
    ap.add_argument("task", choices=sorted(TASKS))
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--port", type=int, default=8801)
    ap.add_argument("--scale", type=float, default=0.5)
    ap.add_argument("--f1", type=float)
    ap.add_argument("--points", help="replay tour: the points table, JSON")
    ap.add_argument(
        "--hub",
        default="emu",
        help="emu: start a hub of its own; real (or any URL): attach to the one running, never start or stop it (inside the bench owner's window)",
    )
    ap.add_argument(
        "--hold",
        help="real: the bench owner's hold id (`jobdesk real --id`): every command, the agent's too, runs with SP2_HOLD=<id>",
    )
    ap.add_argument("--k", type=float, help="real tour: this machine's tracking error per mm/s of peak speed (`kcal`)")
    ap.add_argument("--tol", type=float, help="real tour: the tolerance, mm")
    ap.add_argument("--local-replay", action="store_true", help="grade: replay on this hub, not on a quiet node")
    ap.add_argument("--report")
    ap.add_argument("--usage", default="")
    return ap.parse_args(argv)


def emu_replay(ns: argparse.Namespace, task: Task, case: Case) -> int:
    with Hub(ns.port, ns.scale, case.hub_args) as hub:
        task.setup(hub, case)
        load = os.getloadavg()[0]
        median = tour.replayed_tour(hub, json.loads(ns.points)) if ns.task == "tour" else replayed(hub, case, ns.f1)
        print("REPLAY " + json.dumps({"median": median, "load1": [round(load, 1), round(os.getloadavg()[0], 1)]}))
        catalog(
            keep(hub.state_dir, f"{ns.task}-s{ns.seed}-replay"),
            case,
            "replay",
            "emu",
            {"total": median},
            purpose="replay",
        )
    return 0


def emu_prepare(ns: argparse.Namespace, task: Task, case: Case, pidfile: Path) -> None:
    hub = Hub(ns.port, ns.scale, case.hub_args).start()
    task.setup(hub, case)
    pidfile.write_text(json.dumps({"pid": hub.proc.pid if hub.proc else None, "state_dir": str(hub.state_dir)}))
    print(json.dumps({"prompt": case.prompt(hub, str(ROOT)), "truth": case.truth}))
    sys.stdout.flush()
    os._exit(0)  # the hub stays up for the agent; `grade` reads it and then stops it


def emu_grade(ns: argparse.Namespace, task: Task, case: Case, pidfile: Path) -> int:
    hub = Hub(ns.port, ns.scale)
    saved = json.loads(pidfile.read_text())
    out = task.grade(hub, case, _report(ns.report), _usage(ns.usage)).as_dict()
    out["kept"] = keep(Path(saved.get("state_dir", "")), f"{ns.task}-s{ns.seed}-{ns.port}")
    catalog(out["kept"], case, "agent", "emu", out, ns.usage if Path(ns.usage).is_file() else "", ns.report or "")
    print(json.dumps(out, indent=1))
    if out["inconclusive"]:
        return 3  # (the hub stays up with its recordings: grade it again when the machine is quiet)
    if saved.get("pid"):
        try:
            os.killpg(saved["pid"], signal.SIGTERM)
        except ProcessLookupError:
            pass
    shutil.rmtree(saved.get("state_dir", ""), ignore_errors=True)
    pidfile.unlink(missing_ok=True)
    return 0


def main(argv: list[str] | None = None) -> int:
    ns = parse(argv)
    task = TASKS[ns.task]
    if ns.hub != "emu" or ns.cmd == "kcal":
        return attached(ns, task)
    case = task.make(ns.seed)
    pidfile = Path(f"/tmp/sp2bench-{ns.port}.json")
    if ns.cmd == "calibrate":
        return calibrate(task, case, ns.port, ns.scale, ns.task)
    if ns.cmd == "replay":
        return emu_replay(ns, task, case)
    if ns.cmd == "grade" and not ns.local_replay:
        _quiet_replays(ns.task, ns.seed)
    if ns.cmd == "prepare":
        emu_prepare(ns, task, case, pidfile)
    if ns.cmd == "start":
        if task.begin:
            task.begin(Hub(ns.port, ns.scale), case)
        return 0
    return emu_grade(ns, task, case, pidfile)


if __name__ == "__main__":
    raise SystemExit(main())
