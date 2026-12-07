"""tools/labctl.py's reading side: this Mac and the other one, reached over ssh (the endpoints of deploy/ops.json, the table
felix-lib.sh reads). Every fact comes from its owner, run on that Mac: lane.sh --report (the lane: slots, running jobs, the queue),
tools/stages.py jobs --json (pipeline records), tools/felix-job.sh list (detached runs). Nothing here reimplements them."""

from __future__ import annotations

import io
import json
import re
import shlex
import subprocess
import tarfile
import time
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENDPOINTS = ROOT / "deploy" / "ops.json"
REPO = "project/max-physical-lab/stewart-platform-2-0"  # the main checkout on each Mac (felix-lib.sh's $repo)
# the lane files shipped to the other Mac (no checkout needed there): the one list, tools/lane-files, that run.sh and where.sh read too
LANE_FILES = ["tools/" + line.strip() for line in (ROOT / "tools" / "lane-files").read_text().splitlines() if line.strip() and not line.startswith("#")]
PATH_PRE = "PATH=$HOME/.local/bin:/opt/homebrew/bin:$PATH"
LIVE_STAGE = ("running", "queued")


@dataclass(frozen=True)
class MacHost:
    name: str
    target: str | None  # None: this Mac

    def sh(self, script: str, stdin: bytes | None = None, timeout: float = 20.0) -> tuple[int, str, str]:
        """Run a POSIX shell script here or over ssh (BatchMode, 4 s connect): (rc, stdout, stderr)."""
        if self.target is None:
            argv = ["sh", "-c", script]
        else:
            argv = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=4", "-o", "ServerAliveInterval=10", self.target, "sh -c " + shlex.quote(script)]
        try:
            r = subprocess.run(argv, input=stdin if stdin is not None else b"", capture_output=True, timeout=timeout, cwd=ROOT)
        except subprocess.TimeoutExpired:
            return 124, "", "no answer in time"
        return r.returncode, r.stdout.decode(errors="replace"), r.stderr.decode(errors="replace")


def why(rc: int, err: str) -> str:
    """The one-line reason a Mac did not answer."""
    if rc == 124:
        return "no answer in time"
    if rc == 255:
        last = err.strip().splitlines()[-1:]
        return last[0][:160] if last else "ssh failed (rc 255)"
    return (err.strip().splitlines() or [f"exit {rc}"])[-1][:200]


def hosts() -> list[MacHost]:
    """This Mac first, then the other of oscar/felix (or both, when this Mac is neither)."""
    _, me, _ = MacHost("local", None).sh(f'. "{ROOT}/tools/plat.sh" && plat_machine')
    me = me.strip() or "unknown"
    table = json.loads(ENDPOINTS.read_text())["hosts"]
    out = [MacHost(me, None)]
    out += [MacHost(m, table[m]["ssh"]) for m in ("felix", "oscar") if m != me]
    return out


def lane_tar() -> bytes:
    """The lane files, the table they read (deploy/ops.json) and hw-console's shell tools (hwc/ops/sh, as `.hwc-ops/`: tools/plat.sh finds them
    there), as one tar: what a Mac needs to run the lane's probe with no checkout of this version (and no uv sync of its own)."""
    from hwc.ops import SH

    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as t:
        for f in (*LANE_FILES, "deploy/ops.json"):
            t.add(ROOT / f, arcname=f)
        for f in sorted(SH.glob("*.sh")):
            t.add(f, arcname=f".hwc-ops/{f.name}")
    return buf.getvalue()


def lane(h: MacHost, args: str) -> tuple[int, str, str]:
    """`lane.sh <args>` on that Mac. Remote: this checkout's lane files are shipped in a temp dir (lane_tar: no checkout of this version needed)."""
    if h.target is None:
        return h.sh(f"SP2_LANE_MAIN=1 sh tools/lane.sh {args}")
    try:
        data = lane_tar()
    except (OSError, ImportError) as e:
        return 1, "", f"could not pack the lane files: {e}"
    script = f'd=$(mktemp -d /tmp/labctl.XXXXXX) && tar -C "$d" -xf - && SP2_LANE_MAIN=1 sh "$d/tools/lane.sh" {args}; r=$?; rm -rf "$d"; exit $r'
    return h.sh(script, stdin=data)


def parse_kv(words: list[str]) -> dict:
    """`k v k v …` pairs, numbers as numbers."""
    out: dict = {}
    for i in range(0, len(words) - 1, 2):
        v = words[i + 1]
        try:
            out[words[i]] = float(v) if "." in v else int(v)
        except ValueError:
            out[words[i]] = v
    return out


