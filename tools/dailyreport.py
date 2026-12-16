"""The daily report: the eight numbers that say whether work is getting smoother (#1028), each read from its own source, each with its change
from the previous day. A number whose source does not exist yet says so ("not yet measured") and stays in the report.

    uv run python -I tools/dailyreport.py [--save] [--state DIR]      (the cards come from felix through `jobdesk dailycards`; --state DIR reads DIR's)

  1 scheduling wait      `jobdesk waits --hours 24`: task-hours waited and the three biggest causes
  2 push retries        `jobdesk land` (not built: not yet measured)
  3 lint time-to-failure  the run records (design/out/estimates, both Macs): median and p90 of the failed `tools/lint.sh` runs of the last 24 h
  4 issue net change     issues opened and closed, read by number (tools/debtreport.py)
  5 program size         lines per zone and its budget left (tools/complexity_gate.py), net lines of the last 24 h per zone
  6 REAL scorecard       the newest `bench.card report -o <state>/card/NAME.json`: per ball, the front and its trials, with the file's date
  7 agentbench           <state>/agentbench/index.jsonl: the newest graded agent run per task and machine (the index keeps the total only),
                         and the graded agent trials on the real machine per day, with the inconclusive ones
  8 REAL link reader     `host.analysis.linkstall` (the one implementation): silences of the link reader of 250 ms or more, per hub hour, the longest

`--save` writes today's numbers to <state>/dailyreport/DATE.json; the change column compares with the newest earlier file there. The state
directory is $SP2_STATE_DIR (default ~/sp2-state). The report is text; the caller sends it, this tool changes nothing else."""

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
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from core import storage
from host.analysis import linkstall
from tools import dailyops as ops
from tools import debtreport as dr
from tools.dailysize import size

NOT_YET = "not yet measured"


def state_dir(arg: str | None) -> Path:
    return Path(arg or os.environ.get("SP2_STATE_DIR") or Path.home() / "sp2-state")


def run(*cmd: str) -> str | None:
    proc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
    return proc.stdout if proc.returncode == 0 else None


def waits() -> dict[str, Any] | None:
    """1: `jobdesk waits --hours 24` -> {tasks, hours, causes: [[label, hours], x3]}."""
    out = run("jobdesk", "waits", "--hours", "24")
    head = re.search(r"(\d+) tasks ended in the last \d+ h; they waited ([\d.]+) task-hours", out or "")
    if not out or not head:
        return None
    causes = []
    for line in out.split("by kind of work")[0].splitlines():
        m = re.match(r"\s+([\d.]+) h\s+\d+%\s+(.+)", line)
        if m:
            causes.append([m.group(2).strip(), float(m.group(1))])
    return {"tasks": int(head.group(1)), "hours": float(head.group(2)), "causes": causes[:3]}


def land() -> dict[str, Any] | None:
    """2: `jobdesk land --report --hours 24` -> {asked, landed, rejected, wait_median_s, wait_p90_s, gate_runs, redone}."""
    out = run("jobdesk", "land", "--report", "--hours", "24")
    head = re.search(r"(\d+) asked, (\d+) landed, (\d+) not", out or "")
    if not out or not head:
        return None
    wait = re.search(r"wait: median (\d+) s, p90 (\d+) s", out)
    gate = re.search(r"gate runs (\d+) for (\d+) landed; pushes redone (\d+)", out)
    return {
        "asked": int(head.group(1)),
        "landed": int(head.group(2)),
        "rejected": int(head.group(3)),
        "wait_median_s": int(wait.group(1)) if wait else None,
        "wait_p90_s": int(wait.group(2)) if wait else None,
        "gate_runs": int(gate.group(1)) if gate else None,
        "redone": int(gate.group(3)) if gate else None,
    }


def land_block(d: dict[str, Any], prev: dict[str, Any]) -> list[str]:
    n, pn = d["land"], prev.get("land") or {}
    if n is None:
        return ["2 Push-to-main retries: " + NOT_YET + " (no `jobdesk land --report`)"]
    wait = "" if n["wait_median_s"] is None else f", wait median {n['wait_median_s']} s, p90 {n['wait_p90_s']} s"
    redone = (
        ""
        if n["redone"] is None
        else f"; pushes redone {n['redone']}{delta(n['redone'], pn.get('redone'), '{:+.0f}')}, gate runs {n['gate_runs']}"
    )
    return [f"2 Landing: {n['asked']} asked, {n['landed']} landed, {n['rejected']} not{wait}{redone}"]


