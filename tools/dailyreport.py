"""The daily report: numbers that say whether work is getting smoother (#1028), each read from its own source, each with its change
from the previous day. A number that cannot be read says why: "not measured: <why>". It is never 0 for "unknown", and it is never left out.

    uv run python -I tools/dailyreport.py [--save] [--state DIR] [--trigger auto|manual]

  1 scheduling wait      `jobdesk waits --hours 24`: task-hours waited and the three biggest causes
  3 lint time-to-failure the jobdesk ledger's `tools/lint.sh` runs of the last 24 h: failed ones by tier (median, p90), passes, and before #1031
  4 issue flow           rolling 24 h: opened, completed / not-planned / duplicate closes, open by severity, highs older than 72 h and
                         those crossing it within 24 h, the not-planned closes with their comments, and the convergence mode
                         (tools/debtreport.py, read by number)
  8 REAL link reader     host.analysis.linkstall over <state>/links: the link reader's silences of the last 24 h; not measured without a
                         REAL hub session a stall watch ran in (no session, or none with a `stall_watch` line or a silence event)
  C skips, 24 h          test skips and lint steps reported as skipped in the jobdesk task outputs; target 0 (tools/dailyskips.py)
  D cost of change       two numbers, each with its 7-day trend, recomputed per day from the raw sources (tools/dailycost.py)
  M Mac-only tests       the newest ci-mac run in either Mac's jobdesk ledger: passed, failed, or no verdict for over a day (missing
                         coverage, put first as a finding; tools/dailyops.py mac_only)

The scheduled run (deploy/dailyreport.sh, submitted by launchd through `jobdesk submit`) copies felix's links and dailyreport files into
a scratch state dir and passes it as --state; the other numbers read oscar's jobdesk records and git history. `--save` writes
<state>/dailyreport/ JSON and text files for the day, every time, measured or not. The JSON records when the run happened (ran_at), the span it covers
(span), and whether it was the scheduled run (trigger). The change column compares with the newest earlier saved JSON that reads back.
Without --state the state directory is $SP2_STATE_DIR (default ~/sp2-state). The report changes nothing else. Only a crash exits
non-zero: a missing input is a "not measured" line, not an exit code."""

from __future__ import annotations

import argparse
import gzip
import json
import math
import os
import re
import statistics
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from host.analysis import linkstall
from tools import dailyops as ops
from tools.dailymeasure import measure, measured_from, nm, part, delta, unmeasured
from tools import debtreport as dr
from tools import dailycost, dailyskips


def state_dir(arg: str | None) -> Path:
    return Path(arg or os.environ.get("SP2_STATE_DIR") or Path.home() / "sp2-state")


def run(*cmd: str) -> str | None:
    proc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
    return proc.stdout if proc.returncode == 0 else None


def waits() -> dict[str, Any] | str:
    """1: `jobdesk waits --hours 24` -> {tasks, hours, causes: [[label, hours], x3]}."""
    out = run("jobdesk", "waits", "--hours", "24")
    head = re.search(r"(\d+) tasks ended in the last \d+ h; they waited ([\d.]+) task-hours", out or "")
    if not out or not head:
        return nm("`jobdesk waits --hours 24` failed or printed no summary line")
    causes = []
    for line in out.split("by kind of work")[0].splitlines():
        m = re.match(r"\s+([\d.]+) h\s+\d+%\s+(.+)", line)
        if m:
            causes.append([m.group(2).strip(), float(m.group(1))])
    return {"tasks": int(head.group(1)), "hours": float(head.group(2)), "causes": causes[:3]}


def pct(xs: list[float], q: float) -> float:
    """Nearest rank."""
    s = sorted(xs)
    return s[min(len(s) - 1, max(0, math.ceil(q * len(s)) - 1))]


TIERED_SINCE = (
    "1a8554623"  # the commit that made tools/lint.sh fail fast in tiers (#1031): runs before it are the "before" side
)


def lint_tiers(text: str) -> dict[str, int]:
    """Stage name -> tier, read from tools/lint.sh itself (`# Tier N` comments and the `step NAME` lines under them): one source."""
    tier, out = 0, {}
    for line in text.splitlines():
        head = re.match(r"# Tier (\d+)", line)
        if head:
            tier = int(head.group(1))
        step = re.match(r"\s*step (\S+)", line)
        if step:
            out[step.group(1)] = tier
    return out


def jobdesk_dir() -> Path:
    return Path(os.environ.get("SP2_JOBDESK_STATE") or Path.home() / ".local/state/jobdesk")


