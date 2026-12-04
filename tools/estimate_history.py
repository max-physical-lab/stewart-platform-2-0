"""The run history behind the time estimates (tools/estimate.py): one JSON record per finished command.

Where: `<main checkout>/design/out/estimates/` (SP2_ESTIMATE_DIR overrides). The main checkout is the parent of the git common
dir, so a run in a `.claude/worktrees/*` tree or in felix's `/tmp/sp2-run-*` worktree (tools/felix-run.sh) writes to the same
place, and the history outlives the worktree it ran in.
  runs/<name>.json        this Mac's own runs; only this Mac writes here
  mirror/<peer>/runs/     the other Mac's runs, copied over ssh by `pull` (read-only here)

Identity: a record's file name is its identity. A stage record is `stage-<job>-<n>-<started ms>` and a direct one is
`<machine>-<pid>-<ns>`, so a backfill or a pull that meets the same run again rewrites the same file: nothing counts twice.
Each run is written by the machine that ran it, so oscar's copy of felix's runs (and the reverse) is never a second record.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from functools import lru_cache
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOLS.parent))  # the repo's core package: core.paths reads the endpoint table (deploy/endpoints.json)
from core import durable, paths  # (after the path above, as tools/stages.py does)

PEERS = {"oscar": "felix", "felix": "oscar"}  # this Mac -> the other Mac (its addresses: deploy/endpoints.json `hosts`, read by core.paths)
MIRROR_TTL_S = 900  # at most one pull per this many seconds (a stale mirror only makes an estimate older, never wrong)


@lru_cache(maxsize=1)
def root() -> Path:
    """The main checkout: the parent of the git common dir (the same for the main tree and every worktree of it)."""
    here = TOOLS.parent
    r = subprocess.run(["git", "-C", str(here), "rev-parse", "--path-format=absolute", "--git-common-dir"], capture_output=True, text=True)
    return Path(r.stdout.strip()).parent if r.returncode == 0 and r.stdout.strip() else here


def hist_dir() -> Path:
    return Path(os.environ.get("SP2_ESTIMATE_DIR") or root() / "design" / "out" / "estimates")


@lru_cache(maxsize=1)
def machine() -> str:
    """oscar or felix (tools/plat.sh plat_machine, which honours SP2_PLAT_MACHINE); 'unknown' elsewhere."""
    r = subprocess.run(["sh", "-c", '. "$1" && plat_machine', "sh", str(TOOLS / "plat.sh")], capture_output=True, text=True, timeout=10)
    return r.stdout.strip() or "unknown"


def _write(d: Path, name: str, rec: dict) -> None:
    d.mkdir(parents=True, exist_ok=True)
    # atomic: never half a record (core.durable); no F_FULLFSYNC: a record lost to a power cut costs one run of history
    durable.replace_file(d / f"{name}.json", json.dumps(rec, sort_keys=True).encode(), fullsync=False)


def record(cmd: str, started: float, elapsed_s: float, rc: int, lane: str | None = None, name: str | None = None) -> None:
    """Write one finished command (a direct record: a cal verb, a pytest session). `name` makes it idempotent when given.
    Not while a test is running: the suite runs stages and lanes on purpose, and their runs are not this Mac's history.
    PYTEST_CURRENT_TEST is set in every child of a test; the session's own record is written after the last test, without it."""
    if os.environ.get("PYTEST_CURRENT_TEST") and not os.environ.get("SP2_ESTIMATE_IN_TESTS"):  # (the unit tests opt in)
        return
    mach = machine()
    d = hist_dir() / "runs"
    stem = name or f"{mach}-{os.getpid()}-{time.time_ns()}"
    if name and (d / f"{name}.json").exists():
        return  # the same run again (a backfill, a pull): its identity is already on disk
    _write(d, stem, {"machine": mach, "cmd": cmd, "started": started, "elapsed_s": round(elapsed_s, 2), "rc": rc, "lane": lane or None})