def parse_report(text: str) -> dict:
    """tools/lane-mem.sh report(): the lane's facts as dicts (the line formats are that function's contract)."""
    rep: dict = {"machine": None, "mem": {}, "slots": {}, "jobs": [], "queue": [], "jobs_unreadable": False}
    for line in text.splitlines():
        w = line.split()
        if not w:
            continue
        if w[0] == "machine":
            rep["machine"] = w[1]
        elif w[0] == "mem":
            rep["mem"] = parse_kv(w[1:])
        elif w[0] == "slots":
            rep["slots"] = parse_kv(w[1:])
        elif w[0] == "jobs":
            rep["jobs_unreadable"] = True
        elif w[0] == "job":
            i = 2
            while i < len(w) and w[i] != "cmd":
                i += 2
            kv = parse_kv(w[2:i])
            kv.update(pid=int(w[1]), cmd=" ".join(w[i + 1 :]), reason=kv.get("reason", "-").replace("_", " "))
            rep["jobs"].append(kv)
        elif w[0] == "wait":
            kv = parse_kv(w[2:])
            rep["queue"].append({"ticket": w[1], **kv})
    return rep


def ps_table(h: MacHost) -> dict[int, int]:
    """pid -> ppid of every process on that Mac."""
    _, out, _ = h.sh("ps -axo pid=,ppid=")
    table = {}
    for line in out.splitlines():
        w = line.split()
        if len(w) == 2 and w[0].isdigit() and w[1].isdigit():
            table[int(w[0])] = int(w[1])
    return table


def ancestors(table: dict[int, int], pid: int) -> set[int]:
    out, seen = set(), set()
    while pid in table and pid not in seen:
        seen.add(pid)
        pid = table[pid]
        out.add(pid)
    return out


def descendants(table: dict[int, int], root: int) -> list[int]:
    kids: dict[int, list[int]] = {}
    for p, pp in table.items():
        kids.setdefault(pp, []).append(p)
    out, todo = [], [root]
    while todo:
        p = todo.pop()
        for c in kids.get(p, []):
            if c not in out and c != root:
                out.append(c)
                todo.append(c)
    return out


def stage_rows(h: MacHost) -> tuple[list[dict], str]:
    """Live pipeline records (tools/stages.py jobs --json), the newest 200 kept; (rows, why-not)."""
    # stages.py imports hw-console (core/ -> hwc.ops): it runs in the checkout's own python (UV_PROJECT_ENVIRONMENT, else .venv), never a bare one
    cmd = (
        'py="${UV_PROJECT_ENVIRONMENT:-.venv}/bin/python"; if "$py" -c "import hwc.ops" 2>/dev/null; then "$py" tools/stages.py jobs --json --limit 200; '
        'else echo "run uv sync there: $py is missing or cannot import hw-console (hwc.ops)" >&2; exit 3; fi'
    )
    script = f"cd {ROOT} && {PATH_PRE} {cmd}" if h.target is None else f'cd "$HOME/{REPO}" && {PATH_PRE} {cmd}'
    rc, out, err = h.sh(script)
    if rc != 0:
        return [], why(rc, err)
    try:
        rows = json.loads(out or "[]")
    except ValueError:
        return [], "stages.py jobs printed no JSON"
    return [r for r in rows if r.get("state") in LIVE_STAGE], ""


def felix_job(h: MacHost, args: str) -> tuple[int, str, str]:
    """tools/felix-job.sh <args> on that Mac (remote: the script goes over stdin, the client's copy runs)."""
    if h.target is None:
        return h.sh(f"sh tools/felix-job.sh {args}")
    return h.sh(f"sh -s -- {args}", stdin=(ROOT / "tools" / "felix-job.sh").read_bytes())


RUN_LINE = re.compile(
    r"^(?P<id>\S+)  (?P<state>running|done \d+|lost)(?P<r> \(rerunnable\))?(?P<c>, collected)?  (?P<age>\d+)s ago  (?P<sha>\S*)  (?P<rest>.*)$"
)


def run_rows(h: MacHost) -> tuple[list[dict], str]:
    """Detached runs (tools/felix-job.sh list): one row per record."""
    rc, out, err = felix_job(h, "list")
    if rc != 0:
        return [], why(rc, err)
    rows = []
    for line in out.splitlines():
        m = RUN_LINE.match(line)
        if not m:
            continue
        cmd, _, last = m["rest"].partition("  | ")
        rows.append(
            {
                "id": m["id"],
                "state": m["state"],
                "rerunnable": bool(m["r"]),
                "collected": bool(m["c"]),
                "age_s": int(m["age"]),
                "sha": m["sha"],
                "cmd": cmd,
                "last_line": last,
                "log": f"$HOME/sp2-state/runs/{m['id']}/log",
            }
        )
    return rows, ""


