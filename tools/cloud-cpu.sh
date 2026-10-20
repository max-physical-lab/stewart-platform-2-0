#!/bin/bash
# bash tools/cloud-cpu.sh: one reading of the lane box's CPU counters, "<busy jiffies> <total jiffies> <MemTotal kB> <MemAvailable kB> <loadavg x 100>" (the aggregate cpu line of its /proc/stat; busy = user nice system
# irq softirq steal, the sampler's definition). The cloud-batch scheduler (tools/cloud-batch-cpu.sh) takes one every SP2_BATCH_CPU_S seconds and works out the
# busy cores of the last minute from the differences; the memory is a level (opportunistic starts: tools/cloud-batch-opp.sh). Nothing but an ssh to the box the state file names: no AWS call, no dashboard, no sampler. Exit 1: no reading.
set -eu
tool=cloud-cpu
. "$(dirname "$0")/cloud-lib.sh"
read -r _ ip < "$CLOUD_STATE/lane" 2>/dev/null || exit 1
[ -n "${ip:-}" ] && [ "$ip" != None ] || exit 1
# (CLOUD_MUX: one shared connection, so a reading every 10 s is a round trip, not a handshake)
CLOUD_MUX=1 CLOUD_CT=${CLOUD_CT:-4} ssh_ "ubuntu@$ip" "awk '/^cpu /{ b = \$2 + \$3 + \$4 + \$7 + \$8 + \$9; t = 0; for (i = 2; i <= 9; i++) t += \$i } /^MemTotal:/{ mt = \$2 } /^MemAvailable:/{ ma = \$2 } FILENAME == \"/proc/loadavg\" { la = \$1 * 100 } END { printf \"%d %d %d %d %d\\n\", b, t, mt, ma, la }' /proc/stat /proc/meminfo /proc/loadavg"