def record_stage(job: str, s: dict, lane: str | None) -> None:
    """A stage that finished (tools/stages.py run_stages calls this once per stage, with its rc and elapsed_s set)."""
    if "rc" not in s or "elapsed_s" not in s or "started" not in s:
        return  # (a stage with no end is not a run)
    slug = re.sub(r"[^A-Za-z0-9]+", "-", job).strip("-")
    name = f"stage-{slug}-{s['n']}-{int(float(s['started']) * 1000)}"
    try:
        record(s["cmd"], float(s["started"]), float(s["elapsed_s"]), int(s["rc"]), lane, name=name)
    except OSError:
        pass  # a full disk costs this run's history, never the pipeline (tools/stages.py calls this per stage)


def _read_dir(d: Path, mach: str | None) -> list[dict]:
    out: list[dict] = []
    for f in sorted(d.glob("*.json")):
        try:
            r = json.loads(f.read_text())
        except (OSError, ValueError):
            continue  # (a torn or foreign file is skipped, never counted)
        if isinstance(r, dict) and isinstance(r.get("cmd"), str) and isinstance(r.get("elapsed_s"), (int, float)):
            r.setdefault("machine", mach or "unknown")
            out.append(r)
    return out


def load() -> list[dict]:
    """Every record this Mac has: its own runs and each peer's mirror."""
    runs = _read_dir(hist_dir() / "runs", None)
    mirror = hist_dir() / "mirror"
    for peer in sorted(mirror.glob("*")) if mirror.is_dir() else ():
        runs += _read_dir(peer / "runs", peer.name)
    return runs


def backfill() -> int:
    """Turn the stage records already on disk (design/out/stages/jobs/*/status.json) into run records. Idempotent: returns how many
    records were written now (0 on a second call)."""
    jobs = root() / "design" / "out" / "stages" / "jobs"
    before = len(list((hist_dir() / "runs").glob("*.json"))) if (hist_dir() / "runs").is_dir() else 0
    for f in sorted(jobs.glob("*/status.json")) if jobs.is_dir() else []:
        try:
            d = json.loads(f.read_text())
        except (OSError, ValueError):
            continue
        for s in d.get("stages", []):
            if isinstance(s, dict):
                record_stage(str(d.get("name", f.parent.name)), s, d.get("lane"))
    return len(list((hist_dir() / "runs").glob("*.json"))) - before


def pull() -> str:
    """Copy the peer's records into mirror/<peer>/runs. The peer backfills its own history first (it writes only its own runs).
    Returns a one-word verdict for the log; never raises (an unreachable peer is the normal case: asleep)."""
    me = machine()
    if me not in PEERS:
        return "no-peer"
    peer = PEERS[me]
    try:
        target = paths.endpoints()["hosts"][peer]["ssh"]
    except (KeyError, OSError, ValueError):
        return "misconfigured"
    rel = os.path.relpath(root(), Path.home())
    if rel.startswith(".."):
        return "not-under-home"
    stamp = hist_dir() / "mirror" / peer / ".pulled"
    if stamp.exists() and time.time() - stamp.stat().st_mtime < MIRROR_TTL_S:
        return "fresh"
    stamp.parent.mkdir(parents=True, exist_ok=True)
    stamp.touch()  # (before the ssh: a second caller in the TTL does nothing)
    # the peer backfills its own history, then sends its runs; no runs yet is an empty archive, not a failure
    remote = f"cd ~/{rel} && (uv run python tools/estimate.py backfill >/dev/null 2>&1; mkdir -p design/out/estimates/runs && tar -cf - -C design/out/estimates runs)"
    try:
        r = subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=4", target, remote], capture_output=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return "unreachable"
    if r.returncode != 0 or not r.stdout:
        return "unreachable"
    dest = hist_dir() / "mirror" / peer
    subprocess.run(["tar", "-xf", "-", "-C", str(dest)], input=r.stdout, capture_output=True, timeout=60)
    return "pulled"


def pull_in_background() -> None:
    """Start `pull` detached when the mirror is stale: a command never waits for the network to print its estimate."""
    me = machine()
    if me not in PEERS or os.environ.get("SP2_ESTIMATE_NO_PULL"):  # (tests set it: no network from a unit test)
        return
    stamp = hist_dir() / "mirror" / PEERS[me] / ".pulled"
    if stamp.exists() and time.time() - stamp.stat().st_mtime < MIRROR_TTL_S:
        return
    subprocess.Popen(
        ["uv", "run", "python", str(TOOLS / "estimate.py"), "pull"], cwd=str(root()), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True
    )
