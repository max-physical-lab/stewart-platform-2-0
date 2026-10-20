#!/bin/sh
# The box's side of tools/cloud-cpu.sh, sent over its ssh on stdin (`sh -s`; nothing is installed on the box). Prints
#   <busy jiffies> <total jiffies> <MemTotal kB> <MemAvailable kB> <loadavg x 100>     the aggregate cpu line of /proc/stat (busy = user nice system irq softirq steal)
#   J <unit id> <usec>                                                                  one line per running batch/lane job: the CPU its systemd unit sp2-job-<id> has used
#                                                                                       so far, children included (cgroup v2 cpu.stat usage_usec = systemctl show -p CPUUsageNSec)
# The scheduler's stall watch (tools/cloud-batch-stall.sh) judges a silent job by that CPU. CG: the cgroup root (a test's).
awk '/^cpu /{ b = $2 + $3 + $4 + $7 + $8 + $9; t = 0; for (i = 2; i <= 9; i++) t += $i } /^MemTotal:/{ mt = $2 } /^MemAvailable:/{ ma = $2 } FILENAME == "/proc/loadavg" { la = $1 * 100 } END { printf "%d %d %d %d %d\n", b, t, mt, ma, la }' /proc/stat /proc/meminfo /proc/loadavg
cg=${CG:-/sys/fs/cgroup}
for f in "$cg"/system.slice/sp2-job-*.service/cpu.stat; do
  [ -r "$f" ] || continue
  u=${f#*/sp2-job-}
  u=${u%.service/cpu.stat}
  awk -v u="$u" '$1 == "usage_usec" { print "J", u, $2 }' "$f"
done
