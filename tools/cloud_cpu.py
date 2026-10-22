#!/usr/bin/env python3
"""Share of its n that a cloud job really burns, recorded per kind of job like the memory (tools/cloud-batch-cpu.sh measures the box; no admission reads this record).

  cloud_cpu.py learn <cmd> <log>            record the run the job's log reports (`@@SP2 cpu_s=<s> wall_s=<s> p=<n>`, tools/cloud-job.sh): cpu_s / wall_s / p

The keys are the memory's (tools/cloud_mem.py `keys`: `tests/<file>.py`, `-m <module>`, `npm run <script>` found anywhere in the command). A run of ONE key
teaches that key (`exact`); a run of several teaches only that very key set (`set`: a mix says nothing about one of its parts). The last KEEP shares are kept.
Recorded values live in design/out/cloud/cpu-learned.tsv (SP2_CPU_LEARNED): `<key> <exact|set> <share>…`, tab-separated, newest last."""

import os
import re
import sys
from pathlib import Path

from cloud_mem import keys, set_key

ROOT = Path(__file__).resolve().parent.parent
LEARNED = Path(os.environ.get("SP2_CPU_LEARNED", ROOT / "design" / "out" / "cloud" / "cpu-learned.tsv"))
KEEP = 5
RUN = re.compile(r"@@SP2 cpu_s=([0-9.]+) wall_s=(\d+) p=(\d+)")


def learned() -> dict[tuple[str, str], list[float]]:
    out: dict[tuple[str, str], list[float]] = {}
    for ln in LEARNED.read_text().splitlines() if LEARNED.exists() else []:
        w = ln.split("\t")
        if len(w) >= 3 and w[1] in ("exact", "set"):
            out[(w[0], w[1])] = [float(x) for x in w[2:]]
    return out


def learn(cmd: str, log: str) -> float | None:
    m = RUN.findall(log)
    if not m:
        return None
    cpu_s, wall_s, procs = float(m[-1][0]), int(m[-1][1]), int(m[-1][2])
    if wall_s <= 0 or procs <= 0:
        return None
    share = round(min(cpu_s / wall_s / procs, 1.0), 3)  # (a process burns at most one core of its share: threads over-count it, it is the n it was charged)
    ks = keys(cmd)
    if not ks:
        return None  # (a command with no key names no kind of job)
    table = learned()
    for k in [(k, "exact") for k in ks] if len(ks) == 1 else [(set_key(ks), "set")]:
        table[k] = (table.get(k, []) + [share])[-KEEP:]
    LEARNED.parent.mkdir(parents=True, exist_ok=True)
    tmp = LEARNED.with_suffix(".tmp")
    tmp.write_text("".join(f"{k}\t{kd}\t" + "\t".join(f"{v:g}" for v in vs) + "\n" for (k, kd), vs in sorted(table.items())))
    os.replace(tmp, LEARNED)
    return share


def main(argv: list[str]) -> int:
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
