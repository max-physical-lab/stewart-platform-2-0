# Sourced (bash) by tools/cloud-batch.sh: the box's CPU and memory as the scheduler measures them, and the admission. CPU is a RATE the kernel time-slices: 40 runnable
# processes on 32 cores lose no throughput, each just runs slower (r5-r7: held_idle 30 %, CPU busy 37-62 % with 70-80 jobs queued, slots reserved by jobs in serial phases
# while the cores idled). MEMORY is a capacity: exceeding it kills processes. So a guaranteed job is admitted on its charged memory (cloud-batch-mem.sh fits) and a soft cap on
# the processes forked (HARD = 3 x vCPU, SP2_BATCH_HARD_PCT; the nominal SLOTS = 1.25 x vCPU stay for display and while a test gate is about); an opportunistic job on the
# measured memory (cloud-batch-opp.sh). Expects the globals of cloud-batch.sh ($bdir, $nvcpu, $busy, $CAP, $SLOTS, ...) and mem_ok/fits from cloud-batch-mem.sh.
#
#   reading   tools/cloud-cpu.sh (ssh: /proc/stat counters, MemTotal/MemAvailable, loadavg; SP2_BATCH_CPU = a test's stand-in command) every SP2_BATCH_CPU_S (10) s ->
#             <bdir>/cpu.log "<t> <busy> <total> [<MemTotal kB> <MemAvailable kB> <load x 100>]"
#   measure   busy cores over the last SP2_BATCH_CPU_WIN_S (60) s of readings, in tenths of a core (status cpudc=, the KPI); -1 (unknown) when the newest reading is older than
#             SP2_BATCH_CPU_STALE_S (30), fewer than SP2_BATCH_CPU_SPAN_S (15) s of readings are in the window, or a counter went back (the box restarted)

cpu_reestimate() {  # the expected share of n for every job that has not started, from the learned table as it is now (one tools/cloud_cpu.py call)
  local i k=0 out line cf
  local -a idx=() cmds=()
  for ((i = 0; i < N; i++)); do [ "${J_st[i]}" = 0 ] && { idx+=("$i"); cmds+=("${J_cmd[i]}"); }; done
  [ ${#idx[@]} -gt 0 ] || return 0
  out=$(printf '%s\n' "${cmds[@]}" | uv run --no-project python "$CPUTOOL" est-many 2>/dev/null) || out=
  for i in "${idx[@]}"; do
    k=$((k + 1)); line=$(printf '%s\n' "$out" | sed -n "${k}p")
    cf=${line%%$TAB*}
    case "$cf" in ''|*[!0-9]*) cf=800 ;; esac
    J_cf[i]=$cf
  done
}

cpu_cmd() { if [ -n "${SP2_BATCH_CPU:-}" ]; then bash -c "$SP2_BATCH_CPU" cpu; else bash "$here/cloud-cpu.sh"; fi; }

cpu_collect() {  # the finished probe's reading goes to cpu.log (stamped when it was asked for)
  local rc=0 b= c= mt= ma= la=
  wait "$cpu_pid" 2>/dev/null || rc=$?
  cpu_pid=
  [ $rc -eq 0 ] || return 0
  read -r b c mt ma la < "$bdir/cpu.new" 2>/dev/null || :
  case "$b" in ''|*[!0-9]*) return 0 ;; esac
  case "$c" in ''|*[!0-9]*) return 0 ;; esac
  case "$mt$ma" in ''|*[!0-9]*) mt= ma= ;; esac  # (the memory is optional: kB, MemTotal and MemAvailable)
  case "$la" in ''|*[!0-9]*) la= ;; esac           # (and the load after it, x 100)
  echo "$cpu_at $b $c${ma:+ $mt $ma${la:+ $la}}" >> "$bdir/cpu.log"
  # the CPU each job's unit has used ("J <id> <usec>"; the id on the box ends in the pid of its cloud-run): <t> <pid> <usec>, for the stall watch
  awk -v t="$cpu_at" '$1 == "J" && $3 ~ /^[0-9]+$/ { n = split($2, a, "-"); print t, a[n], $3 }' "$bdir/cpu.new" >> "$bdir/jcpu.log" 2>/dev/null || :
}

cpu_tick() {  # at most one reading every SP2_BATCH_CPU_S seconds, in the background (a hung ssh costs a tick SP2_BATCH_CPU_GRACE_S (3) s, never more; killed after 60 s)
  local now i; now=$(bnow)
  if [ -n "$cpu_pid" ] && ! kill -0 "$cpu_pid" 2>/dev/null; then cpu_collect; fi
  if [ -n "$cpu_pid" ]; then
    [ $((now - cpu_at)) -lt 60 ] || { kill_tree "$cpu_pid"; wait "$cpu_pid" 2>/dev/null || :; cpu_pid=; }
    return 0
  fi
  [ $((now - cpu_at)) -ge "${SP2_BATCH_CPU_S:-10}" ] || return 0
  cpu_at=$now
  ( cpu_cmd > "$bdir/cpu.new" 2>/dev/null ) & cpu_pid=$!
  for ((i = 0; i < ${SP2_BATCH_CPU_GRACE_S:-3} * 20; i++)); do kill -0 "$cpu_pid" 2>/dev/null || break; sleep 0.05; done
  kill -0 "$cpu_pid" 2>/dev/null || cpu_collect
}

cpu_measure() {  # prints the box's busy cores (tenths) averaged over the window, or -1
  tail -n 40 "$bdir/cpu.log" 2>/dev/null | awk -v now="$(bnow)" -v nv="$nvcpu" -v win="${SP2_BATCH_CPU_WIN_S:-60}" -v stale="${SP2_BATCH_CPU_STALE_S:-30}" -v span="${SP2_BATCH_CPU_SPAN_S:-15}" '
    { t[NR] = $1; b[NR] = $2; c[NR] = $3 }
    END { n = NR; k = n
          if (n < 2 || now - t[n] > stale) { print -1; exit }
          for (j = n - 1; j >= 1; j--) { if (t[n] - t[j] > win || b[j + 1] < b[j] || c[j + 1] < c[j]) break; k = j }
          if (t[n] - t[k] < span || c[n] <= c[k]) { print -1; exit }
          printf "%d\n", (b[n] - b[k]) / (c[n] - c[k]) * nv * 10 + 0.5 }'
}

admit() {  # admit <index>: fits the charged memory and the cap (over=0), or, when the charged memory is what does not fit, opportunistically on the measured
  # memory (over=2). The CPU is not asked: it is a rate the kernel time-slices (tools/cloud-batch-opp.sh keeps a thrash guard for the opportunistic tier).
  over=0
  fits "$1" && return 0
  opp_fits "$1" || return 1
  over=2
}

started_over() {  # started_over <index>: the line for a job admitted opportunistically (2), the count of guaranteed jobs started above the nominal slots (over_starts)
  if [ "$over" = 2 ]; then
    echo "cloud-batch: ${J_id[$1]} started opportunistically: memory used $((mem_total_mb - mem_avail_mb)) of $MEMFULL MB, job charge $((J_n[$1] * J_mb[$1])) MB, load $((load_c / 100)) of $nvcpu; it is the first to be killed (requeued if so)"
  elif [ $((busy - oppn)) -gt "$SLOTS" ]; then
    over_starts=$((over_starts + 1))
    echo "cloud-batch: ${J_id[$1]} started above the nominal slots (charged $((busy - oppn))/$SLOTS, hard cap $CAP): memory is the capacity, the kernel time-slices the CPU (box load $((load_c / 100)) of $nvcpu)"
  fi
  over=0
}