def failed_stages(token: str) -> list[str]:
    """The stage names a failed lint run printed on its `lint: failed:` line (the task log is kept gzipped by jobdesk)."""
    try:
        text = gzip.open(jobdesk_dir() / "output" / f"{token}.log.gz", "rt", errors="replace").read()
    except OSError:
        return []
    for line in text.splitlines():
        if line.startswith("lint: failed:"):
            return line.removeprefix("lint: failed:").split("(")[0].split()
    return []


def spread(xs: list[float]) -> dict[str, Any]:
    return {"n": len(xs), "median_s": statistics.median(xs) if xs else None, "p90_s": pct(xs, 0.9) if xs else None}


def lint_runs() -> list[dict[str, Any]]:
    """The `tools/lint.sh` rows of the jobdesk ledger that carry a finish time, a return code and the run seconds (queue wait is not in `run_s`).
    An unreadable ledger raises: the caller says so."""
    rows = [json.loads(line) for line in (jobdesk_dir() / "ledger.jsonl").read_text().splitlines() if line.strip()]
    return [r for r in rows if str(r.get("key", "")).endswith("tools/lint.sh") and {"at", "rc", "run_s"} <= r.keys()]


def failure_tier(token: str, tiers: dict[str, int]) -> str:
    """Which tier a failed run stopped at ("1" / "2"), or "other": a stage of an older lint.sh (not in the current table) or no log."""
    found = [tiers[n] for n in failed_stages(token) if n in tiers]
    return str(max(found)) if found and max(found) in (1, 2) else "other"


def secs(rows: list[dict[str, Any]], failed: bool) -> list[float]:
    return [float(r["run_s"]) for r in rows if (r["rc"] != 0) == failed]


def tiered_cut() -> float | str:
    """The time (epoch seconds) of the commit that made tools/lint.sh fail fast in tiers: the cut the lint block and the cost-of-change block
    both read the runs by. Not measured when this checkout does not hold that commit."""
    cut = run("git", "log", "-1", "--format=%ct", TIERED_SINCE)
    if not cut or not cut.strip().isdigit():
        return nm(f"commit {TIERED_SINCE} (the tiered tools/lint.sh) is not in this checkout's history")
    return float(cut)


def lint(now: float) -> dict[str, Any] | str:
    """3: `tools/lint.sh` runs of the last 24 h from the jobdesk ledger (run seconds, queue wait excluded): the failure rate; the failed runs by the tier
    that stopped them (1: ruff/format/complexity/env, 2: rules/types) with median and p90; passing runs; and the runs before #1031 for comparison."""
    ledger = jobdesk_dir() / "ledger.jsonl"
    if not ledger.is_file():
        return nm(f"no jobdesk ledger at {ledger}")
    cut_at = tiered_cut()
    if isinstance(cut_at, str):
        return cut_at
    runs = lint_runs()
    last = [r for r in runs if r["at"] >= now - 86400]
    if not last:
        return nm("no tools/lint.sh run in the jobdesk ledger in the last 24 h")
    tiers = lint_tiers((ROOT / "tools" / "lint.sh").read_text())
    new = [r for r in last if r["at"] >= cut_at]  # the tiered lint.sh; older runs ran the old one and are the "before"
    old = [r for r in runs if r["at"] < cut_at]
    by: dict[str, list[float]] = {"1": [], "2": [], "other": []}
    for r in new:
        if r["rc"] != 0:
            by[failure_tier(r["token"], tiers)].append(float(r["run_s"]))
    return {
        "runs": len(last),
        "failed": sum(1 for r in last if r["rc"] != 0),
        "new_runs": len(new),
        "tier1": spread(by["1"]),
        "tier2": spread(by["2"]),
        "other": len(by["other"]),
        "passed": spread(secs(new, False)),
        "before": spread(secs(old, True)),
        "before_passed": spread(secs(old, False)),
    }


def lint_block(d: dict[str, Any], prev: dict[str, Any]) -> list[str]:
    lt = d["lint"]
    if unmeasured(lt):
        return [f"3 Lint time-to-failure: {lt}"]
    pl = part(prev, "lint")
    out = [
        f"3 Lint: {lt['failed']} of {lt['runs']} runs failed in 24 h; since #1031 ({lt['new_runs']} runs) a pass takes {_sec(lt['passed'])}"
    ]
    for k, label in (("tier1", "tier 1 (ruff, format, complexity, env)"), ("tier2", "tier 2 (rules, types)")):
        before = ((pl.get(k) or {}).get("median_s"), lt[k]["median_s"])
        out.append(f"    {label}: {_sec(lt[k])}{delta(before[1], before[0], '{:+.0f}')}")
    if lt["other"]:
        out.append(
            f"    {lt['other']} failed run(s) stopped at a stage of no current tier (older stage name) or left no log"
        )
    if lt["before"]["n"]:
        out.append(f"    before #1031: a failure took {_sec(lt['before'])}; a pass {_sec(lt['before_passed'])}")
    return out


