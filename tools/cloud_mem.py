#!/usr/bin/env python3
"""Memory per process of a cloud job: what the box's lane and the batch scheduler charge it (GB), from measured peaks.

  cloud_mem.py est <cmd>                    GB one process of the job holds at its peak (what `lane.sh -m` takes)
  cloud_mem.py est-many                     the same for each command on stdin: `<GB>\t<kind>` a line, one process for the lot (kind: below)
  cloud_mem.py learn <cmd> <log>            record the peak the job's log reports (`@@SP2 peak_gb=<GB> p=<n>`, tools/cloud-job.sh)

A job is named by keys found anywhere in its command (so `uv run python -m X …`, `npm run Y`, `SP2_WORKERS=4 npm run Y && … -m X` and
`sh -c '…'` all work): each `tests/<file>.py`, `-m <module>` after python, `npm run <script>`. The estimate is the largest over its keys of
the seed table (tools/test-gb.txt, `<key> <GB>`: measured process-tree peaks) and what earlier runs showed (the largest of the last KEEP,
plus MARGIN); a key with neither is charged SP2_MEM_DEFAULT_GB (2.0: a sim process, not a hello world). A run of ONE key teaches that key
exactly. A run of several keys (a gate over 30 files, `npm run assets && python -m space.audit`) teaches the identical key set exactly
(`set` line) and only BOUNDS each key by the whole run's peak: a bound is used for another multi-key command, NEVER for a job of one
key (it would charge a single tool the peak of everything that ever ran beside it). The kind of an estimate: `measured` (every key
seeded or exact, or the same key set seen), `bound`, `default`; a caller with its own figure (a queued job's --mem) uses it unless
the estimate is `measured`. Learned values live in design/out/cloud/mem-learned.tsv (SP2_MEM_LEARNED):
`<key> <exact|bound|set> <GB>…`, tab-separated, newest last.
"""

import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SEED = Path(os.environ.get("SP2_MEM_SEED", ROOT / "tools" / "test-gb.txt"))
LEARNED = Path(os.environ.get("SP2_MEM_LEARNED", ROOT / "design" / "out" / "cloud" / "mem-learned.tsv"))
DEFAULT = float(os.environ.get("SP2_MEM_DEFAULT_GB", "2.0"))
KEEP = 5
MARGIN = 1.15
PEAK = re.compile(r"@@SP2 peak_gb=([0-9.]+) p=(\d+)")


def keys(cmd: str) -> list[str]:
    out = re.findall(r"tests/[\w./-]+\.py", cmd)
    out += [f"-m {m}" for m in re.findall(r"python[\w.]*(?:\s+-[^m\s]\S*(?:\s+[^-\s]\S*)?)*\s+-m\s+([\w.]+)", cmd)]  # (python3.13 -X dev -m mod)
    out += [f"npm run {s}" for s in re.findall(r"npm\s+run(?:\s+-\S+)*\s+([\w:-]+)", cmd)]  # (npm run --silent x)
    return list(dict.fromkeys(out))


def seed() -> dict[str, float]:
    out: dict[str, float] = {}
    for ln in SEED.read_text().splitlines() if SEED.exists() else []:
        key, _, gb = ln.strip().rpartition(" ")  # (a key may hold a space: `-m space.audit 3.1`)
        if key and not ln.startswith("#"):
            out[key.strip()] = float(gb)
    return out


def learned() -> dict[tuple[str, str], list[float]]:
    out: dict[tuple[str, str], list[float]] = {}
    for ln in LEARNED.read_text().splitlines() if LEARNED.exists() else []:
        w = ln.rstrip("\n").split("\t")  # (tabs: a key may hold a space, `-m timeit`; split() would shear it and the next rewrite would drop the line)
        if len(w) >= 3 and w[1] in ("exact", "bound", "set"):
            out[(w[0], w[1])] = [float(x) for x in w[2:]]
    return out


def set_key(ks: list[str]) -> str:
    return " + ".join(sorted(ks))


def describe(cmd: str) -> tuple[float, str]:
    """(GB per process, kind): the largest over the command's keys; kind measured | bound | default (see the module doc)."""
    s, ln = seed(), learned()
    ks = keys(cmd)
    if len(ks) > 1 and ln.get((set_key(ks), "set")):
        return max(ln[(set_key(ks), "set")]) * MARGIN, "measured"  # this very combination has run before
    best, kinds = 0.0, set()
    for k in ks or [""]:
        known = [s[k]] if k in s else []
        exact = ln.get((k, "exact"))
        known += [max(exact) * MARGIN] if exact else []
        kind = "measured" if known else "default"
        if not known and len(ks) > 1 and ln.get((k, "bound")):  # (a bound serves a multi-key command only)
            known, kind = [max(ln[(k, "bound")]) * MARGIN], "bound"
        best = max(best, max(known) if known else DEFAULT)
        kinds.add(kind)
    return best, "measured" if kinds == {"measured"} else "default" if "default" in kinds else "bound"


def estimate(cmd: str) -> float:
    return describe(cmd)[0]


def learn(cmd: str, log: str) -> float | None:
    m = PEAK.findall(log)
    if not m:
        return None
    gb, procs = float(m[-1][0]), max(int(m[-1][1]), 1)
    per = round(gb / procs, 2)
    ks = keys(cmd)
    kind = "exact" if len(ks) == 1 else "bound"
    table = learned()
    for k, kd in [(k, kind) for k in ks] + ([(set_key(ks), "set")] if len(ks) > 1 else []):
        table[(k, kd)] = (table.get((k, kd), []) + [per])[-KEEP:]
    LEARNED.parent.mkdir(parents=True, exist_ok=True)
    tmp = LEARNED.with_suffix(".tmp")
    tmp.write_text("".join(f"{k}\t{kd}\t" + "\t".join(f"{v:g}" for v in vs) + "\n" for (k, kd), vs in sorted(table.items())))
    os.replace(tmp, LEARNED)
    return per


def main(argv: list[str]) -> int:
    if len(argv) == 3 and argv[1] == "est":
        print(f"{estimate(argv[2]):.2f}")
        return 0
    if len(argv) == 2 and argv[1] == "est-many":
        for ln in sys.stdin.read().splitlines():
            gb, kind = describe(ln)
            print(f"{gb:.2f}\t{kind}")
        return 0
    if len(argv) == 4 and argv[1] == "learn":
        try:
            log = Path(argv[3]).read_text(errors="replace")
        except OSError:
            return 0
        learn(argv[2], log)
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
