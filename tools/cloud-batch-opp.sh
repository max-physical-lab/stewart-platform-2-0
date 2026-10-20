# Sourced (bash) by tools/cloud-batch.sh: the preemptible backfill tier ("opportunistic" jobs). A job is CHARGED its peak memory for its whole run (tools/cloud-batch-mem.sh),
# but a memory-heavy job spends most of it far below (rq-b2, charged 51.6 of 54.7 GB, sat at 2 GB for tens of minutes), and the box idled behind the charge. So a job the
# normal rules refuse for the CHARGED memory may start opportunistically when the box MEASURES room, best-effort QoS:
#   admit   the box's measured memory only: used (MemTotal - MemAvailable of the newest reading) + the full charge of every guaranteed job under SP2_BATCH_OPP_RAMP_S (300) s
#           old (still ramping to its peak) + the job's charge (SP2_BATCH_OPP_CHARGE_PCT of it, 100) + a reserve (SP2_BATCH_OPP_RESERVE_PCT, 15, of the lane share) <= the lane
#           share (MEMFULL). NO CPU condition (the CPU is a rate): only a thrash guard, the 60 s mean runnable load (loadavg x 100, load_c) under SP2_BATCH_LOAD_MAX_PCT (150) % of the vCPUs. Also: no test gate
#           about, busy + n under the hard cap (CAP), SP2_BATCH_OPP_GAP_S (20) s since the last start, a fresh memory reading, a job that was never killed, not the starved head.
#   account an opportunistic job is outside the budget: no charged memory (memuse), no head reservation, not in the slot test of the guaranteed jobs (oppn is subtracted);
#           it is in busy (display, the hard cap) and status shows opp=<running opportunistic jobs>.
#   kill    its processes run at oom_score_adj 1000 (tools/cloud-job.sh, cloud-run.sh --opp), so the kernel kills it first if a guaranteed job grows into its peak; with
#           available memory under SP2_BATCH_OPP_LOW_PCT (6) of the RAM, or a test gate live, the batch stops the newest one itself (SIGTERM, at most one per SP2_BATCH_OPP_STOP_S = 30 s).
#   requeue a killed one (exit 137, or the stop above) goes back to the queue, no failure, no retry burned, never opportunistic again (it waits for the normal rules);
#           the journal event `noopp <id>` keeps that across a runner restart.
#           A starved head (the widest job that has not fit for 2+ ticks) is never started opportunistically.
#           Only the systemd path requeues: the kernel's kill reaches the unit (OOMPolicy=kill), the job is gone without an exit file and cloud-run reports 137. Without systemd
#           (SP2_NO_SYSTEMD, never the box) a killed job exits with whatever its own shell makes of it (1, 137); that is not guessed from the log, it is a failure.
# The reserve is a fixed share of the lane, not the guaranteed jobs' unrealised peak (charge - current): with rq-b2 that is 49.6 GB and leaves 3 GB, i.e. no tier at all;
# the kernel's kill order and the low-water stop are what keep a guaranteed job whole when it grows.

mem_measure() {  # mem_avail_mb, mem_total_mb (kB -> MB), load_c (loadavg x 100): the newest reading's when it is fresh (SP2_BATCH_CPU_STALE_S), else -1
  local t b c mt ma la; mem_avail_mb=-1 mem_total_mb=0 load_c=-1
  read -r t b c mt ma la <<< "$(tail -n 1 "$bdir/cpu.log" 2>/dev/null)" || :
  [ -n "${ma:-}" ] && [ $(($(bnow) - t)) -le "${SP2_BATCH_CPU_STALE_S:-30}" ] || return 0
  mem_avail_mb=$((ma / 1024)) mem_total_mb=$((mt / 1024))
  case "${la:-}" in ''|*[!0-9]*) ;; *) load_c=$la ;; esac
}