def _sec(x: dict[str, Any]) -> str:
    return "none" if not x["n"] else f"median {x['median_s']:.0f} s, p90 {x['p90_s']:.0f} s (n {x['n']})"


REPO = "max-physical-lab/stewart-platform-2-0"


def issues(now: datetime, swept: list[dict], prev_open: int | None) -> dict[str, Any]:
    """4: the issue flow of the rolling 24 h and the convergence mode, of the one sweep of the repo's issues (read by number:
    tools/debtreport.sweep). `prev_open` is the open count of the previous saved report (None when none holds it): the rise test's base."""
    since = now - timedelta(hours=24)
    flow = dr.flow(now, swept, dr.close_comments(REPO, dr.not_planned_closes(now, swept)), prev_open)
    return {"by_label": ops.by_label(swept, since), **flow}


def convergence_line(d: dict[str, Any]) -> list[str]:
    """The mode line: CONVERGENCE ON (with every reason) or OFF (with why), or why it cannot be decided."""
    i = d["issues"]
    if unmeasured(i) or unmeasured(i["mode"]):
        return [f"CONVERGENCE: {i if unmeasured(i) else i['mode']}"]
    return [f"CONVERGENCE {i['mode']}: " + "; ".join(i["reasons"])]


def _issues(d: dict[str, Any], prev: dict[str, Any]) -> list[str]:
    i = d["issues"]
    if unmeasured(i):
        return [f"4 Issues: {i}"]
    pi = part(prev, "issues")
    sev = ", ".join(f"{s} {n}" for s, n in i["open_by_severity"].items())
    out = [
        f"4 Issues, rolling {i['window_h']} h: opened {i['opened']}; closed completed {i['completed']}, "
        f"not planned {i['not_planned']}, duplicate {i['duplicate']}, other {i['closed_other']}; "
        f"net (opened - completed) {i['opened'] - i['completed']:+d}",
        f"    open now {i['open']}{delta(i['open'], pi.get('open'), '{:+.0f}')}; by severity: {sev}",
    ]
    if i["high_old"]:
        out.append(f"    severity:high open older than {dr.HIGH_AGE_H} h: {len(i['high_old'])}")
        out += [
            f"      #{h['number']}  open {h['age_h'] // 24} d {h['age_h'] % 24} h  {h['title']}" for h in i["high_old"]
        ]
    else:
        out.append(f"    severity:high open older than {dr.HIGH_AGE_H} h: none")
    if i["high_soon"]:
        out.append(f"    severity:high crossing {dr.HIGH_AGE_H} h in the next {dr.WINDOW_H} h: {len(i['high_soon'])}")
        out += [
            f"      #{h['number']}  open {h['age_h'] // 24} d {h['age_h'] % 24} h, crosses in {h['hours_left']} h  {h['title']}"
            for h in i["high_soon"]
        ]
    else:
        out.append(f"    severity:high crossing {dr.HIGH_AGE_H} h in the next {dr.WINDOW_H} h: none")
    if i["not_planned_closes"]:
        out.append("    not-planned closes, for audit (each with its closing comment):")
        for c in i["not_planned_closes"]:
            out.append(f"      #{c['number']}  {c['title']}")
            body = c["comment"]["body"] if c["comment"] else "(no comment at close)"
            out += [f"        | {line}" for line in (body.splitlines() or [""])]
    return [*out, *ops.render_labels(i.get("by_label"))]


def link_stall(root: Path) -> dict[str, Any] | str:
    """8: the REAL link reader's silences of the last 24 h, host/analysis/linkstall.py `daily` (the one implementation) over `root`/links. A
    number only for hub time a stall watch measured: no links/, no REAL hub session, or sessions none of which ran a watch are "not measured"
    with linkstall's own wording, never 0, since a zero there would be the absence of data."""
    if not (root / "links").is_dir():
        return nm(f"no links/ under {root} (felix's link logs were not fetched)")
    d = linkstall.daily(root)
    return d if d["measured"] else nm(linkstall.line(d))


def _link_stall(d: dict[str, Any]) -> list[str]:
    ls = d["link_stall"]
    return ["  link reader (metric 8): " + (ls if unmeasured(ls) else linkstall.line(ls))]