def last_lines(h: MacHost, paths: list[str]) -> list[str]:
    """The last line of each log (one line per path, in order; empty when unreadable)."""
    if not paths:
        return []
    body = " ".join(shlex.quote(p) for p in paths)
    rc, out, _ = h.sh(f'for f in {body}; do printf "%s\\n" "$(tail -n 1 "$f" 2>/dev/null | cut -c1-160)"; done')
    lines = out.splitlines()
    return (lines + [""] * len(paths))[: len(paths)] if rc == 0 else [""] * len(paths)


def unique_kb(job: dict) -> float:
    """The KB a job's process tree holds, each page once (tools/lane-mem.sh job_unique_kb); the RSS sum when the report has none."""
    return job.get("unique_kb", job["rss_kb"])


def over_declared(job: dict) -> bool:
    """The run needs more than its lane declaration (slots/2 GB), by its unique memory. The RSS sum is not the measure: a page a forked
    child shares is in each process's RSS, so a legitimate fork-based job read as over (#133). Admission keeps the RSS sum (the safe side)."""
    return unique_kb(job) / 1048576 > job["slots"] / 2


def collect(machines: list[MacHost]) -> dict:
    """Every Mac's facts: {"<name>": {"reachable", "why"?, "machine", "mem", "slots", "jobs", "queue", "errors"}}."""
    now = time.time()
    out: dict = {}
    for h in machines:
        rc, text, err = lane(h, "--report")
        if rc != 0:
            out[h.name] = {"reachable": False, "why": why(rc, err)}
            continue
        rep = parse_report(text)
        errors: dict = {}
        jobs = []
        for j in rep["jobs"]:
            state = "paused" if j["paused"] == 1 else "running"
            jobs.append(
                {
                    "id": f"lane:{h.name}:{j['pid']}",
                    "machine": h.name,
                    "kind": "lane",
                    "state": state,
                    "pid": j["pid"],
                    "gb": round(j["slots"] / 2, 1),
                    "rss_gb": round(j["rss_kb"] / 1048576, 2),
                    "unique_gb": round(unique_kb(j) / 1048576, 2),
                    "over_declared": over_declared(j),
                    "elapsed_s": round(now - j["admitted"]) if j.get("admitted") else None,
                    "cmd": j["cmd"],
                    "reason": None if j["paused"] == 0 else j["reason"],
                    "stage": None,
                    "last_line": "",
                    "log": None,
                }
            )
        for q in rep["queue"]:
            jobs.append(
                {
                    "id": f"lane:{h.name}:{q['pid']}",
                    "machine": h.name,
                    "kind": "lane",
                    "state": "queued" if q["alive"] == 1 else "orphan",
                    "pid": q["pid"],
                    "gb": round(q["slots"] / 2, 1),
                    "rss_gb": None,
                    "elapsed_s": q["age_s"],
                    "cmd": "",
                    "reason": f"prio {q['prio']}",
                    "stage": None,
                    "last_line": "",
                    "log": None,
                    "ticket": q["ticket"],
                }
            )
        stages, e1 = stage_rows(h)
        runs, e2 = run_rows(h)
        if e1:
            errors["stages"] = e1
        if e2:
            errors["runs"] = e2
        s_logs = last_lines(h, [r.get("log") or "" for r in stages])
        for r, last in zip(stages, s_logs, strict=True):
            cur = r.get("stage", "-/0")
            jobs.append(
                {
                    "id": r["id"],
                    "machine": h.name,
                    "kind": "stage",
                    "state": r["state"],
                    "pid": r.get("pid"),
                    "gb": None,
                    "rss_gb": None,
                    "elapsed_s": r.get("elapsed_s"),
                    "cmd": r.get("stage_name", ""),
                    "reason": None,
                    "stage": cur,
                    "last_line": last,
                    "log": r.get("log"),
                }
            )
        for r in runs:
            jobs.append(
                {
                    "id": r["id"],
                    "machine": h.name,
                    "kind": "run",
                    "state": r["state"],
                    "pid": None,
                    "gb": None,
                    "rss_gb": None,
                    "elapsed_s": r["age_s"],
                    "cmd": r["cmd"],
                    "reason": None,
                    "stage": None,
                    "last_line": r["last_line"],
                    "log": r["log"],
                    "rerunnable": r["rerunnable"],
                }
            )
        out[h.name] = {
            "reachable": True,
            "machine": rep["machine"] or h.name,
            "mem": rep["mem"],
            "slots": rep["slots"],
            "queue": [dict(q) for q in rep["queue"]],
            "jobs": jobs,
            "errors": errors,
            "jobs_unreadable": rep["jobs_unreadable"],
        }
    return out
