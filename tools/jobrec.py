"""The durable record of each pipeline run (`stages.py run NAME`): state/jobs/<NAME>-<sha12>-<start>.json, rewritten at every stage
transition, so a reboot or a SIGKILL leaves on disk what `stages.py resume` needs: the checkout and its sha, the lane request the run was
admitted under (tools/lane.sh exports it as SP2_LANE_REQUEST), the stages that finished rc 0, and the runner's pid, its start time and
the machine's boot time.

A runner is alive only while its pid still names the process it recorded (start time) and the machine has not rebooted since.
`stages.py resume [--dry]` relaunches each PIPELINES run that is `running` or `queued` with a dead runner, detached, from its first
stage that did not finish rc 0, under the lane request it had. A checkout moved to another sha (or a pipeline whose stages changed) is
`interrupted (stale …)` and not run. Only pipeline runs are recorded: `exec` is a one-off command and is never resumed."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

from core import durable, paths
from core.proc import leader_start

TOOLS = Path(__file__).resolve().parent
ROOT = TOOLS.parent
LIVE = ("running", "queued")  # a record whose run has not ended
STALE_RC = 65  # EX_DATAERR: a record whose checkout or pipeline moved on; nothing is run
MAX_RESUMES = (
    3  # a chain of resumes that keeps dying (an OOM or a power cut at every login) stops here: the record says failed
)
KEEP_ENV = (
    "UV_PROJECT_ENVIRONMENT",
    "UV_FROZEN",
    "UV_NO_SYNC",
)  # the project's python the run had (felix-run.sh keys a venv for a worktree that has none): a relaunch gets it back (#464)
SHED_ENV = (
    "SP2_STAGED",
    "SP2_LANE_REQUEST",
    "SP2_LANE_GRANT",
    "SP2_LANE_HELD",
    "SP2_WORKERS",
)  # not inherited by a relaunch


def jobs_dir() -> Path:
    return paths.state_dir() / "jobs"


def boot_time() -> str:
    """The machine's boot time (tools/plat.sh plat_boottime); "" when unknown."""
    r = subprocess.run(
        ["sh", "-c", '. "$1" && plat_boottime', "sh", str(TOOLS / "plat.sh")],
        capture_output=True,
        text=True,
        env=paths.shell_env(),
    )
    return r.stdout.strip() if r.returncode == 0 else ""


