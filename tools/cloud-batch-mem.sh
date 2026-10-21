# Sourced (bash) by tools/cloud-batch.sh: what a job is charged in memory and what holds the batch back for it. The estimates (per process, from the peaks
# measured earlier: tools/cloud_mem.py), the gate markers, the budget and the fit test. Expects the globals of cloud-batch.sh ($N, J_*, $busy, $memuse, ...).

reestimate() {  # the GB per process of every job that has not started, from the table as it is NOW (tools/cloud_mem.py, one call for all of them):
  # a MEASURED figure (every key of the command seeded, or learned from a run of that tool) wins over the job's --mem, which is only the fallback for a
  # job nobody has measured; else the estimate's bound/default. (r5 charged 30 x 1.5 GB to returning.bench jobs after the runs had learned 0.8: the figure
  # was made once, when the runner first saw the queue.) Running jobs keep the charge they started with (J_chg).
  local i out line gb kind k=0
  local -a idx=() cmds=()
  for ((i = 0; i < N; i++)); do [ "${J_st[i]}" = 0 ] && { idx+=("$i"); cmds+=("${J_cmd[i]}"); }; done
  [ ${#idx[@]} -gt 0 ] || return 0
  out=$(printf '%s\n' "${cmds[@]}" | uv run --no-project python "$MEMTOOL" est-many 2>/dev/null) || out=
  for i in "${idx[@]}"; do
    k=$((k + 1)); line=$(printf '%s\n' "$out" | sed -n "${k}p")  # (not $((++k)) inside the substitution: that increments a copy)
    IFS=$TAB read -r gb kind <<< "$line"
    [ -n "$gb" ] || { gb=2 kind=default; }
    if [ "$kind" != measured ] && [[ "${J_mem[i]}" =~ ^[0-9]+(\.[0-9]+)?$ ]]; then gb=${J_mem[i]} kind=spec; fi
    J_mb[i]=$(awk -v g="$gb" 'BEGIN { printf "%d", g * 1000 }') J_mk[i]=$kind
  done
}

mem_sync() {  # reestimate when a job is new or the learned table (or the seed) changed since the last look
  local sig; sig=$(cat "$MEMFILE" "$MEMSEED" "$CPUFILE" 2>/dev/null | cksum)
  [ "$newjobs" = 1 ] || [ "$sig" != "$mem_sig" ] || return 0
  mem_sig=$sig newjobs=0; reestimate; cpu_reestimate
}

gate_scan() {  # gates_live, gates_age, gates_need_mb: the gates of this machine (tools/cloud-run.sh --lane-prio 0 leaves $CLOUD_STATE/gate.<pid> = "<its start epoch> <the
  # memory it will hold, MB: its processes x the GB each is charged>" from before it boots or ships until it ends) that are on their way or running; the oldest one's age in s;
  # and the memory the ones still ramping (under SP2_BATCH_GATE_RAMP_S, 300, old) have yet to take: an older gate is already in the box's reading. A gate that did not say what
  # it needs is taken to need the share set_budget leaves the gates. A dead pid's marker is removed.
  local f pid t need now age; now=$(bnow); gates_live=0 gates_age=0 gates_need_mb=0
  for f in "$CLOUD_STATE"/gate.*; do
    [ -e "$f" ] || continue
    pid=${f##*gate.}
    if ! kill -0 "$pid" 2>/dev/null; then rm -f "$f"; continue; fi
    t=$now need=
    read -r t need 2>/dev/null < "$f" || :
    case "$t" in ''|*[!0-9]*) t=$now ;; esac
    case "$need" in ''|*[!0-9]*) need=$((MEMFULL - MEMRES)) ;; esac
    age=$((now - t)); [ "$age" -ge 0 ] || age=0
    gates_live=$((gates_live + 1)); [ "$age" -le "$gates_age" ] || gates_age=$age
    [ "$age" -ge "${SP2_BATCH_GATE_RAMP_S:-300}" ] || gates_need_mb=$((gates_need_mb + need))
  done
}

set_budget() {  # MEMBUDGET, CAP and gate_hold for this tick. No gate about: the full lane share (MEMFULL: 0.9 of the RAM the box shows) and the hard slot cap (HARD).
  # A gate on its way or running (a test:changed run, -m 'not slow and not timing': no timing test needs a quiet box): the batch goes on, within the reserve (MEMRES,
  # SP2_BATCH_MEM_FRAC = 0.8 of the share: what the gate's workers need) and the same hard cap (a gate capped at SLOTS idled the box behind one 30-wide tail, 10-20);
  # an opportunistic start counts the gate's need too, and one opportunistic job is stopped while the gate is short of memory (tools/cloud-batch-opp.sh). SP2_GATE_HOLD_S > 0 brings back the old hold: no new job at all for that many seconds of a gate.
  local was=$gate_hold hold=${SP2_GATE_HOLD_S:-0}
  gate_scan
  CAP=$HARD
  if [ "$gates_live" -gt 0 ]; then
    MEMBUDGET=$MEMRES
    gate_hold=0; [ "$hold" -le 0 ] || [ "$gates_age" -gt "$hold" ] || gate_hold=1
  else MEMBUDGET=$MEMFULL gate_hold=0; fi
  [ "$was" = "$gate_hold" ] || { [ "$gate_hold" = 1 ] && echo "cloud-batch: a gate is on its way ($gates_live): no new jobs until it is gone (running jobs go on)" || echo "cloud-batch: no gate holds the batch now"; }
  return 0
}

# fits <index>: the memory (the capacity that kills) and a soft cap on the processes forked (CAP); the CPU is a rate the kernel time-slices, not a capacity. The slots AND the memory (this job's n x its GB per process on top of the running jobs', within MEMBUDGET: the batch's share of the
# box's RAM; the rest is the gates'. 0 = RAM unknown, no limit). A job wider than the box runs alone.
slot_ok() { [ $((busy - oppn + J_n[$1])) -le "$CAP" ]; }  # (CAP: the hard cap, the nominal slots while a gate is about; opportunistic jobs, tools/cloud-batch-opp.sh, are outside the guaranteed ones' books)
mem_ok() { [ "$MEMBUDGET" -le 0 ] || [ $((memuse + J_n[$1] * J_mb[$1])) -le "$MEMBUDGET" ]; }
fits() { { slot_ok "$1" && mem_ok "$1"; } || [ $((busy - oppn)) -eq 0 ]; }