def _waits(d: dict[str, Any], prev: dict[str, Any]) -> list[str]:
    w = d["waits"]
    if unmeasured(w):
        return [f"1 Scheduling wait: {w}"]
    pw = part(prev, "waits")
    return [
        f"1 Scheduling wait: {w['hours']:.0f} task-h over {w['tasks']:,} tasks{delta(w['hours'], pw.get('hours'), '{:+.0f}')}",
        "    top: " + "; ".join(f"{label} {h:.0f} h" for label, h in w["causes"]),
    ]


def history(root: Path, today: str) -> list[dict[str, Any]]:
    """The saved days before `today`, newest first; a file that does not parse is skipped (it must not stop the day's report)."""
    folder = root / "dailyreport"
    if not folder.is_dir():
        return []
    out = []
    for p in sorted((p for p in folder.glob("*.json") if p.stem < today), reverse=True):
        try:
            out.append(json.loads(p.read_text()))
        except ValueError:
            continue
    return out


def previous(root: Path, today: str) -> dict[str, Any]:
    """The newest saved day before `today` that reads back."""
    days = history(root, today)
    return days[0] if days else {}


def render(d: dict[str, Any], prev: dict[str, Any]) -> list[str]:
    """One page: a block per number; `(+x)` is the change from the previous day's file."""
    head = [
        f"Daily report {d['date']} (change vs {prev.get('date', 'no earlier file')}); ran {d['ran_at']}, covers {d['span']['since']} to {d['span']['until']}; trigger {d['trigger']}",
        "",
    ]
    return [
        *head,
        *ops.mac_finding(d["mac_only"]),
        *convergence_line(d),
        *_waits(d, prev),
        *lint_block(d, prev),
        *_issues(d, prev),
        *_link_stall(d),
        *dailyskips.line(d["skips"]),
        *dailycost.line(d["cost_of_change"]),
        *ops.render_cpu(d["suite_cpu"], part(prev, "suite_cpu"), delta),
        *ops.render_mac(d["mac_only"]),
    ]


def collect(root: Path, trigger: str = "manual", earlier: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    now = datetime.now(UTC)
    t = now.timestamp()
    earlier = earlier or []
    swept = measure("the GitHub sweep gave no numbers", lambda: dr.sweep(REPO))  # one sweep: metric 4 and D
    prev_open = part(earlier[0], "issues").get("open") if earlier else None
    local = now.astimezone()  # the day and the times the report shows are the Mac's local ones
    return {
        "date": local.strftime("%Y-%m-%d"),
        "ran_at": local.isoformat(timespec="seconds"),
        "span": {
            "since": (local - timedelta(hours=24)).isoformat(timespec="seconds"),
            "until": local.isoformat(timespec="seconds"),
        },
        "trigger": trigger,
        "state": str(root),
        "waits": measure("`jobdesk waits` gave no numbers", waits),
        "lint": measure("no lint numbers", lambda: lint(t)),
        "issues": measured_from(swept, "the GitHub sweep gave no numbers", lambda: issues(now, swept, prev_open)),
        "link_stall": measure("no link-reader numbers", lambda: link_stall(root)),
        "suite_cpu": measure("no stewart test task in the jobdesk ledger in 24 h", lambda: ops.suite_cpu(t)),
        "mac_only": measure("no Mac-only test runs read", lambda: ops.mac_only(t)),
        "skips": measure(
            "no jobdesk ledger in 24 h", lambda: dailyskips.skips(ops.ledger(), jobdesk_dir() / "output", t - 86400)
        ),
        "cost_of_change": dailycost.collect(
            now,
            swept,
            measure("no jobdesk ledger", lint_runs),
            measure("git gave no tiered-lint commit", tiered_cut),
        ),
    }


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--save", action="store_true", help="write today's numbers to <state>/dailyreport/ (JSON and text)")
    ap.add_argument("--state", help="the state directory (default $SP2_STATE_DIR or ~/sp2-state)")
    ap.add_argument(
        "--trigger",
        choices=("auto", "manual"),
        default="manual",
        help="auto: the scheduled run (launchd through jobdesk)",
    )
    args = ap.parse_args(argv)
    root = state_dir(args.state)
    earlier = history(root, datetime.now(UTC).astimezone().strftime("%Y-%m-%d"))  # the local day collect names
    data = collect(root, args.trigger, earlier)
    lines = render(data, earlier[0] if earlier else {})
    print("\n".join(lines))
    if args.save:
        out = root / "dailyreport"
        out.mkdir(parents=True, exist_ok=True)
        (out / f"{data['date']}.json").write_text(json.dumps(data, indent=1) + "\n")
        (out / f"{data['date']}.txt").write_text("\n".join(lines) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