def estimate_dir() -> Path:
    if os.environ.get("SP2_ESTIMATE_DIR"):
        return Path(os.environ["SP2_ESTIMATE_DIR"])
    common = run("git", "rev-parse", "--path-format=absolute", "--git-common-dir")
    return (
        Path(common.strip()).parent / "design" / "out" / "estimates"
        if common
        else ROOT / "design" / "out" / "estimates"
    )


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
    """The `tools/lint.sh` rows of the jobdesk ledger that carry a finish time, a return code and the run seconds (queue wait is not in `run_s`)."""
    try:
        rows = [json.loads(line) for line in (jobdesk_dir() / "ledger.jsonl").read_text().splitlines() if line.strip()]
    except (OSError, ValueError):
        return []
    return [r for r in rows if str(r.get("key", "")).endswith("tools/lint.sh") and {"at", "rc", "run_s"} <= r.keys()]


def failure_tier(token: str, tiers: dict[str, int]) -> str:
    """Which tier a failed run stopped at ("1" / "2"), or "other": a stage of an older lint.sh (not in the current table) or no log."""
    found = [tiers[n] for n in failed_stages(token) if n in tiers]
    return str(max(found)) if found and max(found) in (1, 2) else "other"


def secs(rows: list[dict[str, Any]], failed: bool) -> list[float]:
    return [float(r["run_s"]) for r in rows if (r["rc"] != 0) == failed]


def lint(now: float) -> dict[str, Any] | None:
    """3: `tools/lint.sh` runs of the last 24 h from the jobdesk ledger (run seconds, queue wait excluded): the failure rate; the failed runs by the tier
    that stopped them (1: ruff/format/complexity/env, 2: rules/types) with median and p90; passing runs; and the runs before #1031 for comparison."""
    runs = lint_runs()
    cut = run("git", "log", "-1", "--format=%ct", TIERED_SINCE)
    cut_at = float(cut) if cut and cut.strip().isdigit() else None
    last = [r for r in runs if r["at"] >= now - 86400]
    if not last or cut_at is None:
        return None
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


def issues(now: datetime) -> dict[str, Any]:
    """4: opened, closed and open now."""
    swept, since = dr.sweep("max-physical-lab/stewart-platform-2-0"), now - timedelta(hours=24)
    opened, closed, open_now = dr.tally(swept, since)
    return {
        "opened": sum(opened.values()),
        "closed": sum(closed.values()),
        "open": open_now,
        "by_label": ops.by_label(swept, since),
    }


KEEP_FILES = 8  # per machine, newest first


def local_cards(root: Path) -> list[tuple[str, float, str]]:
    """(name, mtime, text) of the newest card files under <state>/card and, where retention moved some, the same folder on the offload disk
    (core/storage.twins: the one storage owner knows both disks; this report does not know where a file is)."""
    folder = root / "card"
    by_name: dict[str, Path] = {}
    for d in [
        folder,
        *storage.twins(folder, state=root),
    ]:  # the state dir first: its file is the one read when both disks hold the name
        for p in d.glob("*.json") if d.is_dir() else []:
            by_name.setdefault(p.name, p)
    newest = sorted(by_name.values(), key=lambda p: p.stat().st_mtime, reverse=True)[:KEEP_FILES]
    return [(p.name, p.stat().st_mtime, p.read_text()) for p in newest]


def card_groups(texts: list[tuple[str, float, str]]) -> dict[str, dict[str, Any]]:
    """Per ball group the REAL front with each variant's trials, from each file (the newest first); a group that two files score (two sources of one
    ball) is listed once per file, named `group @ file`. A file that does not parse is skipped."""
    per_file: list[tuple[str, dict[str, Any]]] = []
    for name, _, text in texts:
        try:
            doc = json.loads(text)
            cells, checks = doc["card"], doc["checks"]
            found = {
                g: {
                    "front": checks[g]["real"]["front"]["front"],
                    "trials": {v: by["real"][v]["trials"] for v in by["real"]},
                    "file": name,
                }
                for g, by in cells.items()
                if "real" in by
            }
        except (ValueError, KeyError, TypeError):
            continue
        per_file.append((name, found))
    seen = [g for _, found in per_file for g in found]
    groups: dict[str, dict[str, Any]] = {}
    for name, found in per_file:
        for g, v in found.items():
            groups.setdefault(g if seen.count(g) == 1 else f"{g} @ {name.removesuffix('.json')}", v)
    return groups