def head_sha(cwd: Path) -> str:
    r = subprocess.run(["git", "-C", str(cwd), "rev-parse", "HEAD"], capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else ""


def lane_request() -> list[str] | None:
    """The lane wrapper that admitted this run, as a command in the checkout: ["sh", "tools/lane.sh", "-m", GB, N]; None when not in a lane."""
    req = os.environ.get("SP2_LANE_REQUEST", "").split()
    return ["sh", "tools/lane.sh", "-m", req[0], req[1]] if len(req) == 2 else None


def resumes_of(resume_of: str | None) -> int:
    """The chain count a run resumed from `resume_of` carries: that record's count plus one; 0 for a first run. Stored in the record, so the
    relaunched runner's own write (start) keeps it: the cap in resume() counts the chain, not one relaunch."""
    if not resume_of:
        return 0
    old = load(resume_of)
    return (old.get("resumes", 0) if old else 0) + 1


def make_id(name: str, sha: str) -> str:
    return f"{name}-{sha[:12]}-{time.strftime('%Y%m%d-%H%M%S')}-{os.getpid()}"


def path_of(rid: str) -> Path:
    return jobs_dir() / f"{rid}.json"


def save(rec: dict) -> None:
    path_of(rec["id"]).parent.mkdir(parents=True, exist_ok=True)
    durable.replace_file(path_of(rec["id"]), json.dumps(rec, indent=1).encode(), fullsync=False)


def load(rid: str) -> dict | None:
    try:
        return json.loads(path_of(rid).read_text())
    except (OSError, ValueError):
        return None


def load_all() -> list[dict]:
    recs = list(map(_read, sorted(jobs_dir().glob("*.json")))) if jobs_dir().is_dir() else []
    return sorted(recs, key=lambda r: r.get("started", 0))


def _unreadable(f: Path, e: Exception) -> dict:
    """The error row of a record file that cannot be read as a record: it exists, so `jobs` shows it instead of dropping
    the run it records. Its `state` is no LIVE state, so `resume` leaves it alone (and says so)."""
    try:
        started = round(f.stat().st_mtime, 1)
    except OSError:
        started = 0
    return {
        "id": f.stem,
        "name": f.name,
        "sha": "",
        "cwd": str(f.parent),
        "status": str(f),
        "state": "unreadable",
        "stages": [],
        "started": started,
        "note": f"{type(e).__name__}: {e}",
    }


def _read(f: Path) -> dict:
    try:
        rec = json.loads(f.read_text())
    except (OSError, ValueError) as e:
        return _unreadable(f, e)
    return (
        rec if isinstance(rec, dict) else _unreadable(f, ValueError(f"a record is an object, not {type(rec).__name__}"))
    )


def _stage_copy(stages: list[dict]) -> list[dict]:
    return [dict(s) for s in stages]


def tail(name: str) -> list[str]:
    return ["uv", "run", "python", "tools/stages.py", "run", name]  # the pipeline run itself, after any lane wrapper


def rerun() -> tuple[list[str], str | None]:
    """The command that reruns this pipeline from its start, here: the lane wrapper when this run is in one (its argv, and the request
    as text), and `uv run python tools/stages.py run NAME` is appended by the caller."""
    lane = lane_request()
    return (lane or []), (" ".join(lane[2:]) if lane else None)


def start(
    name: str,
    sha: str,
    cwd: Path,
    status: Path,
    argv: list[str],
    lane: str | None,
    stages: list[dict],
    first: int,
    *,
    rid: str | None = None,
    resume_of: str | None = None,
    state: str = "running",
    note: str | None = None,
    pid: int | None = None,
    env: dict | None = None,
) -> dict:
    """The record of a run beginning (`pid`: the runner, by default this process; a resume's queued record names the process it
    relaunched). Written at once, so a run that dies before its first stage still leaves a record. `argv` reruns it from the start. `env`: the
    project-python variables (KEEP_ENV) of the run, by default this process's: `resume` relaunches with them."""
    pid = pid or os.getpid()
    rec = {
        "id": rid or make_id(name, sha),
        "name": name,
        "sha": sha,
        "cwd": str(cwd),
        "env": env if env is not None else {k: os.environ[k] for k in KEEP_ENV if k in os.environ},
        "status": str(status),
        "argv": argv + tail(name),
        "lane": lane,
        "from": first,
        "state": state,
        "pid": pid,
        "pid_started": leader_start(pid),
        "boot": boot_time(),
        "started": round(time.time(), 1),
        "resume_of": resume_of,
        "resumes": resumes_of(resume_of),
        "resumed_by": None,
        "current": None,
        "note": note,
        "stages": _stage_copy(stages),
    }
    save(rec)
    return rec


def progress(rec: dict | None, stages: list[dict], current: int | None = None) -> None:
    if rec is None:
        return
    rec["stages"] = _stage_copy(stages)
    rec["current"] = current
    save(rec)


def finish(rec: dict | None, status_state: str, resumable: bool = False) -> None:
    """The run's end. `resumable`: the run was stopped by SIGTERM (a machine stop, or a kill): it stays `running` with no live runner, which is
    what resume() relaunches (a shutdown's SIGTERM comes before any SIGKILL, so the record must not say the run ended)."""
    if rec is None:
        return
    if resumable:
        rec.update(note="stopped by SIGTERM (shutdown or a kill): resume relaunches it", current=None)
        save(rec)
        return
    rec["state"] = {"done": "done", "interrupted": "interrupted"}.get(status_state, "failed")
    rec["ended"] = round(time.time(), 1)
    rec["current"] = None
    save(rec)


def carried(resume_of: str, sha: str, cmds: list[str], first: int) -> tuple[list[dict] | None, str]:
    """For `run --resume-of`: the stages before `first` the old record finished at rc 0, if its sha and its pipeline are still this
    run's; (stages, "") or (None, why)."""
    old = load(resume_of)
    if old is None:
        return None, f"no record {resume_of}"
    if old["sha"] != sha:
        return None, f"stale: checkout at {sha[:12]}"
    if [s["cmd"] for s in old["stages"]] != cmds:
        return None, "stale: the pipeline's stages changed"
    head = old["stages"][: first - 1]
    if len(head) != first - 1 or any(s.get("state") != "done" or s.get("rc") != 0 for s in head):
        return None, f"stages before {first} did not all finish rc 0"
    return _stage_copy(head), ""


def alive(rec: dict, boot: str) -> bool:
    """The recorded runner is still running: its pid names the recorded process, and the machine has not rebooted since."""
    pid = rec.get("pid")
    if not isinstance(pid, int) or pid <= 0 or not rec.get("pid_started") or rec.get("boot") != boot:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:  # (another user's process: it exists)
        pass
    return leader_start(pid) == rec["pid_started"]


def _say(rec: dict, msg: str) -> None:
    print(f"resume {rec['id']}: {msg}", file=sys.stderr, flush=True)


def _note_unreadable(rec: dict) -> None:
    if rec.get("state") == "unreadable":
        _say(rec, f"unreadable record ({rec.get('note')}): not resumed")


def _mark(rec: dict, state: str, note: str, dry: bool) -> None:
    _say(rec, f"{state} ({note})")
    if not dry:
        rec.update(state=state, note=note)
        save(rec)


def kept_env(rec: dict) -> dict:
    """The project-python variables the record's run had (none for a record from before they were kept: the resuming job has none either)."""
    return rec.get("env") or {}


def resume(pipelines: dict, dry: bool) -> int:
    """Relaunch every interrupted pipeline run (see the module doc); `dry` says what would happen and changes nothing."""
    boot = boot_time()
    if not boot:
        print("resume: the boot time is unknown (plat_boottime): nothing resumed", file=sys.stderr)
        return 1
    for rec in load_all():
        _note_unreadable(rec)
        if rec["state"] not in LIVE or alive(rec, boot):
            continue
        name = rec["name"]
        if name not in pipelines:  # opt-in: only the pipelines this checkout lists
            _say(rec, "not a PIPELINES name: not resumed")
            continue
        cwd = Path(rec["cwd"])
        head = head_sha(cwd) if cwd.is_dir() else ""
        if head != rec["sha"]:
            _mark(rec, "interrupted", f"stale: checkout at {head[:12] or 'missing'}", dry)
            continue
        if [s["cmd"] for s in rec["stages"]] != pipelines[name]:
            _mark(rec, "interrupted", "stale: the pipeline's stages changed", dry)
            continue
        k = next(
            (i + 1 for i, s in enumerate(rec["stages"]) if not (s.get("state") == "done" and s.get("rc") == 0)), None
        )
        if k is None:
            _mark(rec, "done", "every stage finished before the runner died", dry)
            continue
        if resumes_of(rec["id"]) > MAX_RESUMES:
            _mark(rec, "failed", f"died again after {MAX_RESUMES} resumes: not relaunched", dry)
            continue
        rid = make_id(name, rec["sha"])
        argv = rec["argv"] + ["--from", str(k), "--resume-of", rec["id"], "--record-id", rid]
        how = f"from stage {k}/{len(rec['stages'])} ({rec['stages'][k - 1]['cmd']}) " + (
            f"under {rec['lane']}" if rec["lane"] else "without a lane"
        )
        if dry:
            _say(rec, f"would resume {how} as {rid}")
            continue
        env = kept_env(rec)
        proc = spawn(argv, cwd, name, env)
        stages = [dict(s) for s in rec["stages"][: k - 1]] + [
            {"n": i + 1, "cmd": s["cmd"], "log": s["log"], "state": "pending"}
            for i, s in enumerate(rec["stages"])
            if i + 1 >= k
        ]
        prefix = rec["argv"][: len(rec["argv"]) - len(tail(name))]  # the lane wrapper the run had, if any
        start(
            name,
            rec["sha"],
            cwd,
            Path(rec["status"]),
            prefix,
            rec["lane"],
            stages,
            k,
            rid=rid,
            resume_of=rec["id"],
            state="queued",
            pid=proc.pid,
            env=env,
        )
        rec.update(state="resumed", resumed_by=rid)
        save(rec)
        _say(rec, f"resumed {how} as {rid} (pid {proc.pid})")
    return 0


def spawn(argv: list[str], cwd: Path, name: str, keep: dict | None = None) -> subprocess.Popen:
    """Relaunch detached (its own session): its own output goes to logs/resume-NAME-<time>.log; the stages write their own logs. `keep`: the
    record's project-python variables (KEEP_ENV): the launchd job that resumes has none, and a worktree without a .venv has no python without them."""
    logs = paths.logs_dir()
    logs.mkdir(parents=True, exist_ok=True)
    env = {k: v for k, v in os.environ.items() if k not in SHED_ENV} | {
        k: v for k, v in (keep or {}).items() if k in KEEP_ENV
    }
    with open(logs / f"resume-{name}-{time.strftime('%Y%m%d-%H%M%S')}.log", "ab") as fh:
        return subprocess.Popen(
            argv,
            cwd=cwd,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=fh,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )


def _status(rec: dict) -> dict:
    try:
        st = json.loads(Path(rec["status"]).read_text())
    except (OSError, ValueError):
        return {}
    return st if isinstance(st, dict) else {}


def _row(rec: dict, boot: str, now: float) -> dict:
    st = _status(rec)
    cur = next((s for s in st.get("stages", []) if s.get("state") == "running"), None)
    n = len(rec["stages"])
    return {
        "id": rec["id"],
        "name": rec["name"],
        "sha": rec["sha"][:12],
        "state": rec["state"],
        "pid": rec.get("pid"),
        "runner": "alive" if alive(rec, boot) else "dead",
        "stage": f"{cur['n']}/{n}" if cur else (f"{rec.get('current') or '-'}/{n}"),
        "stage_name": cur["cmd"] if cur else "",
        "elapsed_s": round(now - cur["started"], 1) if cur and cur.get("started") else None,
        "heartbeat_age_s": round(now - st["heartbeat"], 1) if st.get("heartbeat") else None,
        "cpu_s": cur.get("cpu_s") if cur else None,
        "idle_s": cur.get("silent_s") if cur else None,
        "log": str(Path(rec["status"]).parent / cur["log"]) if cur else None,
        "lane": rec.get("lane"),
        "cwd": rec["cwd"],
        "resumed_by": rec.get("resumed_by"),
        "note": rec.get("note"),
    }


def table(as_json: bool, limit: int) -> int:
    """`stages.py jobs`: the registry, newest last; --json for machines."""
    boot, now = boot_time(), time.time()
    rows = [_row(r, boot, now) for r in load_all()[-limit:]]
    if as_json:
        print(json.dumps(rows, indent=1))
        return 0
    if not rows:
        print("no pipeline run recorded")
    for r in rows:
        el = f"{r['elapsed_s']:.0f}s" if r["elapsed_s"] is not None else "-"
        hb = f"{r['heartbeat_age_s']:.0f}s" if r["heartbeat_age_s"] is not None else "-"
        cpu = f"{r['cpu_s']:.0f}s" if r["cpu_s"] is not None else "-"
        idle = f"{r['idle_s']:.0f}s" if r["idle_s"] is not None else "-"
        extra = f"  -> {r['resumed_by']}" if r["resumed_by"] else (f"  ({r['note']})" if r["note"] else "")
        print(
            f"{r['name']:<10} {r['sha']}  {r['state']:<11} runner {r['runner']:<5} stage {r['stage']:<5} {r['stage_name'][:44]:<44} "
            f"elapsed {el:>7} heartbeat {hb:>5} cpu {cpu:>7} idle {idle:>6}  {r['log'] or ''}{extra}"
        )
    return 0
