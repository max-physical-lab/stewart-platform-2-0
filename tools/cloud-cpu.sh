#!/bin/bash
# bash tools/cloud-cpu.sh: one reading of the lane box, "<busy jiffies> <total jiffies> <MemTotal kB> <MemAvailable kB> <loadavg x 100>" (the aggregate cpu line of its /proc/stat; busy = user nice system
# irq softirq steal, the sampler's definition), then one "J <unit id> <usec>" line for each running job unit: the CPU it has used (tools/cloud-cpu-remote.sh is what runs on the box). The cloud-batch
# scheduler (tools/cloud-batch-cpu.sh) takes one every SP2_BATCH_CPU_S seconds and works out the busy cores of the last minute from the differences; the memory is a level (opportunistic starts:
# tools/cloud-batch-opp.sh); the job lines tell the stall watch whether a silent job still burns CPU (tools/cloud-batch-stall.sh). Nothing but an ssh to the box the state file names: no AWS call, no
# dashboard, no sampler. Exit 1: no reading.
set -eu
tool=cloud-cpu
. "$(dirname "$0")/cloud-lib.sh"
read -r _ ip 2>/dev/null < "$CLOUD_STATE/lane" || exit 1
[ -n "${ip:-}" ] && [ "$ip" != None ] || exit 1
# (CLOUD_MUX: one shared connection, so a reading every 10 s is a round trip, not a handshake. A box at load 54 on 32 cores answers a handshake slowly: 15 s to connect, and a connection that goes
# quiet is dropped after 3 x 10 s, so a hung reading ends by itself before the scheduler's own 60 s kill.)
CLOUD_MUX=1 CLOUD_CT=${CLOUD_CT:-15} CLOUD_SAI=${CLOUD_SAI:-10} CLOUD_SAC=${CLOUD_SAC:-3} ssh_ "ubuntu@$ip" sh -s < "$here/cloud-cpu-remote.sh"