CARDS_TAG = "dailyreport-cards "  # the line `--cards-here` prints: the tag, then the JSON of local_cards


def fetch_cards() -> list[tuple[str, float, str]] | None:
    """The cards where they live: felix's state (and its offload disk, which only felix's storage owner knows, #1052). `jobdesk dailycards` is a task
    that needs felix, so jobdesk places it (the other numbers read oscar's ledgers, which felix does not hold: a whole report on felix loses them)."""
    for line in reversed((run("jobdesk", "dailycards") or "").splitlines()):
        if line.startswith(CARDS_TAG):
            return [(n, float(m), t) for n, m, t in json.loads(line[len(CARDS_TAG) :])]
    return None


def card(root: Path, found: list[tuple[str, float, str]] | None = None) -> dict[str, Any] | None:
    """6: the newest card files (`bench.card report -o <state>/card/NAME.json`), per ball group the REAL front and each variant's trials: `found`
    (fetch_cards), else the ones under `root`."""
    found = local_cards(root) if found is None else found
    groups = card_groups(found)
    if not groups:
        return None
    newest = max((c[1] for c in found), default=None)
    return {
        "files": sorted({v["file"] for v in groups.values()}),
        "date": datetime.fromtimestamp(newest).strftime("%m-%d") if newest else "?",
        "groups": groups,
    }


def bench(root: Path) -> dict[str, Any] | None:
    """7: the newest graded agent run per task and machine from the index: {task/machine: {total, date}}."""
    index = Path(os.environ.get("AGENTBENCH_KEPT") or root / "agentbench") / "index.jsonl"
    if not index.exists():
        return None
    latest: dict[str, dict] = {}
    for line in index.read_text().splitlines():
        r = json.loads(line) if line.strip() else {}
        if r.get("purpose") == "grade" and r.get("who") == "agent" and r.get("total") is not None:
            ax = {k: v for k, v in (r.get("axes") or {}).items() if k != "backfilled"}
            latest[f"{r['task']}/{r['machine']}"] = {
                "total": r["total"],
                "date": time.strftime("%m-%d", time.localtime(r["at"])),
                "axes": ax or None,
            }
    return latest or None


REAL_DAYS = 7  # days of the real-trial count the report shows, today first


def real_per_day(root: Path, now: float | None = None) -> dict[str, dict[str, int]] | None:
    """7: the graded agent trials on the real machine per local calendar day: {day: {trials, inconclusive}}, the last REAL_DAYS days (a day with none: 0).
    A trial that did not count (no ball on the plate, the bench busy) is not graded, so it has no row; an older row has no `purpose` and is not counted."""
    index = Path(os.environ.get("AGENTBENCH_KEPT") or root / "agentbench") / "index.jsonl"
    if not index.exists():
        return None
    now = time.time() if now is None else now
    days = {
        time.strftime("%Y-%m-%d", time.localtime(now - 86400 * k)): {"trials": 0, "inconclusive": 0}
        for k in range(REAL_DAYS)
    }
    for line in index.read_text().splitlines():
        r = json.loads(line) if line.strip() else {}
        if r.get("machine") == "real" and r.get("who") == "agent" and r.get("purpose") == "grade":
            day = days.get(time.strftime("%Y-%m-%d", time.localtime(r["at"])))
            if day is not None:
                day["trials"] += 1
                day["inconclusive"] += bool(r.get("inconclusive"))
    return days


def delta(now: float | None, before: float | None, fmt: str = "{:+.1f}") -> str:
    return "" if now is None or before is None else f" ({fmt.format(now - before)})"


def previous(root: Path, today: str) -> dict[str, Any]:
    files = (
        sorted(p for p in (root / "dailyreport").glob("*.json") if p.stem < today)
        if (root / "dailyreport").is_dir()
        else []
    )
    return json.loads(files[-1].read_text()) if files else {}


def _waits(d: dict[str, Any], prev: dict[str, Any]) -> list[str]:
    w, pw = d["waits"], prev.get("waits") or {}
    if not w:
        return ["1 Scheduling wait: " + NOT_YET]
    return [
        f"1 Scheduling wait: {w['hours']:.0f} task-h over {w['tasks']:,} tasks{delta(w['hours'], pw.get('hours'), '{:+.0f}')}",
        "    top: " + "; ".join(f"{label} {h:.0f} h" for label, h in w["causes"]),
    ]


