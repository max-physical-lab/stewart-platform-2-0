"""Every trial's record is kept (user rule 12-14: no machine run is wasted): the hub's state directory, the agent's transcript and report, one index line per trial."""

from __future__ import annotations

import dataclasses
import gzip
import hashlib
import json
import os
import shutil
import subprocess
import time
from pathlib import Path

from hw.ballsample import resolve

from .hub import ROOT, Reads
from .score import axes
from .tasks import PREAMBLE, PREAMBLE_REAL, Case

LAUNCHER = "subagent"
KEPT = Path(
    os.environ.get("AGENTBENCH_KEPT") or Path.home() / "sp2-state" / "agentbench"
)  # every trial's record stays here (user rule 12-14: no machine run is wasted)


def keep(state_dir: Path, name: str) -> str:
    """A copy of the hub's state directory (hub.log, runs, link logs) that outlives it; its path."""
    dest = KEPT / f"{name}-{int(time.time())}"
    try:
        shutil.copytree(state_dir, dest)
    except OSError as e:
        return f"not kept: {e}"
    return str(dest)


def keep_runs(hub: Reads, names: list[str], name: str) -> str:
    """A real hub's own files stay on its host (`~/sp2-state/board/NAME/`); here the recordings the trial made, as the hub's `runs get` documents; the path."""
    dest = KEPT / f"{name}-{int(time.time())}"
    (dest / "runs").mkdir(parents=True, exist_ok=True)
    for n in names:
        (dest / "runs" / f"{n}.json").write_text(json.dumps(hub.cli("runs", "get", n)))
    return str(dest)


def _git(tree: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(tree), *args], capture_output=True, text=True).stdout.strip()


def commit_of(tree: Path) -> str:
    """The tree's short commit, `+dirty` when it differs from it."""
    return (_git(tree, "rev-parse", "--short", "HEAD") or "unknown") + (
        "+dirty" if _git(tree, "status", "--porcelain", "--untracked-files=no") else ""
    )


def _sha(path: Path) -> str | None:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16] if path.is_file() else None


def ball_params(spec: object) -> dict | None:
    """The drawn parameters of an `unknown` case's ball (`rand:<seed>`), not just its id."""
    if not isinstance(spec, str):
        return None
    try:
        return dataclasses.asdict(resolve(spec))
    except (ValueError, KeyError, ImportError):  # (an unreadable spec stays an id)
        return None


def catalog(
    dest: str,
    case: Case,
    who: str,
    machine: str,
    out: dict,
    transcript: str = "",
    report: str = "",
    purpose: str = "grade",
) -> None:
    """Index the kept record (one line in KEPT/index.jsonl, the full row in a meta file inside the record) by commit, task, seed, ball, machine kind, who ran (agent, oracle, null), the launcher, the brief's version and why (grade, calibrate, replay)."""
    where = Path(dest)
    if not where.is_dir():
        return
    row = {
        "at": int(time.time()),
        "owner": (os.environ.get("CLAUDE_CODE_SESSION_ID") or "")[:8],
        "purpose": purpose,
        "commit": commit_of(ROOT),
        "firmware": None,  # (an emulator has none; a real board's is not read here yet)
        "task": case.task,
        "seed": case.seed,
        "ball": case.truth.get("ball"),
        "ball_on_plate": case.truth.get(
            "ball_before"
        ),  # (a REAL trial: did a ball rest on the plate when it began; None: not looked at)
        "machine": machine,
        "who": who,
        "launcher": LAUNCHER,  # (a controlled variable: every trial's cold agent is a Haiku subagent of a Claude session, started with the brief `Case.prompt` makes; a different launcher is a different row)
        "prompt_sha": hashlib.sha256((PREAMBLE + PREAMBLE_REAL).encode()).hexdigest()[:12],
        "total": out.get("total"),
        "inconclusive": out.get("inconclusive"),
        "axes": axes(out["total"], out.get("usage") or {}, out.get("earned"))
        if out.get("usage") and out.get("total") is not None
        else None,
        "path": str(where),
    }
    for src, name in ((transcript, "transcript.jsonl"), (report, "report.json")):
        if src and Path(src).is_file():
            shutil.copy(src, where / name)
            row[name.split(".")[0]] = str(where / name)
    for big in where.glob("link.jsonl.raw.*"):  # (the biggest file of a copy, text: about a tenth once zipped)
        with big.open("rb") as f, gzip.open(f"{big}.gz", "wb") as g:
            shutil.copyfileobj(f, g)
        big.unlink()
    meta = {
        **row,
        "calibration_sha": _sha(
            where / "calibration.json"
        ),  # (an emulator hub has no calibration file of its own: null)
        "rig_sha": _sha(ROOT / "web" / "assets" / "rig.json"),
        "delivery_sha": _sha(ROOT / "web" / "assets" / "delivery.json"),
        "hub_flags": list(case.hub_args),
        "ball_params": ball_params(case.truth.get("ball")),
    }
    (where / "meta.json").write_text(json.dumps(meta, indent=1))
    with (KEPT / "index.jsonl").open("a") as f:
        f.write(json.dumps(row) + "\n")
