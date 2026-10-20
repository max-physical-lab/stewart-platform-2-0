# Sourced (bash) by tools/cloud-batch.sh: the preemptible backfill tier ("opportunistic" jobs). A job is CHARGED its peak memory for its whole run (tools/cloud-batch-mem.sh),
# but a memory-heavy job spends most of its time far below it (rq-b2, charged 51.6 of 54.7 GB, sat at 1.2 cores and 2 GB for tens of minutes), and the box idled behind
# the charge. So a job the normal rules refuse for the CHARGED memory may start opportunistically when the box MEASURES room, best-effort QoS:
#   admit   every condition of an over-the-slots start (tools/cloud-batch-cpu.sh over_gate: CPU room on the 60 s mean, no test gate, charged slots <= 2 x S, 60 s since the last
#           start) and the box's own memory: used (MemTotal - MemAvailable of the newest reading) + the job's charge (SP2_BATCH_OPP_CHARGE_PCT of it, 100) + a reserve
#           (SP2_BATCH_OPP_RESERVE_PCT, 15, of the lane share) <= the lane share (MEMFULL). No fresh memory reading, or a job that was killed once: not opportunistic.
#   account an opportunistic job is outside the budget: no charged memory (memuse), no head reservation, not in the slot test of the guaranteed jobs (oppn is subtracted);
#           it is in busy (display, the 2 x S cap) and status shows opp=<running opportunistic jobs>.
#   kill    its processes run at oom_score_adj 1000 (tools/cloud-job.sh, cloud-run.sh --opp), so the kernel kills it first if a guaranteed job grows into its peak; with
#           available memory under SP2_BATCH_OPP_LOW_PCT (6) of the RAM the batch stops the newest one itself (SIGTERM, at most one per SP2_BATCH_OPP_STOP_S = 30 s).
#   requeue a killed one (exit 137, or the stop above) goes back to the queue, no failure, no retry burned, never opportunistic again (it waits for the normal rules).
# The reserve is a fixed share of the lane, not the guaranteed jobs' unrealised peak (charge - current): with rq-b2 that is 49.6 GB and leaves 3 GB, i.e. no tier at all;
# the kernel's kill order and the low-water stop are what keep a guaranteed job whole when it grows.

mem_measure() {  # mem_avail_mb, mem_total_mb: the newest reading's memory (kB -> MB) when it is fresh (SP2_BATCH_CPU_STALE_S), else -1
  local t b c mt ma; mem_avail_mb=-1 mem_total_mb=0
  read -r t b c mt ma <<< "$(tail -n 1 "$bdir/cpu.log" 2>/dev/null)" || :
  [ -n "${ma:-}" ] && [ $(($(bnow) - t)) -le "${SP2_BATCH_CPU_STALE_S:-30}" ] || return 0
  mem_avail_mb=$((ma / 1024)) mem_total_mb=$((mt / 1024))
}

opp_fits() {  # opp_fits <index>: may this job start opportunistically now? (the conditions in the header)
  local i=$1
  [ "${SP2_BATCH_OPP:-1}" != 0 ] && [ "${J_noopp[i]:-0}" != 1 ] && [ "$mem_avail_mb" -ge 0 ] && [ "$MEMFULL" -gt 0 ] || return 1
  over_gate "$i" || return 1
  [ $((mem_total_mb - mem_avail_mb + J_n[i] * J_mb[i] * ${SP2_BATCH_OPP_CHARGE_PCT:-100} / 100 + MEMFULL * ${SP2_BATCH_OPP_RESERVE_PCT:-15} / 100)) -le "$MEMFULL" ]
}

opp_release() {  # opp_release <index>: a running opportunistic job leaves the books (it ended, or it is requeued)
  [ "${J_opp[$1]:-0}" = 1 ] || return 0
  oppn=$((oppn - J_n[$1])); J_opp[$1]=0
}

opp_lost() {  # opp_lost <index> <exit>: 0 when an opportunistic job ended because the box needed its memory (the kernel's kill, exit 137, or our stop)
  [ "${J_opp[$1]:-0}" = 1 ] && { [ "$2" = 137 ] || [ "${J_stop[$1]:-0}" = 1 ]; }
}

requeue_opp() {  # requeue_opp <index> <exit> <wall>: back to the queue; not a failure, no retry counted, and not opportunistic again
  local i=$1 id=${J_id[$1]} k=$((opp_requeues + 1))
  opp_kills=$((opp_kills + 1)); opp_requeues=$k; opp_lost_s=$((opp_lost_s + J_n[i] * $3))
  echo "cloud-batch: $id (opportunistic) exit $2 after ${3}s: the box needed the memory; requeued, it waits for the normal rules (lost $((J_n[i] * $3)) vCPU·s)"
  mv -f "$bdir/$id.log" "$bdir/$id.opp$k.log" 2>/dev/null || :
  rm -f "$bdir/$id.pid" "$bdir/$id.t0"
  opp_release "$i"; J_noopp[i]=1 J_stop[i]=0
  J_st[i]=0; busy=$((busy - J_n[i])); memuse=$((memuse - J_chg[i]))
  running=$(printf '%s\n' $running | grep -vx "$i" | tr '\n' ' ' || :)
}

opp_guard() {  # available memory under the low-water mark: stop the newest opportunistic job (SIGTERM to its cloud-run, whose cleanup stops it on the box) before the kernel does
  local i pid now; now=$(bnow); local victim=
  [ "$oppn" -gt 0 ] && [ "$mem_avail_mb" -ge 0 ] || return 0
  [ "$mem_avail_mb" -lt $((mem_total_mb * ${SP2_BATCH_OPP_LOW_PCT:-6} / 100)) ] && [ $((now - last_stop)) -ge "${SP2_BATCH_OPP_STOP_S:-30}" ] || return 0
  for i in $running; do [ "${J_opp[i]:-0}" = 1 ] && [ "${J_stop[i]:-0}" != 1 ] && victim=$i; done  # ($running is in start order: the last is the newest)
  [ -n "$victim" ] || return 0
  pid=$(cat "$bdir/${J_id[victim]}.pid" 2>/dev/null) || return 0
  J_stop[victim]=1 last_stop=$now; opp_stops=$((opp_stops + 1))
  echo "cloud-batch: box memory low ($mem_avail_mb of $mem_total_mb MB available): stopping ${J_id[victim]} (opportunistic, the newest)"
  kill "$pid" 2>/dev/null || :
}
