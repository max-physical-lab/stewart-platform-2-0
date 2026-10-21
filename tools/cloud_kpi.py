"""What a cloud batch bought and what it did with it: one KPI record per batch (design/out/cloud/kpi.jsonl) and the human block of
its summary. Stdlib only. Everything is derived from what a batch leaves behind, so an old batch can be replayed:

  <bdir>/<id>.t0 / .exit / .log   job start (epoch s), "<rc> <wall s> <status>", the cloud-run output (`@@SP2` lines: where the wall went)
  <bdir>/starts                   "<id> <n> <cmd> busy=<n>" in start order (new batches; else n comes from the queue files)
  <bdir>/meta                     key=value: t_start t_end nvcpu slots rate interrupted idle_work_slot_s mem_blocked_s gate_held_s over_starts opp_starts opp_kills opp_stops opp_lost_s opp_lost_low_s opp_lost_oom_s stall_kills stall_saves queued_s lowload_s (new batches; a replay infers them)
  <bdir>/cpu.log                  "<t> <busy jiffies> <total jiffies>": the scheduler's own readings of the box's CPU counters (tools/cloud-batch-cpu.sh)
  the queue: <base>.journal (tools/cloud-queue.sh: add ts = when the job was queued) or the old <base>.tsv / <base>.done.tsv
  design/out/cloud/usage/*.jsonl  the box's sampler: cores busy, memory, per-job cores and GB every few seconds

  record <bdir> [--out kpi.jsonl] [--queue base]    append the KPI line, print the text block
  replay [<bdir>] [--queue base] [--usage f] [--vcpu n] [--rate $/h] [--json]    the same for a batch dir that has no meta

Capacity terms: the box's vCPUs are what is bought (bought_vcpu_h, cost); slots (1.25 x vCPU) are what the scheduler hands out.
useful / failed = the box's CPU (cpu_busy) the done / the failed and stalled jobs burned, shared out by their slot-time (n x wall): never more
than the box (the scheduler runs up to 96 slots on 32 vCPUs, time-sliced, so n x wall itself read 183 % of the box in r5); with no CPU
samples, n x wall scaled down to the box when the slots outran it. top_waste is the biggest of four shares of the box's
capacity: no_work (slots nobody held), held_idle (held but not burning CPU), failed, overhead (ship, setup, publish, copy-back)."""

import argparse
import calendar
import glob
import json
import re
import sys
import time
from pathlib import Path
from typing import Any

TOP = Path(__file__).resolve().parent.parent
RATE = 0.673  # $/h (tools/cloud-state.sh CLOUD_RATE)
KEYS = ("boot", "ship", "setup", "publish", "back")


def read_kv(path):
    out = {}
    if Path(path).is_file():
        for ln in Path(path).read_text().splitlines():
            k, _, v = ln.partition("=")
            out[k.strip()] = v.strip()
    return out


def load_queue(base):
    """{id: {n, est, owner, added}} from the journal, else the old tsv files (no queue time there)."""
    jobs = {}
    j = Path(f"{base}.journal")
    if j.is_file():
        for ln in j.read_text().splitlines():
            f = ln.split("\t")
            if len(f) > 7 and f[1] == "add":
                jobs[f[2]] = {"owner": f[3], "n": int(f[5]), "est": int(f[6]), "added": int(f[0]) or None}
    for suffix in (".tsv", ".done.tsv", ".tsv.imported", ".done.tsv.imported"):
        p = Path(f"{base}{suffix}")
        if p.is_file():
            for ln in p.read_text().splitlines():
                f = ln.split("\t")
                if len(f) > 4 and not ln.startswith("#") and f[3].isdigit():
                    jobs.setdefault(f[0], {"owner": f[1], "n": int(f[3]), "est": int(f[4]) if f[4].isdigit() else 0, "added": None})
    return jobs


def load_usage(paths, t0, t1):
    rows = []
    for p in paths:
        for ln in Path(p).read_text().splitlines():
            try:
                s = json.loads(ln)
            except ValueError:
                continue
            if t0 <= s.get("t", 0) <= t1:
                rows.append(s)
    return rows


def measured_busy(path):
    """Mean busy share (%) of the box over the scheduler's own CPU readings (cpu.log): the counters' growth, a reading that went back (the box restarted) skipped."""
    rows = []
    try:
        rows = [tuple(int(x) for x in ln.split()[:3]) for ln in Path(path).read_text().splitlines() if len(ln.split()) >= 3]
    except (OSError, ValueError):
        pass
    busy = total = 0
    for (_, b0, c0), (_, b1, c1) in zip(rows, rows[1:]):
        if b1 >= b0 and c1 > c0:
            busy, total = busy + b1 - b0, total + c1 - c0
    return 100 * busy / total if total else None


