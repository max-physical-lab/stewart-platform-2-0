#!/usr/bin/env python3
"""Memory per process of a cloud job: what the box's lane and the batch scheduler charge it (GB), from measured peaks.

  cloud_mem.py est <cmd>                    GB one process of the job holds at its peak (what `lane.sh -m` takes)
  cloud_mem.py learn <cmd> <log>            record the peak the job's log reports (`@@SP2 peak_gb=<GB> p=<n>`, tools/cloud-job.sh)

A job is named by keys found in its command: each `tests/<file>.py`, `-m <module>` after python, `npm run <script>`. The estimate
is the largest over its keys of: the seed table (tools/test-gb.txt, `<key> <GB>` lines: measured process-tree peaks) and what
earlier runs showed (the largest of the last KEEP, plus MARGIN), and for a key with neither SP2_MEM_DEFAULT_GB (2.0: a key nobody has measured is
charged for a sim process, not for a hello world). A run of one key teaches that key exactly; a run of several (a gate over 30
files) only bounds each of them by its own peak, and a bound is used only while the key has no exact run. Learned values live in
design/out/cloud/mem-learned.tsv (SP2_MEM_LEARNED): `<key> <exact|bound> <GB>…`, newest last.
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
    out += [f"-m {m}" for m in re.findall(r"python\S*\s+-m\s+([\w.]+)", cmd)]
    out += [f"npm run {s}" for s in re.findall(r"npm run ([\w:-]+)", cmd)]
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
        if len(w) >= 3 and w[1] in ("exact", "bound"):
            out[(w[0], w[1])] = [float(x) for x in w[2:]]
    return out


def estimate(cmd: str) -> float:
    s, ln = seed(), learned()
    best = 0.0
    for k in keys(cmd) or [""]:
        seen = ln.get((k, "exact")) or ln.get((k, "bound"))
        known = [s[k]] if k in s else []
        known += [max(seen) * MARGIN] if seen else []
        best = max(best, max(known) if known else DEFAULT)
    return best


def learn(cmd: str, log: str) -> float | None:
    m = PEAK.findall(log)
    if not m:
        return None
    gb, procs = float(m[-1][0]), max(int(m[-1][1]), 1)
    per = round(gb / procs, 2)
    ks = keys(cmd)
    kind = "exact" if len(ks) == 1 else "bound"
    table = learned()
    for k in ks:
        table[(k, kind)] = (table.get((k, kind), []) + [per])[-KEEP:]
    LEARNED.parent.mkdir(parents=True, exist_ok=True)
    tmp = LEARNED.with_suffix(".tmp")
    tmp.write_text("".join(f"{k}\t{kd}\t" + "\t".join(f"{v:g}" for v in vs) + "\n" for (k, kd), vs in sorted(table.items())))
    os.replace(tmp, LEARNED)
    return per


def main(argv: list[str]) -> int:
    if len(argv) == 3 and argv[1] == "est":
        print(f"{estimate(argv[2]):.2f}")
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
