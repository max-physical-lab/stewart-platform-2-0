#!/usr/bin/env python3
"""Usage sampler that runs ON the AWS lane box (system python3, no dependencies).

tools/clouddash/server.py copies it to ~/sp2-sampler.py and starts it over ssh. Every DT seconds it
appends one JSON line to ~/sp2-usage.jsonl: the box's busy cores, memory in use, load, and per job
(the ~/jobs/<name> checkout a process runs in, i.e. one cloud-run job) its busy cores and resident
memory. "t" is the first key, so the server filters with awk on the raw line. The file lives on the
box's disk, which survives stop/start, so the history has a gap while the box is down, not a hole.
"""
import json
import os
import time

HOME = os.path.expanduser("~")
OUT = os.path.join(HOME, "sp2-usage.jsonl")
JOBS = os.path.join(HOME, "jobs") + "/"
TICK = os.sysconf("SC_CLK_TCK")
PAGE = os.sysconf("SC_PAGE_SIZE")
DT = 5.0
KEEP_S = 3 * 86400  # trimmed on start
GB = 1024 ** 3


def cpu():
    """(busy, total) jiffies over all cores: busy = user nice system irq softirq steal."""
    with open("/proc/stat") as f:
        v = [int(x) for x in f.readline().split()[1:9]]
    return v[0] + v[1] + v[2] + v[5] + v[6] + v[7], sum(v)


def memory():
    m = {}
    with open("/proc/meminfo") as f:
        for line in f:
            k, v = line.split(":", 1)
            m[k] = int(v.split()[0]) * 1024
    return m["MemTotal"] - m["MemAvailable"], m["MemTotal"]


def procs():
    """pid -> (job name, cpu ticks, resident bytes) for every process whose cwd is in a job checkout."""
    out = {}
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            cwd = os.readlink(f"/proc/{pid}/cwd")
            if not cwd.startswith(JOBS):
                continue
            with open(f"/proc/{pid}/stat") as f:
                rest = f.read().rsplit(")", 1)[1].split()  # after the comm field: state is index 0
            with open(f"/proc/{pid}/statm") as f:
                rss = int(f.read().split()[1]) * PAGE
        except (OSError, IndexError, ValueError):
            continue  # gone, or not ours
        out[pid] = (cwd[len(JOBS):].split("/", 1)[0], int(rest[11]) + int(rest[12]), rss)
    return out


def trim():
    try:
        with open(OUT) as f:
            lines = f.readlines()
    except OSError:
        return
    cut = time.time() - KEEP_S
    keep = [ln for ln in lines if ln.startswith('{"t": ') and float(ln[6:ln.index(",")]) >= cut]
    if len(keep) < len(lines):
        with open(OUT + ".tmp", "w") as f:
            f.writelines(keep)
        os.replace(OUT + ".tmp", OUT)


def main():
    trim()
    ncpu = os.cpu_count() or 1
    b0, t0 = cpu()
    p0 = procs()
    w0 = time.monotonic()
    while True:
        time.sleep(max(0.5, DT - (time.monotonic() - w0) % DT))
        w1 = time.monotonic()
        b1, t1 = cpu()
        p1 = procs()
        used, total = memory()
        jobs = {}
        for pid, (name, ticks, rss) in p1.items():
            prev = p0.get(pid)
            dt_ticks = ticks - prev[1] if prev and prev[0] == name else ticks  # new: all its ticks are recent
            c, m = jobs.get(name, (0.0, 0))
            jobs[name] = (c + dt_ticks / TICK / (w1 - w0), m + rss)
        row = {
            "t": round(time.time(), 1),
            "cores": round((b1 - b0) / max(1, t1 - t0) * ncpu, 2),
            "ncpu": ncpu,
            "mem": round(used / GB, 2),
            "memtot": round(total / GB, 2),
            "load": round(os.getloadavg()[0], 2),
            "jobs": {k: [round(min(c, ncpu), 2), round(m / GB, 2)] for k, (c, m) in sorted(jobs.items())},
        }
        with open(OUT, "a") as f:
            f.write(json.dumps(row) + "\n")
        b0, t0, p0, w0 = b1, t1, p1, w1


if __name__ == "__main__":
    main()