def mean_load(path):
    """Mean loadavg (the kernel's 60 s mean of runnable processes; cpu.log's 6th column, x 100) over the scheduler's readings, or None."""
    try:
        v = [int(ln.split()[5]) for ln in Path(path).read_text().splitlines() if len(ln.split()) >= 6]
    except (OSError, ValueError):
        return None
    return sum(v) / len(v) / 100 if v else None


def log_times(path):
    t = {}
    try:
        text = Path(path).read_text(errors="replace")
    except OSError:
        return t
    for m in re.finditer(r"@@SP2 (?:times )?((?:\w+=\d+ ?)+)", text):
        for k, v in re.findall(r"(\w+)=(\d+)", m.group(1)):
            t[k] = int(v)
    return t


def stamp_epoch(name):
    m = re.search(r"batch-(\d{8}T\d{6})Z", name)
    return calendar.timegm(time.strptime(m.group(1), "%Y%m%dT%H%M%S")) if m else None


def analyze(bdir, queue=None, usage=None, vcpu=None, rate=None):
    bdir = Path(bdir)
    meta = read_kv(bdir / "meta")
    q = load_queue(queue or meta.get("queue", "")) if (queue or meta.get("queue")) else {}
    starts = {}
    if (bdir / "starts").is_file():
        for ln in (bdir / "starts").read_text().splitlines():
            f = ln.split()
            starts[f[0]] = int(f[1])
    jobs: list[dict[str, Any]] = []
    for f in sorted(bdir.glob("*.t0")):
        jid = f.stem
        t0 = int(f.read_text().split()[0])
        rec = {"id": jid, "t0": t0, "n": starts.get(jid) or q.get(jid, {}).get("n") or 0, "added": q.get(jid, {}).get("added"), **log_times(bdir / f"{jid}.log")}
        ex = bdir / f"{jid}.exit"
        if ex.is_file():
            rc, wall, st = (ex.read_text().split() + ["", "", ""])[:3]
            rec.update(rc=int(rc), wall=int(wall), st=st)
        jobs.append(rec)
    last = max([j["t0"] + j.get("wall", 0) for j in jobs] + [0])
    st_file = dict(kv.split("=", 1) for kv in (bdir / "status").read_text().split() if "=" in kv) if (bdir / "status").is_file() else {}
    t_start = int(meta.get("t_start") or stamp_epoch(bdir.name) or min([j["t0"] for j in jobs] + [last]))
    t_end = int(meta.get("t_end") or max(last, int(st_file.get("t", 0) or 0)))
    for j in jobs:
        j.setdefault("wall", t_end - j["t0"])
        j.setdefault("st", "running")
    files = usage if usage else glob.glob(str(TOP / "design/out/cloud/usage/*.jsonl"))
    samples = load_usage(files, t_start, t_end)
    nv = int(meta.get("nvcpu") or vcpu or (samples[0]["ncpu"] if samples else 32))
    slots = int(meta.get("slots") or nv * 5 // 4)
    rate = float(meta.get("rate") or rate or RATE)
    window = max(t_end - t_start, 1)
    bought = window / 3600 * nv
    done = [j for j in jobs if j["st"] == "done"]
    bad = [j for j in jobs if j["st"] in ("failed", "stalled")]
    vh = lambda js: sum(j["n"] * j["wall"] for j in js) / 3600  # noqa: E731
    useful, failed = vh(done), vh(bad)  # slot-time for now: shared out of the box's CPU below
    # the slot curve: busy slots over time from the job intervals (a retried job counts once, its last try)
    ev: list[tuple[int, int]] = sorted([(j["t0"], j["n"]) for j in jobs] + [(j["t0"] + j["wall"], -j["n"]) for j in jobs])
    area = low = idle_work = 0.0
    adds: list[int] | None = sorted(int(j["added"]) for j in jobs if j["added"]) or None
    marks: list[int] = sorted({t_start, t_end, *(t for t, _ in ev), *(adds or [])})
    for a, b in zip(marks, marks[1:]):
        a, b = max(a, t_start), min(b, t_end)
        if b <= a:
            continue
        busy = sum(n for t, n in ev if t <= a)
        area += busy * (b - a)
        low += (b - a) if busy < 0.5 * slots else 0
        if adds is not None:
            pending = sum(1 for j in jobs if j["added"] and j["added"] <= a < j["t0"])
            idle_work += max(0, slots - busy) * (b - a) if pending else 0
    slot_use = min(100.0, 100 * area / (slots * window))
    cpu = [s["cores"] / s["ncpu"] for s in samples if s.get("ncpu")]
    cpu_busy = 100 * sum(cpu) / len(cpu) if cpu else None
    held = area / 3600  # all jobs' slot-time in the window (vCPU-h if each slot were a vCPU)
    burned = cpu_busy / 100 * bought if cpu_busy is not None else min(held, bought)
    if held > 0:
        useful, failed = useful / held * burned, failed / held * burned
    over = {k: sum(j.get(k, 0) for j in jobs) for k in KEYS}
    over_vh = sum(j["n"] * sum(j.get(k, 0) for k in KEYS) for j in jobs) / 3600
    waits = [j["t0"] - j["added"] for j in jobs if j["added"]]
    mem = [(s["mem"], s["memtot"]) for s in samples if "mem" in s]
    shares = {"no_work": 100 - slot_use, "failed": 100 * failed / bought, "overhead": 100 * over_vh / bought}
    if cpu_busy is not None:
        shares["held_idle"] = max(0.0, min(100.0, slot_use * slots / nv) - cpu_busy)
    top = max(shares, key=lambda k: shares[k])
    r = lambda x, d=1: None if x is None else round(x, d)  # noqa: E731
    return {
        "batch": bdir.name, "t_start": t_start, "t_end": t_end, "box_h": r(window / 3600, 3), "nvcpu": nv, "slots": slots,
        "bought_vcpu_h": r(bought, 2), "cost_usd": r(window / 3600 * rate, 2), "rate": rate, "jobs": len(jobs), "done": len(done), "failed": len(bad),
        "useful_vcpu_h": r(useful, 2), "useful_pct": r(100 * useful / bought), "failed_pct": r(100 * failed / bought),
        "slot_use_pct": r(slot_use), "cpu_busy_pct": r(cpu_busy), "low_busy_pct": r(100 * low / window),
        "tail_s": max(0, t_end - max([j["t0"] for j in jobs] + [t_start])), "starved_pct": r(100 * idle_work / (slots * window)) if adds is not None else None,
        "queue_wait_mean_s": r(sum(waits) / len(waits), 0) if waits else None, "queue_wait_max_s": max(waits) if waits else None,
        "overhead_s": over if any(over.values()) else None, "overhead_pct": r(100 * over_vh / bought),
        "usd_per_useful_vcpu_h": r(window / 3600 * rate / useful, 3) if useful else None,
        "peak_mem_gb": r(max((m for m, _ in mem), default=None)), "mem_total_gb": r(mem[0][1], 0) if mem else None,
        "shares": {k: r(v) for k, v in shares.items()}, "top_waste": {"name": top, "pct": r(shares[top])},
        # the scheduler's own count (meta, new batches): slot-time idle while jobs waited, minutes a job waited for memory with slots free, minutes held for a gate
        "idle_with_work_pct": r(100 * float(meta["idle_work_slot_s"]) / (slots * window)) if "idle_work_slot_s" in meta else None,
        "mem_blocked_min": r(float(meta["mem_blocked_s"]) / 60) if "mem_blocked_s" in meta else None,
        "gate_held_min": r(float(meta["gate_held_s"]) / 60) if "gate_held_s" in meta else None,
        # starts over the full slots on the box's measured idle CPU, and the box's mean busy share as the scheduler itself read it (not the dashboard's sampler)
        "over_starts": int(meta["over_starts"]) if "over_starts" in meta else None,
        "meas_busy_pct": r(measured_busy(bdir / "cpu.log")),
        # the preemptible tier (tools/cloud-batch-opp.sh): jobs started on the box's measured room beyond their charged memory, how many the box took back (the kernel's
        # kill or the low-water stop; all requeued), how many of those our own stop, and the work thrown away: n x elapsed of the killed runs
        "opp_starts": int(meta["opp_starts"]) if "opp_starts" in meta else None, "opp_kills": int(meta["opp_kills"]) if "opp_kills" in meta else None,
        "opp_stops": int(meta["opp_stops"]) if "opp_stops" in meta else None,
        # the stall watch (tools/cloud-batch-stall.sh): jobs killed for being silent with no CPU on the box, and the saves: silent past the limit but burning CPU (not killed)
        "stall_kills": int(meta["stall_kills"]) if "stall_kills" in meta else None, "stall_saves": int(meta["stall_saves"]) if "stall_saves" in meta else None,
        # measured, not slot-based: the box's mean load (runnable processes) and the share of the time with jobs queued during which that load was under the vCPUs
        # (the number to judge by: the cores idled while work waited). The scheduler counts the seconds (meta), a tick at a time.
        "mean_load": r(mean_load(bdir / "cpu.log"), 1),
        "idle_with_work_load_pct": r(100 * float(meta["lowload_s"]) / float(meta["queued_s"])) if float(meta.get("queued_s") or 0) > 0 else None,
        "opp_lost_vcpu_h": r(float(meta["opp_lost_s"]) / 3600, 2) if "opp_lost_s" in meta else None,
        # ... by cause: our low-water stop, the kernel's OOM kill
        "opp_lost_low_vcpu_h": r(float(meta["opp_lost_low_s"]) / 3600, 2) if "opp_lost_low_s" in meta else None,
        "opp_lost_oom_vcpu_h": r(float(meta["opp_lost_oom_s"]) / 3600, 2) if "opp_lost_oom_s" in meta else None,
    }


def text(k):
    f = lambda v, u="": "n/a" if v is None else f"{v}{u}"  # noqa: E731
    oh = k["overhead_s"]
    lines = [
        f"KPI: box {k['box_h']} h x {k['nvcpu']} vCPU = {k['bought_vcpu_h']} vCPU·h bought, ${k['cost_usd']} (${f(k['usd_per_useful_vcpu_h'])}/useful vCPU·h)",
        f"  useful {f(k['useful_pct'], '%')} ({k['done']} done), failed {f(k['failed_pct'], '%')} ({k['failed']}), slots held {f(k['slot_use_pct'], '%')}, "
        f"CPU busy {f(k['cpu_busy_pct'], '%')}, busy<50% of slots {f(k['low_busy_pct'], '%')} of the time, tail {k['tail_s']} s",
        f"  queue wait mean {f(k['queue_wait_mean_s'], ' s')} max {f(k['queue_wait_max_s'], ' s')}, idle slots with work queued {f(k['starved_pct'], '%')}, "
        f"peak memory {f(k['peak_mem_gb'])}/{f(k['mem_total_gb'])} GB",
        f"  scheduler: slots idle while jobs waited {f(k.get('idle_with_work_pct'), '%')} of slot-time, memory-blocked {f(k.get('mem_blocked_min'), ' min')}, "
        f"held for gates {f(k.get('gate_held_min'), ' min')}, starts over the slots {f(k.get('over_starts'))}, CPU busy as measured {f(k.get('meas_busy_pct'), '%')}, "
        f"mean load {f(k.get('mean_load'))} of {k['nvcpu']}, load under the vCPUs while jobs waited {f(k.get('idle_with_work_load_pct'), '%')} of that time, "
        f"stall kills {f(k.get('stall_kills'))}, alive-but-silent saves {f(k.get('stall_saves'))}, "
        f"opportunistic starts {f(k.get('opp_starts'))}, killed {f(k.get('opp_kills'))} (stopped by us {f(k.get('opp_stops'))}), lost {f(k.get('opp_lost_vcpu_h'), ' vCPU·h')} (low-water {f(k.get('opp_lost_low_vcpu_h'))}, OOM {f(k.get('opp_lost_oom_vcpu_h'))})",
        "  overhead " + (" ".join(f"{a} {b} s" for a, b in oh.items()) + f" ({k['overhead_pct']}% of capacity)" if oh else "n/a (these logs predate the @@SP2 lines)"),
        "  top waste: {name} {pct}% of capacity  ({all})".format(**k["top_waste"], all=", ".join(f"{a} {b}%" for a, b in k["shares"].items())),
    ]
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    ap.add_argument("cmd", choices=("record", "replay"))
    ap.add_argument("bdir", nargs="?")
    ap.add_argument("--out", default=str(TOP / "design/out/cloud/kpi.jsonl"))
    ap.add_argument("--queue")
    ap.add_argument("--usage", action="append")
    ap.add_argument("--vcpu", type=int)
    ap.add_argument("--rate", type=float)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--append", action="store_true")
    a = ap.parse_args()
    bdir = a.bdir or max(glob.glob(str(TOP / "design/out/cloud/batch-*/")))
    k = analyze(bdir, a.queue, a.usage, a.vcpu, a.rate)
    if a.cmd == "record" or a.append:
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        with open(a.out, "a") as fh:
            fh.write(json.dumps(k, separators=(",", ":")) + "\n")
    print(json.dumps(k, indent=1) if a.json else text(k))


if __name__ == "__main__":
    sys.exit(main())