opp_ramp_mb() {  # the full charge of every guaranteed job started less than SP2_BATCH_OPP_RAMP_S (300) s ago: it is still ramping, the box's reading does not show its
  # peak yet (r5: rq-p2 started on 7.7 GB used beside an n=24 and an n=12 job a minute old, and the box ran out). Opportunistic jobs are not counted: the reading has them.
  local j now t0 sum=0; now=$(bnow)
  for j in $running; do
    [ "${J_opp[j]:-0}" != 1 ] || continue
    t0=$(cat "$bdir/${J_id[j]}.t0" 2>/dev/null) || continue
    if [ $((now - t0)) -lt "${SP2_BATCH_OPP_RAMP_S:-300}" ]; then sum=$((sum + J_chg[j])); fi
  done
  echo "$sum"
}

opp_fits() {  # opp_fits <index>: may this job start opportunistically now? (the conditions in the header)
  local i=$1
  [ "${SP2_BATCH_OPP:-1}" != 0 ] && [ "${J_noopp[i]:-0}" != 1 ] && [ "$i" != "${starved:-}" ] && [ "$mem_avail_mb" -ge 0 ] && [ "$MEMFULL" -gt 0 ] || return 1
  [ "$gates_live" -eq 0 ] && [ $((busy + J_n[i])) -le "$CAP" ] || return 1  # (no test gate about; the processes forked stay under the hard cap)
  [ $(($(bnow) - last_start)) -ge "${SP2_BATCH_OPP_GAP_S:-20}" ] || return 1  # (the probe runs every 10 s: the next reading has seen the last start)
  [ "$load_c" -lt 0 ] || [ "$load_c" -lt $((nvcpu * ${SP2_BATCH_LOAD_MAX_PCT:-150})) ] || return 1  # thrash guard: the 60 s mean runnable load (loadavg) is under 1.5 x vCPU (at 54 on 32 the ssh to the box timed out)
  [ $((mem_total_mb - mem_avail_mb + $(opp_ramp_mb) + J_n[i] * J_mb[i] * ${SP2_BATCH_OPP_CHARGE_PCT:-100} / 100 + MEMFULL * ${SP2_BATCH_OPP_RESERVE_PCT:-15} / 100)) -le "$MEMFULL" ]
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
  q_lock; j_emit noopp "$id"; q_unlock  # (journal: a restarted runner must not start it opportunistically again; old readers skip an event they do not know)
  J_st[i]=0; busy=$((busy - J_n[i])); memuse=$((memuse - J_chg[i]))
  running=$(printf '%s\n' $running | grep -vx "$i" | tr '\n' ' ' || :)
}

opp_guard() {  # stop the newest opportunistic job (SIGTERM to its cloud-run, whose cleanup stops it on the box), one per SP2_BATCH_OPP_STOP_S, when
  # available memory is under the low-water mark (before the kernel acts), or a test gate is live (its workers want the memory: the batch goes on within the reserve, nothing is added above it)
  local i pid now why; now=$(bnow); local victim=
  [ "$oppn" -gt 0 ] && [ $((now - last_stop)) -ge "${SP2_BATCH_OPP_STOP_S:-30}" ] || return 0
  if [ "$gates_live" -gt 0 ]; then why="a test gate is live"
  elif [ "$mem_avail_mb" -ge 0 ] && [ "$mem_avail_mb" -lt $((mem_total_mb * ${SP2_BATCH_OPP_LOW_PCT:-6} / 100)) ]; then why="box memory low ($mem_avail_mb of $mem_total_mb MB available)"
  else return 0; fi
  for i in $running; do [ "${J_opp[i]:-0}" = 1 ] && [ "${J_stop[i]:-0}" != 1 ] && victim=$i; done  # ($running is in start order: the last is the newest)
  [ -n "$victim" ] || return 0
  pid=$(cat "$bdir/${J_id[victim]}.pid" 2>/dev/null) || return 0
  J_stop[victim]=1 last_stop=$now; opp_stops=$((opp_stops + 1))
  echo "cloud-batch: $why: stopping ${J_id[victim]} (opportunistic, the newest)"
  kill "$pid" 2>/dev/null || :
}
