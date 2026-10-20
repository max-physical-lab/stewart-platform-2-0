# Sourced (bash) by tools/cloud-batch.sh: the CPU the box really burns, and the admission it allows. Slots are what a job DECLARES (n); a job rarely burns all of it
# (r5: 13.1 of 32 cores on average with 83 jobs queued, 40 slots full). So next to the slot rule a job that does not fit by slots may start on top of them
# (over-subscribed, "over"; the memory-charge twin: tools/cloud-batch-opp.sh) when the box's measured idle CPU has room for what the job is expected to burn. Expects the globals of cloud-batch.sh ($bdir, $nvcpu,
# $busy, $SLOTS, $gates_live, J_n, J_cf, ...) and mem_ok from cloud-batch-mem.sh.
#
#   reading   tools/cloud-cpu.sh (ssh, /proc/stat counters; SP2_BATCH_CPU = a test's stand-in command) every SP2_BATCH_CPU_S (10) s -> <bdir>/cpu.log "<t> <busy> <total>"
#   measure   busy cores over the last SP2_BATCH_CPU_WIN_S (60) s of readings, in tenths of a core; -1 (unknown: slot rule only) when the newest reading is older than
#             SP2_BATCH_CPU_STALE_S (30), fewer than SP2_BATCH_CPU_SPAN_S (15) s of readings are in the window, or a counter went back (the box restarted)
#   expected  a job burns J_cf (per mille of n; learned: tools/cloud_cpu.py, 0.8 unmeasured) x n cores, at least 1
#   admit     measured + expected <= vCPU (+ SP2_BATCH_CPU_HEADROOM cores, 0), memory fits, charged slots <= 2 x SLOTS, no test gate on its way (or held), and
#             SP2_BATCH_OVER_GAP_S (60) s since the last start of ANY job (the reading must have seen it); SP2_BATCH_OVER=0 turns it off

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
  local rc=0 b= c= mt= ma=
  wait "$cpu_pid" 2>/dev/null || rc=$?
  cpu_pid=
  [ $rc -eq 0 ] || return 0
  read -r b c mt ma < "$bdir/cpu.new" 2>/dev/null || :
  case "$b" in ''|*[!0-9]*) return 0 ;; esac
  case "$c" in ''|*[!0-9]*) return 0 ;; esac
  case "$mt$ma" in ''|*[!0-9]*) mt= ma= ;; esac  # (the memory is optional: kB, MemTotal and MemAvailable)
  echo "$cpu_at $b $c${ma:+ $mt $ma}" >> "$bdir/cpu.log"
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

over_gate() {  # over_gate <index>: what an over-the-slots start and an opportunistic start (tools/cloud-batch-opp.sh) have in common, the memory aside
  local i=$1 need
  [ "${SP2_BATCH_OVER:-1}" != 0 ] && [ "$cpu_meas" -ge 0 ] && [ "$gates_live" -eq 0 ] || return 1
  [ $((busy + J_n[i])) -le $((2 * SLOTS)) ] || return 1
  [ $(($(bnow) - last_start)) -ge "${SP2_BATCH_OVER_GAP_S:-60}" ] || return 1
  need=$(( (J_cf[i] * J_n[i] + 99) / 100 )); [ "$need" -ge 10 ] || need=10
  [ $((cpu_meas + need)) -le $((nvcpu * 10 + ${SP2_BATCH_CPU_HEADROOM:-0} * 10)) ]
}

over_fits() { over_gate "$1" && mem_ok "$1"; }  # (the charged memory fits: only the slots were full)

admit() {  # admit <index>: fits by slots and charged memory (over=0), or over the slots on the measured idle CPU (over=1), or, when the charged memory is what
  # does not fit, opportunistically on the measured idle CPU and memory (over=2)
  over=0
  fits "$1" && return 0
  if over_fits "$1"; then over=1; return 0; fi
  opp_fits "$1" || return 1
  over=2
}

started_over() {  # started_over <index>: the line and the count for a job admitted over the slots (1) or opportunistically (2)
  [ "$over" != 0 ] || return 0
  if [ "$over" = 1 ]; then
    over_starts=$((over_starts + 1))
    echo "cloud-batch: ${J_id[$1]} started over the slots: box burns $((cpu_meas / 10)).$((cpu_meas % 10)) of $nvcpu cores, job expects ~$(( (J_cf[$1] * J_n[$1] + 999) / 1000 )) (charged $busy/$SLOTS, cap $((2 * SLOTS)))"
  else
    echo "cloud-batch: ${J_id[$1]} started opportunistically: box burns $((cpu_meas / 10)).$((cpu_meas % 10)) of $nvcpu cores, memory used $((mem_total_mb - mem_avail_mb)) of $MEMFULL MB, job charge $((J_n[$1] * J_mb[$1])) MB; it is the first to be killed (requeued if so)"
  fi
  over=0
}
