"""The daily debt report (#1028): issues opened and closed in the last N hours per area and per source, and the net lines each zone gained.

    uv run python -I tools/debtreport.py [--hours 24] [--repo max-physical-lab/stewart-platform-2-0] [--ref origin/main]

Issues are read by number, 50 per GraphQL call, to the first all-null batch: the org is flagged, so every issue LIST and search comes back empty
(docs: memory github-flag-2026-12-03). An issue's area is its `area:*` label, else the top folder of the first repo path its body names;
its source is the label that is neither a severity nor an area (`audit-5`, `test-health`, `balance-bench` ...). GitHub carries no per-agent
owner: every issue is opened by the one account, so the source label is the owner that can be told apart.

Net lines are `git diff --numstat` of py/mjs/js between the newest commit older than N hours and --ref, per top folder (data files, such as json
and npz, are not code). The issue flow (metric 4 of the daily report) is here too: `flow` decides the convergence mode from one sweep. The report is plain text; the caller sends it (a session message, a file), this tool opens and changes nothing.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
CODE = (".py", ".mjs", ".js")
BATCH = 50
PATH_RE = re.compile(
    r"`?((?:host|tests|core|space|ident|vision|twin|plant|control|evals|mech|source|bench|hw|web|tools|deploy|docs|firmware|kin|design)/[\w./-]+\.\w+)"
)


def sweep(repo: str) -> list[dict]:
    """Every issue of the repo, by number (a PR number comes back without the Issue fields and is skipped)."""
    owner, name = repo.split("/")
    out: list[dict] = []
    start = 1
    while True:
        want = " ".join(
            f"n{n}:issueOrPullRequest(number:{n}){{...on Issue{{number state stateReason title createdAt closedAt labels(first:12){{nodes{{name}}}} body}}}}"
            for n in range(start, start + BATCH)
        )
        proc = subprocess.run(
            ["gh", "api", "graphql", "-f", f'query=query{{repository(owner:"{owner}",name:"{name}"){{{want}}}}}'],
            capture_output=True,
            text=True,
        )
        if not proc.stdout.strip():
            sys.exit(f"debtreport: gh returned nothing: {proc.stderr[-500:]}")
        found = [v for v in json.loads(proc.stdout)["data"]["repository"].values() if v and v.get("number")]
        out += found
        if not found:  # numbers past the newest come back null
            return out
        start += BATCH


def classify(issue: dict) -> tuple[str, str]:
    """-> (area, source) of one issue."""
    labels = [n["name"] for n in issue["labels"]["nodes"]]
    area = next((x.split(":", 1)[1] for x in labels if x.startswith("area:")), "")
    if not area:
        m = PATH_RE.search(issue.get("body") or "")
        area = m.group(1).split("/")[0] if m else "(no path)"
    source = next((x for x in labels if not x.startswith(("severity:", "area:"))), "(no source)")
    return area, source


def tally(issues: list[dict], since: datetime) -> tuple[Counter, Counter, int]:
    """-> (opened per (area, source), closed per (area, source), open now)."""
    opened: Counter = Counter()
    closed: Counter = Counter()
    for i in issues:
        key = classify(i)
        if datetime.fromisoformat(i["createdAt"]) >= since:
            opened[key] += 1
        if i["closedAt"] and datetime.fromisoformat(i["closedAt"]) >= since:
            closed[key] += 1
    return opened, closed, sum(i["state"] == "OPEN" for i in issues)


def net_lines(ref: str, since: datetime) -> dict[str, tuple[int, int]]:
    """-> {top folder: (added, deleted)} of code files between the newest commit before `since` and ref."""
    base = subprocess.run(
        ["git", "rev-list", "-1", f"--before={since.isoformat()}", ref],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    if not base:
        sys.exit(f"debtreport: {ref} has no commit older than {since:%Y-%m-%d %H:%M}")
    numstat = subprocess.run(
        ["git", "diff", "--numstat", base, ref], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout
    zones: dict[str, list[int]] = {}
    for line in numstat.splitlines():
        add, dele, path = line.split("\t", 2)
        if path.endswith(CODE) and add != "-":
            zone = path.split("/")[0] if "/" in path else "(root)"
            tot = zones.setdefault(zone, [0, 0])
            tot[0] += int(add)
            tot[1] += int(dele)
    return {z: (a, d) for z, (a, d) in zones.items()}


def render(hours: int, opened: Counter, closed: Counter, open_now: int, lines: dict[str, tuple[int, int]]) -> str:
    out = [
        f"Debt report, last {hours} h: issues opened {sum(opened.values())}, closed {sum(closed.values())}, open now {open_now}",
        "",
    ]
    by_area: dict[str, list[int]] = {}
    for kind, counter in ((0, opened), (1, closed)):
        for (area, _), n in counter.items():
            by_area.setdefault(area, [0, 0])[kind] += n
    out.append(f"{'area':<14}{'opened':>7}{'closed':>7}")
    out += [f"{a:<14}{o:>7}{c:>7}" for a, (o, c) in sorted(by_area.items(), key=lambda kv: -kv[1][0])]
    by_src: dict[str, list[int]] = {}
    for kind, counter in ((0, opened), (1, closed)):
        for (_, src), n in counter.items():
            by_src.setdefault(src, [0, 0])[kind] += n
    out += ["", f"{'source (owner)':<22}{'opened':>7}{'closed':>7}"]
    out += [f"{s:<22}{o:>7}{c:>7}" for s, (o, c) in sorted(by_src.items(), key=lambda kv: -kv[1][0])]
    out += ["", f"{'zone (py/mjs/js)':<18}{'added':>8}{'deleted':>8}{'net':>8}"]
    for z, (a, d) in sorted(lines.items(), key=lambda kv: -(kv[1][0] - kv[1][1])):
        out.append(f"{z:<18}{a:>8}{d:>8}{a - d:>+8}")
    total_a, total_d = sum(a for a, _ in lines.values()), sum(d for _, d in lines.values())
    out.append(f"{'total':<18}{total_a:>8}{total_d:>8}{total_a - total_d:>+8}")
    return "\n".join(out)


WINDOW_H = 24
HIGH_AGE_H = 72
SEVERITIES = ("high", "mid", "low", "none")
CLOSE_GRACE_S = 300  # a closing comment is posted at most this long after the close


def severity(issue: dict) -> str:
    labels = [n["name"] for n in issue["labels"]["nodes"]]
    return next((x.split(":", 1)[1] for x in labels if x.startswith("severity:")), "none")


def _at(stamp: str) -> datetime:
    return datetime.fromisoformat(stamp)


def close_comments(repo: str, closes: list[dict]) -> dict[int, dict[str, str] | None]:
    """The closing comment of each issue in `closes` ({number, closedAt}): the newest comment posted at most CLOSE_GRACE_S after the close,
    or None when there is none. Read by number, BATCH per call; a failed gh call exits the process (the caller says so)."""
    owner, name = repo.split("/")
    closed_at = {c["number"]: _at(c["closedAt"]) for c in closes}
    numbers = sorted(closed_at)
    out: dict[int, dict[str, str] | None] = {}
    for start in range(0, len(numbers), BATCH):
        chunk = numbers[start : start + BATCH]
        want = " ".join(
            f"n{n}:issueOrPullRequest(number:{n}){{...on Issue{{number comments(last:10){{nodes{{body createdAt}}}}}}}}"
            for n in chunk
        )
        proc = subprocess.run(
            ["gh", "api", "graphql", "-f", f'query=query{{repository(owner:"{owner}",name:"{name}"){{{want}}}}}'],
            capture_output=True,
            text=True,
        )
        if not proc.stdout.strip():
            sys.exit(f"dailyflow: gh returned nothing: {proc.stderr[-500:]}")
        for v in json.loads(proc.stdout)["data"]["repository"].values():
            if not v or "number" not in v:  # a PR number comes back without the Issue fields
                continue
            limit = closed_at[v["number"]] + timedelta(seconds=CLOSE_GRACE_S)
            posted = [c for c in v["comments"]["nodes"] if _at(c["createdAt"]) <= limit]
            out[v["number"]] = {"body": posted[-1]["body"], "at": posted[-1]["createdAt"]} if posted else None
    return out


def not_planned_closes(now: datetime, issues: list[dict]) -> list[dict[str, str]]:
    """The not-planned closes of the rolling window, as {number, closedAt}: the input of close_comments."""
    since = now - timedelta(hours=WINDOW_H)
    return [
        {"number": i["number"], "closedAt": i["closedAt"]}
        for i in issues
        if i["closedAt"] and _at(i["closedAt"]) >= since and i.get("stateReason") == "NOT_PLANNED"
    ]


def _high_old(now: datetime, open_now: list[dict]) -> list[dict[str, Any]]:
    """The open severity:high issues older than HIGH_AGE_H, oldest first, with their age in hours."""
    old = now - timedelta(hours=HIGH_AGE_H)
    picked = sorted(
        (i for i in open_now if severity(i) == "high" and _at(i["createdAt"]) < old), key=lambda i: i["createdAt"]
    )
    return [
        {"number": i["number"], "title": i["title"], "age_h": int((now - _at(i["createdAt"])).total_seconds() // 3600)}
        for i in picked
    ]


def _high_soon(now: datetime, open_now: list[dict]) -> list[dict[str, Any]]:
    """The open severity:high issues that pass HIGH_AGE_H within WINDOW_H, oldest first: aged over HIGH_AGE_H - WINDOW_H h and at most
    HIGH_AGE_H h (so not yet in _high_old), with their age and the hours left until they pass HIGH_AGE_H."""
    old = now - timedelta(hours=HIGH_AGE_H)
    not_yet = now - timedelta(hours=HIGH_AGE_H - WINDOW_H)
    picked = sorted(
        (i for i in open_now if severity(i) == "high" and old <= _at(i["createdAt"]) < not_yet),
        key=lambda i: i["createdAt"],
    )
    return [
        {
            "number": i["number"],
            "title": i["title"],
            "age_h": int((now - _at(i["createdAt"])).total_seconds() // 3600),
            "hours_left": int((_at(i["createdAt"]) + timedelta(hours=HIGH_AGE_H) - now).total_seconds() // 3600),
        }
        for i in picked
    ]


def _mode(opened: int, completed: int, open_n: int, high_old_n: int, prev_open: int | None) -> tuple[str, list[str]]:
    """The convergence mode: ON when completed < opened, or the open count rose since the previous report, or a high is older than HIGH_AGE_H;
    otherwise OFF, with why. Without the previous open count a rise cannot be ruled out, and the mode says so."""
    on = []
    if completed < opened:
        on.append(f"completed {completed} < opened {opened}")
    if prev_open is not None and open_n > prev_open:
        on.append(f"open rose {prev_open} -> {open_n}")
    if high_old_n:
        on.append(f"{high_old_n} severity:high open issue(s) older than {HIGH_AGE_H} h")
    if on:
        return "ON", on
    if prev_open is None:
        return "not measured: no earlier saved report holds the open count, so a rise cannot be ruled out", []
    return "OFF", [
        f"completed {completed} >= opened {opened}, open did not rise, "
        f"no severity:high open issue older than {HIGH_AGE_H} h"
    ]


def flow(
    now: datetime,
    issues: list[dict],
    comments: dict[int, dict[str, str] | None],
    prev_open: int | None,
) -> dict[str, Any]:
    """The rolling WINDOW_H flow and the mode. `comments` holds the closing comment of each not-planned close (close_comments); `prev_open` is
    the open count of the previous saved report, None when no earlier report holds it."""
    since = now - timedelta(hours=WINDOW_H)
    opened = [i for i in issues if _at(i["createdAt"]) >= since]
    closed = [i for i in issues if i["closedAt"] and _at(i["closedAt"]) >= since]
    reason = Counter(i.get("stateReason") for i in closed)
    open_now = [i for i in issues if i["state"] == "OPEN"]
    by_sev = Counter(severity(i) for i in open_now)
    high_old = _high_old(now, open_now)
    high_soon = _high_soon(now, open_now)
    not_planned = sorted((i for i in closed if i.get("stateReason") == "NOT_PLANNED"), key=lambda i: i["number"])
    mode, why = _mode(len(opened), reason["COMPLETED"], len(open_now), len(high_old), prev_open)
    return {
        "window_h": WINDOW_H,
        "opened": len(opened),
        "completed": reason["COMPLETED"],
        "not_planned": reason["NOT_PLANNED"],
        "duplicate": reason["DUPLICATE"],
        "closed_other": len(closed) - reason["COMPLETED"] - reason["NOT_PLANNED"] - reason["DUPLICATE"],
        "open": len(open_now),
        "open_by_severity": {s: by_sev.get(s, 0) for s in SEVERITIES},
        "high_old": high_old,
        "high_soon": high_soon,
        "not_planned_closes": [
            {"number": i["number"], "title": i["title"], "comment": comments.get(i["number"])} for i in not_planned
        ],
        "mode": mode,
        "reasons": why,
    }


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--hours", type=int, default=24)
    ap.add_argument("--repo", default="max-physical-lab/stewart-platform-2-0")
    ap.add_argument("--ref", default="origin/main")
    args = ap.parse_args(argv)
    since = datetime.now(UTC) - timedelta(hours=args.hours)
    opened, closed, open_now = tally(sweep(args.repo), since)
    print(render(args.hours, opened, closed, open_now, net_lines(args.ref, since)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