def _sec(x: dict[str, Any]) -> str:
    return "none" if not x["n"] else f"median {x['median_s']:.0f} s, p90 {x['p90_s']:.0f} s (n {x['n']})"


def lint_block(d: dict[str, Any], prev: dict[str, Any]) -> list[str]:
    lt, pl = d["lint"], prev.get("lint") or {}
    if lt is None:
        return ["3 Lint time-to-failure: " + NOT_YET + " (no lint run in the jobdesk ledger)"]
    out = [
        f"3 Lint: {lt['failed']} of {lt['runs']} runs failed in 24 h; since #1031 ({lt['new_runs']} runs) a pass takes {_sec(lt['passed'])}"
    ]
    for k, label in (("tier1", "tier 1 (ruff, format, complexity, env)"), ("tier2", "tier 2 (rules, types)")):
        before = ((pl.get(k) or {}).get("median_s"), lt[k]["median_s"])
        out.append(f"    {label}: {_sec(lt[k])}{delta(before[1], before[0], '{:+.0f}')}")
    if lt["other"]:
        out.append(
            f"    {lt['other']} failed runs stopped at a stage of no current tier (older stage name) or left no log"
        )
    if lt["before"]["n"]:
        out.append(f"    before #1031: a failure took {_sec(lt['before'])}; a pass {_sec(lt['before_passed'])}")
    return out


def _issues(d: dict[str, Any], prev: dict[str, Any]) -> list[str]:
    i, pi = d["issues"], prev.get("issues") or {}
    return [
        f"4 Issues: opened {i['opened']}, closed {i['closed']}, net {i['opened'] - i['closed']:+d}; open now {i['open']}{delta(i['open'], pi.get('open'), '{:+.0f}')}"
    ]


def _size(d: dict[str, Any], prev: dict[str, Any]) -> list[str]:
    s, ps = d["size"], prev.get("size") or {}
    if s is None:
        return ["5 Program size: " + NOT_YET]
    out = []
    for z in s["lines"]:
        pn = (ps.get("lines") or {}).get(z)
        left = (
            f"{s['left'][z]:,} statements, {s['stmts']:,} statements in all, {s['tests_used']:.0%} of the window's allowance used"
            if z == "tests"
            else f"{s['left'][z]:,}"
        )
        out.append(
            f"5 {z}/: {s['lines'][z]:,} lines{delta(s['lines'][z], pn, '{:+,.0f}')}, budget left {left}, net 24 h {s['net'].get(z, 0):+,}"
        )
    return [
        *out,
        "    other zones, net 24 h: " + ", ".join(f"{z} {n:+,}" for z, n in s["net"].items() if z not in s["lines"]),
    ]


def _card(d: dict[str, Any], prev: dict[str, Any]) -> list[str]:
    c = d["card"]
    if not c:
        return ["6 REAL scorecard: " + NOT_YET + f" (no card file in {d['state']}/card, nor on the other Macs)"]
    pg = (prev.get("card") or {}).get("groups") or {}
    out = [f"6 REAL scorecard: {len(c['groups'])} ball groups from {len(c['files'])} card files"]
    for g, v in c["groups"].items():
        changed = (
            ""
            if g not in pg
            else (" (front unchanged)" if pg[g]["front"] == v["front"] else f" (front was {', '.join(pg[g]['front'])})")
        )
        out.append(
            f"    {g}: front {', '.join(v['front'])}; trials "
            + ", ".join(f"{k} {n}" for k, n in v["trials"].items())
            + changed
        )
    return out


AXIS_LABELS = (("correct", "correct"), ("calls_pts", "calls"), ("bytes_pts", "bytes"), ("failed_pts", "failed"))


def _axes(ax: dict[str, Any] | None, pax: dict[str, Any] | None) -> str:
    """The per-axis points of one run (the index row's `axes`), each with its change from the previous day's run of the same task."""
    if not ax:
        return "; per axis: not yet measured (an older row without axes)"
    parts = [
        f"{label} {ax[key]}{delta(ax[key], (pax or {}).get(key), '{:+.0f}')}"
        for key, label in AXIS_LABELS
        if ax.get(key) is not None
    ]
    return (
        "; "
        + ", ".join(parts)
        + (f", violations {ax['violations']}" if ax.get("violations") else "")
        + (f", {ax['secs']:.0f} s" if ax.get("secs") is not None else "")
    )


