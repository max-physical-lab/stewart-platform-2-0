"""The run history behind the time estimates (estimates/estimate.py): one JSON record per finished command.

Where: `<main checkout>/design/out/estimates/` (SP2_ESTIMATE_DIR overrides). The main checkout is the parent of the git common
dir, so a run in a `.claude/worktrees/*` tree or in felix's `/tmp/sp2-run-*` worktree (tools/felix-run.sh) writes to the same
place, and the history outlives the worktree it ran in.
  runs/<name>.json        this Mac's own runs; only this Mac writes here
  mirror/<peer>/runs/     the other Mac's runs, copied over ssh by `pull` (read-only here)
  mirror/<peer>/.pulled   the last pull attempt's verdict; its mtime is when that attempt ended
  mirror/<peer>/.claimed  a pull in progress (a claim older than CLAIM_S belongs to a pull that died)

Identity: a record's file name is its identity. A stage record is `stage-<job>-<n>-<started ms>` and a direct one is
`<machine>-<pid>-<ns>`, so a backfill or a pull that meets the same run again rewrites the same file: nothing counts twice.
Each run is written by the machine that ran it, so oscar's copy of felix's runs (and the reverse) is never a second record.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import sys
import time
from functools import lru_cache
from pathlib import Path

TOOLS = Path(__file__).resolve().parent.parent / "tools"  # the tools dir beside this package (tools/plat.sh, the CLI)
sys.path.insert(0, str(TOOLS.parent))  # the repo's core package: core.paths reads the endpoint table (deploy/ops.json)
from core import durable, paths  # (after the path above, as tools/stages.py does)

PEERS = {
    "oscar": "felix",
    "felix": "oscar",
}  # this Mac -> the other Mac (its addresses: deploy/ops.json `hosts`, read by core.paths)
MIRROR_TTL_S = 900  # at most one pull attempt per this many seconds; the attempt's verdict is kept in its stamp (a stale mirror is older, never wrong)
CLAIM_S = 180  # a pull holds its claim while it runs: longer than its worst case (ssh and tar each time out at 60 s), so only a dead pull's claim is taken over


@lru_cache(maxsize=1)
def root() -> Path:
    """The main checkout: the parent of the git common dir (the same for the main tree and every worktree of it)."""
    here = TOOLS.parent
    r = subprocess.run(
        ["git", "-C", str(here), "rev-parse", "--path-format=absolute", "--git-common-dir"],
        capture_output=True,
        text=True,
    )
    return Path(r.stdout.strip()).parent if r.returncode == 0 and r.stdout.strip() else here


def hist_dir() -> Path:
    return Path(os.environ.get("SP2_ESTIMATE_DIR") or root() / "design" / "out" / "estimates")


@lru_cache(maxsize=1)
def machine() -> str:
    """oscar or felix (tools/plat.sh plat_machine, which honours SP2_PLAT_MACHINE); 'unknown' elsewhere."""
    try:
        r = subprocess.run(
            ["sh", "-c", '. "$1" && plat_machine', "sh", str(TOOLS / "plat.sh")],
            capture_output=True,
            text=True,
            timeout=10,
            env=paths.shell_env(),
        )
    except subprocess.TimeoutExpired:
        return "unknown"  # Timing metadata must not change the command's exit status.
    return r.stdout.strip() or "unknown"


def _write(d: Path, name: str, rec: dict) -> None:
    d.mkdir(parents=True, exist_ok=True)
    # atomic: never half a record (core.durable); no F_FULLFSYNC: a record lost to a power cut costs one run of history
    durable.replace_file(d / f"{name}.json", json.dumps(rec, sort_keys=True).encode(), fullsync=False)


def in_test_run() -> bool:
    """A test is running in this process or above it, and it did not opt into recording (SP2_ESTIMATE_IN_TESTS). Its runs are not this
    Mac's history. PYTEST_CURRENT_TEST is set in every child of a test; the session's own record is written after the last test, without it."""
    return bool(os.environ.get("PYTEST_CURRENT_TEST")) and not os.environ.get("SP2_ESTIMATE_IN_TESTS")


def record(
    cmd: str, started: float, elapsed_s: float, rc: int, lane: str | None = None, name: str | None = None
) -> None:
    """Write one finished command (a direct record: a cal verb, a pytest session). `name` makes it idempotent when given.
    Not while a test is running (in_test_run): the suite runs stages and lanes on purpose, and their runs are not this Mac's history."""
    if in_test_run():
        return
    mach = machine()
    d = hist_dir() / "runs"
    stem = name or f"{mach}-{os.getpid()}-{time.time_ns()}"
    if name and (d / f"{name}.json").exists():
        return  # the same run again (a backfill, a pull): its identity is already on disk
    _write(
        d,
        stem,
        {
            "machine": mach,
            "cmd": cmd,
            "started": started,
            "elapsed_s": round(elapsed_s, 2),
            "rc": rc,
            "lane": lane or None,
        },
    )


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
        if d.get(
            "under_test"
        ):  # a stage a unit test ran (stage_status.Status): the record rule of run time holds here too (#320)
            continue
        for s in d.get("stages", []):
            if isinstance(s, dict):
                record_stage(str(d.get("name", f.parent.name)), s, d.get("lane"))
    return len(list((hist_dir() / "runs").glob("*.json"))) - before


def _fresh(p: Path, ttl_s: float) -> bool:
    """Touched less than ttl_s ago. A future mtime (a clock that moved back) is not fresh: it would hold the file for as long as the clock lags."""
    try:
        age = time.time() - p.stat().st_mtime
    except OSError:
        return False
    return 0 <= age < ttl_s


