#!/bin/bash
[ ! -e "$STUB_STATE/cpu.off" ] || exit 1
t=$(cat "$SP2_BATCH_CLOCK"); cores=$(cat "$STUB_STATE/cpu.cores" 2>/dev/null || echo 0); nv=$(cat "$SP2_CLOUD_STATE/vcpu")
read -r lt b c < "$STUB_STATE/cpu.acc" 2>/dev/null || { lt=$t b=0 c=0; }
read -r b c <<< "$(awk -v d=$(( (t - lt) * 100 )) -v b="$b" -v c="$c" -v cores="$cores" -v nv="$nv" 'BEGIN { printf "%d %d", b + d * cores, c + d * nv }')"
echo "$t $b $c" > "$STUB_STATE/cpu.acc"
# memory (kB): $STUB_STATE/mem.avail = the GB available; the box's total is the state's `mem` (GB). Not set: the reading has no memory fields.
# and the load (loadavg x 100): $STUB_STATE/cpu.load, else the cores burned
if [ -e "$STUB_STATE/mem.avail" ]; then echo "$b $c $(( $(cat "$SP2_CLOUD_STATE/mem") * 1048576 )) $(awk -v g="$(cat "$STUB_STATE/mem.avail")" 'BEGIN { printf "%d", g * 1048576 }') $(awk -v l="$(cat "$STUB_STATE/cpu.load" 2>/dev/null || echo "$cores")" 'BEGIN { printf "%d", l * 100 }')"; else echo "$b $c"; fi
# and the CPU of the job units ("J <unit id> <usec>", tools/cloud-cpu-remote.sh): $STUB_STATE/jcpu.lines as the test left it
[ ! -e "$STUB_STATE/jcpu.lines" ] || cat "$STUB_STATE/jcpu.lines"