def _bench(d: dict[str, Any], prev: dict[str, Any]) -> list[str]:
    b, pb = d["bench"], prev.get("bench") or {}
    if not b:
        return ["7 agentbench: " + NOT_YET]
    head = "7 agentbench: newest graded agent run per task and machine (total, then points per axis)"
    return [head] + [
        f"    {k}: {r['total']} ({r['date']}){delta(r['total'], (pb.get(k) or {}).get('total'))}{_axes(r.get('axes'), (pb.get(k) or {}).get('axes'))}"
        for k, r in b.items()
    ]


def _real_trials(d: dict[str, Any]) -> list[str]:
    days = d.get("real_trials")
    if not days:
        return ["  real trials per day: " + NOT_YET]
    shown = ", ".join(
        f"{day[5:]} {v['trials']}" + (f" ({v['inconclusive']} inconclusive)" if v["inconclusive"] else "")
        for day, v in days.items()
    )
    return ["    real trials per day (graded agent runs on the real machine, today first): " + shown]


def link_stall(root: Path) -> dict[str, Any] | None:
    """8: the REAL link reader's silences of the last 24 h (host/analysis/linkstall.py `daily`, the one implementation); None: its logs could not be read."""
    try:
        return linkstall.daily(root)
    except (OSError, ValueError, KeyError) as e:
        print(f"dailyreport: link stall not read: {type(e).__name__}: {e}", file=sys.stderr)
        return None


def _link_stall(d: dict[str, Any]) -> list[str]:
    ls = d.get("link_stall")
    return ["  link reader (metric 8): " + (NOT_YET if ls is None else linkstall.line(ls))]


def render(d: dict[str, Any], prev: dict[str, Any]) -> list[str]:
    """One page: a block per number; `(+x)` is the change from the previous day's file."""
    head = [f"Daily report {d['date']} (change vs {prev.get('date', 'no earlier file')})", ""]
    return [
        *head,
        *_waits(d, prev),
        *land_block(d, prev),
        *lint_block(d, prev),
        *_issues(d, prev),
        *ops.render_labels((d["issues"] or {}).get("by_label")),
        *_size(d, prev),
        *_card(d, prev),
        *_bench(d, prev),
        *_real_trials(d),
        *_link_stall(d),
        *ops.render_cpu(d.get("suite_cpu"), prev.get("suite_cpu"), delta),
        *ops.render_felix(d.get("felix_out_of_pool")),
    ]


def collect(root: Path, cards: list[tuple[str, float, str]] | None = None) -> dict[str, Any]:
    now = datetime.now(UTC)
    return {
        "date": now.strftime("%Y-%m-%d"),
        "state": str(root),
        "waits": waits(),
        "land": land(),
        "lint": lint(now.timestamp()),
        "issues": issues(now),
        "size": size(now),
        "card": card(root, cards),
        "bench": bench(root),
        "real_trials": real_per_day(root),
        "link_stall": link_stall(root),
        "suite_cpu": ops.suite_cpu(now.timestamp()),
        "felix_out_of_pool": ops.pool_exit(now.timestamp()),
    }


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--save", action="store_true", help="write today's numbers to <state>/dailyreport/DATE.json")
    ap.add_argument(
        "--state",
        help="the state directory (default $SP2_STATE_DIR or ~/sp2-state); with it the cards are read there too",
    )
    ap.add_argument(
        "--cards-here",
        action="store_true",
        help="print this Mac's newest card files as one tagged JSON line (the task `jobdesk dailycards` runs on felix)",
    )
    args = ap.parse_args(argv)
    root = state_dir(args.state)
    if args.cards_here:
        found = local_cards(root)
        print(CARDS_TAG + json.dumps(found))
        return 0 if found else 1
    data = collect(root, local_cards(root) if args.state else fetch_cards() or [])
    print("\n".join(render(data, previous(root, data["date"]))))
    if not data[
        "card"
    ]:  # a report with a hole is not one to file: it fails and saves nothing, so tomorrow's change column does not compare with it
        print(
            f"dailyreport: no REAL card found ({'in ' + str(root) + '/card' if args.state else 'felix did not answer `jobdesk dailycards`, or holds none'}); nothing saved",
            file=sys.stderr,
        )
        return 1
    if args.save:
        (root / "dailyreport").mkdir(parents=True, exist_ok=True)
        (root / "dailyreport" / f"{data['date']}.json").write_text(json.dumps(data, indent=1) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