def _stamp(p: Path, text: str) -> None:
    """The stamp's text is a pull attempt's verdict; its mtime is when the attempt ended."""
    p.parent.mkdir(parents=True, exist_ok=True)
    durable.replace_file(p, (text + "\n").encode(), fullsync=False)


def _last(p: Path) -> str:
    try:
        return p.read_text().strip() or "unknown"
    except OSError:
        return "unknown"


def _claim(claim: Path) -> bool:
    """Take a pull's claim: an exclusive create, so callers that start together get one winner. A claim that is not fresh belongs to a
    pull that died before releasing it, and is taken over. Two takeovers in the same instant can both win: one extra pull, and a reader
    skips a record torn by it (_read_dir)."""
    for _ in range(2):
        try:
            claim.touch(exist_ok=False)
            return True
        except FileExistsError:
            if _fresh(claim, CLAIM_S):
                return False
            claim.unlink(missing_ok=True)
    return False


def _rel_home() -> str:
    """This checkout's path under home: the peer's checkout is at the same path (both Macs keep the same home layout)."""
    return os.path.relpath(root(), Path.home())


def pull() -> str:
    """Copy the peer's records into mirror/<peer>/runs. The peer backfills its own history first (it writes only its own runs).
    Returns the verdict: pulled, busy, fresh (last: <verdict>), unreachable, misconfigured (...), failed (...). Never raises for the peer's
    state (an unreachable peer is the normal case: asleep). An attempt is made at most once per MIRROR_TTL_S, whatever its verdict: the
    stamp keeps the verdict, so `pull` says why the mirror is stale."""
    me = machine()
    if me not in PEERS:
        return "no-peer"
    rel = _rel_home()
    if rel.startswith(".."):
        return "not-under-home"  # the peer has no checkout at this path
    peer = PEERS[me]
    mirror = hist_dir() / "mirror" / peer
    stamp = mirror / ".pulled"
    if _fresh(stamp, MIRROR_TTL_S):
        return f"fresh (last: {_last(stamp)})"
    mirror.mkdir(parents=True, exist_ok=True)
    claim = mirror / ".claimed"
    if not _claim(claim):
        return "busy"  # another pull holds the mirror
    try:
        try:
            verdict = _pull_once(peer, rel, mirror)
        except Exception as e:  # noqa: BLE001 — the verdict is the report: a crash still leaves its stamp, which is the backoff
            verdict = f"failed ({type(e).__name__})"
        try:
            _stamp(stamp, verdict)
        except OSError:
            pass  # an unwritable stamp costs only the backoff: the next call tries again
        return verdict
    finally:
        claim.unlink(missing_ok=True)


def _pull_once(peer: str, rel: str, mirror: Path) -> str:
    """One attempt over ssh: the peer's backfill, then its runs, unpacked into the mirror. Returns the attempt's verdict."""
    try:
        target = paths.endpoints()["hosts"][peer]["ssh"]
    except (OSError, ValueError, KeyError, TypeError) as e:
        return f"misconfigured ({type(e).__name__}: no ssh address for {peer} in deploy/ops.json)"
    if not isinstance(target, str) or not target:
        return f"misconfigured (no ssh address for {peer} in deploy/ops.json)"
    # the peer backfills its own history, then sends its runs; no runs yet is an empty archive, not a failure
    remote = (
        f'cd "$HOME"/{shlex.quote(rel)} || exit 3; '  # 3: no checkout at this path on the peer
        "(uv run python tools/estimate.py backfill >/dev/null 2>&1; mkdir -p design/out/estimates/runs && tar -cf - -C design/out/estimates runs)"
    )
    try:
        r = subprocess.run(
            ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=4", target, remote], capture_output=True, timeout=60
        )
    except (OSError, subprocess.TimeoutExpired):
        return "unreachable"
    if r.returncode == 255:  # ssh's own failure: the peer is asleep, off, or refuses the key
        return "unreachable"
    if r.returncode == 3:
        return f"misconfigured (no checkout at ~/{rel} on {peer})"
    if r.returncode != 0:
        return f"failed (peer exit {r.returncode})"
    if not r.stdout:
        return "failed (no archive)"
    try:  # "pulled" only when it unpacked: a reply that is not an archive is a failure, not an empty mirror
        x = subprocess.run(["tar", "-xf", "-", "-C", str(mirror)], input=r.stdout, capture_output=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return "failed (unpack)"
    return "pulled" if x.returncode == 0 else "failed (unpack)"


def pull_in_background() -> None:
    """Start `pull` detached when the mirror is stale: a command never waits for the network to print its estimate. The spawn only
    throttles: `pull` takes the claim itself, so callers that start together run one pull between them."""
    me = machine()
    if me not in PEERS or os.environ.get("SP2_ESTIMATE_NO_PULL"):  # (tests set it: no network from a unit test)
        return
    if _rel_home().startswith(".."):
        return  # no checkout path on the peer for this one: `pull` would only say so
    mirror = hist_dir() / "mirror" / PEERS[me]
    if _fresh(mirror / ".pulled", MIRROR_TTL_S) or _fresh(mirror / ".claimed", CLAIM_S):
        return
    try:
        subprocess.Popen(
            ["uv", "run", "python", str(TOOLS / "estimate.py"), "pull"],
            cwd=str(root()),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError:
        pass  # no uv on this Mac: the estimate runs on the history it has
