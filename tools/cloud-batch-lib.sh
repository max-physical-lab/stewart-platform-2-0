# Sourced (bash) by tools/cloud-batch.sh: the queue lock, the live scheduler loop and the summary.
# Expects from the caller: $Q $D $RUN $bdir $SLOTS $nvcpu $t_start $summary $TAB $top $follow; the function
# jobs_lpt; globals $running (indices) $busy $pend $order $N and the J_* arrays.

bnow() {  # the scheduler's clock: SP2_BATCH_CLOCK (a file holding epoch seconds; tests drive it) else the wall clock
  if [ -n "${SP2_BATCH_CLOCK:-}" ]; then cat "$SP2_BATCH_CLOCK"; else date +%s; fi
}
bsleep() {  # one pause between scheduler ticks. SP2_BATCH_TICKS=<dir> (tests): lock-step instead of a timer: after tick N the scheduler
  # writes <dir>/done.N and waits for <dir>/go.N, so nothing depends on how fast the machine is
  if [ -z "${SP2_BATCH_TICKS:-}" ]; then sleep "${SP2_BATCH_POLL:-5}"; return; fi
  tick_n=$((tick_n + 1))
  : > "$SP2_BATCH_TICKS/done.$tick_n"
  # (SP2_BATCH_WATCH_PID: the test that drives this run. When it is gone, killed or crashed with its teardown skipped, nobody will ever write
  # go.N: the run ends instead of polling for hours as an orphan)
  until [ -e "$SP2_BATCH_TICKS/go.$tick_n" ]; do
    sleep 0.01
    [ -z "${SP2_BATCH_WATCH_PID:-}" ] || kill -0 "$SP2_BATCH_WATCH_PID" 2>/dev/null || exit 143
  done
}

kill_tree() {  # kill_tree <pid>: the process and everything below it (ssh, tar, the job's shells)
  local p=${1:-} c
  [ -n "$p" ] || return 0
  for c in $(pgrep -P "$p" 2>/dev/null || :); do kill_tree "$c"; done
  kill "$p" 2>/dev/null || :
}

fetch_sar() {  # fetch_sar <out>: CPU utilisation history of the box, before it goes down
  if [ -n "${SP2_BATCH_SAR:-}" ]; then bash -c "$SP2_BATCH_SAR" sar "$1"; return; fi
  ( tool=cloud-batch; . "$here/cloud-lib.sh"
    cloud_find_lane && [ -n "$lane_ip" ] || { echo "no running lane box" > "$1"; exit 0; }
    ssh_ "ubuntu@$lane_ip" 'sar -u 2>&1 || sar -u 1 1 2>&1' > "$1" 2>&1 ) || :
}

job_index() {  # job_index <id>: array index of a known job, else nothing
  local k
  for ((k = 0; k < N; k++)); do if [ "${J_id[k]}" = "$1" ]; then echo "$k"; return 0; fi; done
  return 0
}

refresh_jobs() {  # re-read the queue (under the lock): unseen ids are appended to the J_* arrays;
  # $order = indices of the not-yet-started jobs, highest priority then longest est first.
  local list id owner ref n est paths cmd dir prio mem ah added i
  q_lock; list=$(jobs_lpt); q_unlock
  order=
  [ -n "$list" ] || return 0
  while IFS="$TAB" read -r id owner ref n est paths cmd dir prio mem ah added; do
    i=$(job_index "$id")
    if [ -z "$i" ]; then
      if [ "$ah" = - ] && [ "${SP2_BATCH_SNAPSHOT:-1}" != 0 ] && [ "${SP2_BATCH_UNPINNED:-hold}" != run ]; then  # a spec without its products: not startable as specified
        q_lock; j_emit hold "$id"; q_unlock
        echo "cloud-batch: HOLD $id ($owner, ${dir:-$top}): no product snapshot (an old tool queued it, or SP2_BATCH_SNAPSHOT=0): starting it would ship that checkout's CURRENT web/assets and cad/out, not the ones it was queued with. 'cloud-batch.sh edit $id --pin' snapshots what is there now (new id); SP2_BATCH_UNPINNED=run starts such jobs anyway" >&2
        continue
      fi
      i=$N; N=$((N + 1)); [ "$paths" != - ] || paths=; newjobs=1
      J_id[i]=$id J_owner[i]=$owner J_ref[i]=$ref J_n[i]=$n J_est[i]=$est J_paths[i]=$paths J_cmd[i]=$cmd
      J_dir[i]=${dir:-$top}; J_st[i]=0; J_try[i]=0; J_blk[i]=0; J_prio[i]=$prio J_mem[i]=$mem J_ah[i]=$ah J_add[i]=$added
      J_mb[i]=2000 J_mk[i]=default J_cf[i]=800 J_noopp[i]=0 J_save[i]=0
      ! awk -F'\t' -v id="$id" '$2 == "noopp" && $3 == id { f = 1 } END { exit !f }' "$J" 2>/dev/null || J_noopp[i]=1  # (a job the box took back once, in an earlier run too)
    fi
    if [ "${J_st[i]}" = 0 ]; then order="$order $i"; fi
  done <<< "$list"
  mem_sync
}

start_job() {  # start_job <index>: cloud-run with the job's checkout as cwd, so its web/assets, cad/out ship from there
  local i=$1 id p; id=${J_id[i]}
  local -a paths=()
  IFS=, read -ra paths <<< "${J_paths[i]}" || :
  local -a ex=()
  [ "${J_ah[i]}" = - ] || ex=(--assets "${J_ah[i]}")  # the set the job was queued with, not whatever the tree holds now
  [ "$over" != 2 ] || ex+=(--opp)  # (opportunistic: oom_score_adj 1000 and a lane of its own on the box)
  ex+=(--mem "$(awk -v m="${J_mb[i]}" 'BEGIN { printf "%.2f", m / 1000 }')" --lane-prio $((4 - ${J_prio[i]:-1})))  # the box's lane charges the memory; gate 1 … filler 4: lane-prio 0 is for REAL test gates only (it leaves $CLOUD_STATE/gate.<pid>, which holds the whole batch)
  ( cd "${J_dir[i]}" && exec bash "$RUN" -w "${J_n[i]}" ${ex[@]+"${ex[@]}"} "${J_ref[i]}" "${J_cmd[i]}" ${paths[@]+"${paths[@]}"} ) > "$bdir/$id.log" 2>&1 &
  p=$!
  echo "$p" > "$bdir/$id.pid"; bnow > "$bdir/$id.t0"
  J_chg[i]=$((J_n[i] * J_mb[i])); J_st[i]=1; running="$running $i"; busy=$((busy + J_n[i])); J_opp[i]=0 J_stop[i]=0
  if [ "$over" = 2 ]; then J_opp[i]=1 J_chg[i]=0; oppn=$((oppn + J_n[i])); opp_starts=$((opp_starts + 1)); fi  # (no charged memory: the box's measured room)
  memuse=$((memuse + J_chg[i]))
  J_osz[i]=-1 J_oat[i]=$(bnow) last_start=$(bnow)  # (stall watch: the log's size and when it last changed)
  echo "$id ${J_n[i]} ${J_cmd[i]} busy=$busy" >> "$bdir/starts"  # in start order, written by the scheduler itself
  q_lock; j_emit start "$id"; q_unlock
  [ "${J_ah[i]}" != - ] || [ "${SP2_BATCH_SNAPSHOT:-1}" = 0 ] || echo "cloud-batch: WARNING $id is UNPINNED (SP2_BATCH_UNPINNED=run): it ships ${J_dir[i]}'s current products" >&2
  echo "cloud-batch: start $id (${J_owner[i]}, n=${J_n[i]}, est ${J_est[i]} min, ${J_dir[i]}) busy=$busy/$SLOTS mem=$((memuse / 1000))/$((MEMBUDGET / 1000)) GB (this job ${J_mb[i]} MB x ${J_n[i]}, ${J_mk[i]})"
}

record_end() {  # record_end <index> <exit> <status>: done/failed/stalled leave the queue; killed (interrupted) stay
  local i=$1 rc=$2 st=$3 id=${J_id[$1]} t1 wall line
  [ "${J_st[i]}" = 1 ] || return 0
  t1=$(bnow); wall=$((t1 - $(cat "$bdir/$id.t0")))
  echo "$rc $wall $st" > "$bdir/$id.exit"
  J_st[i]=2; busy=$((busy - J_n[i])); memuse=$((memuse - J_chg[i])); opp_release "$i"
  running=$(printf '%s\n' $running | grep -vx "$i" | tr '\n' ' ' || :)
  [ "$st" != killed ] || return 0
  # the peak the box measured for this job (its log's @@SP2 peak_gb line) teaches the next estimate of this kind of job, from a run that
  # finished only: a job that died early peaked low (r5 learned 0.01 GB a process from two montecarlo runs that died at startup, then charged ~0)
  if [ "$rc" = 0 ]; then
    ! grep -q '^@@SP2 peak_gb=' "$bdir/$id.log" 2>/dev/null || uv run --no-project python "$MEMTOOL" learn "${J_cmd[i]}" "$bdir/$id.log" || :
    ! grep -q '^@@SP2 cpu_s=' "$bdir/$id.log" 2>/dev/null || uv run --no-project python "$CPUTOOL" learn "${J_cmd[i]}" "$bdir/$id.log" || :  # (the share of n it burned)
  fi
  q_lock; j_emit done "$id" "$rc" "$wall" "$st"; q_unlock  # (no done event for a killed job: it stays queued)
  echo "cloud-batch: end $id $st exit=$rc wall=${wall}s"
}

infra_failure() {  # infra_failure <index> <exit> <wall s>: 0 when the exit is the box's, not the job's (exit 69 = could not ship, 255 = ssh):
  # within SP2_BATCH_INFRA_S (60) of its start, or the box does not answer now; at most SP2_BATCH_RETRIES (2) times a job
  case $2 in 69|255) ;; *) return 1 ;; esac  # (75, "the job may or may not have started", is a failure to look at, never a blind rerun)
  [ "${J_try[$1]:-0}" -lt "${SP2_BATCH_RETRIES:-2}" ] || return 1
  [ "$3" -ge "${SP2_BATCH_INFRA_S:-60}" ] || return 0
  bash "$UP" --check >/dev/null 2>&1 && return 1 || return 0
}

unstart_job() {  # unstart_job <index>: the run did not happen (the box's fault): its slots, memory and pid files back
  local i=$1 id=${J_id[$1]}
  rm -f "$bdir/$id.pid" "$bdir/$id.t0"
  J_st[i]=0; busy=$((busy - J_n[i])); memuse=$((memuse - J_chg[i])); opp_release "$i"
  running=$(printf '%s\n' $running | grep -vx "$i" | tr '\n' ' ' || :)
}

requeue_job() {  # requeue_job <index> <exit> <wall>: back to the queue's not-started jobs (never recorded as a failure)
  local i=$1 id=${J_id[$1]}
  J_try[i]=$(( ${J_try[i]:-0} + 1 ))
  echo "cloud-batch: $id exit $2 after ${3}s is the box, not the job: requeued (${J_try[i]}/${SP2_BATCH_RETRIES:-2}); scheduling pauses until the box answers"
  mv -f "$bdir/$id.log" "$bdir/$id.try${J_try[i]}.log" 2>/dev/null || :
  unstart_job "$i"
  last_ok=0 retry_at=0
}

gone_job() {  # gone_job <index>: cloud-run exit 66, the products the job was queued with are no longer in S3. Infra, not the job: no done event (so no failure
  # and nothing learned), no retry spent (a set does not come back), and HELD so it is neither retried in a loop nor lost: a human re-pins or cancels it
  local i=$1 id=${J_id[$1]} why
  why=$(grep -m1 SET-GONE "$bdir/$id.log" 2>/dev/null | cut -d' ' -f2- || :)
  mv -f "$bdir/$id.log" "$bdir/$id.gone.log" 2>/dev/null || :
  unstart_job "$i"
  q_lock; j_emit hold "$id"; q_unlock
  echo "cloud-batch: HOLD $id: INFRA FAILURE, not the job's: ${why:-its queued build products are gone from S3}. 'cloud-batch.sh edit $id --pin' re-pins (new id) from the checkout's current products, or cancel it" >&2
}

hold_box() {  # a lease on the box, renewed every SP2_BATCH_LEASE_S (60) s in the background: the watchdog does not stop it in the gaps between jobs
  local now; now=$(bnow)
  [ $((now - last_lease)) -ge "${SP2_BATCH_LEASE_S:-60}" ] || return 0
  last_lease=$now
  ( bash "$UP" --lease "$lease_name" >/dev/null 2>&1 ) &
  lease_pid=$!
}

head_eta() {  # head_eta <i>: seconds until the running jobs, each at its estimate, free the slots AND the memory job <i> needs (0 = now)
  local j now; now=$(bnow)  # slots alone are not enough: a head that fits the slots but not the memory would wait forever (10-20)
  for j in $running; do echo "$(( $(cat "$bdir/${J_id[j]}.t0") + J_est[j] * 60 - now )) $([ "${J_opp[j]}" = 1 ] && echo 0 || echo "${J_n[j]}") ${J_chg[j]}"; done \
    | sort -n | awk -v b="$((busy - oppn))" -v s="$CAP" -v need="${J_n[$1]}" -v m="$memuse" -v mb="$MEMBUDGET" -v nm="$(( J_n[$1] * J_mb[$1] ))" '
        function ok() { return ((b + need <= s && (mb <= 0 || m + nm <= mb)) || b == 0) }
        { if (ok()) { print 0; done = 1; exit } b -= $2; m -= $3; if (ok()) { print ($1 < 0 ? 0 : $1); done = 1; exit } }
        END { if (!done) print (ok() ? 0 : 999999999) }'
}

head_waits() {  # head_waits <i> <head>: starting <i> now would take slots or memory the starved head needs. Guaranteed jobs only: an opportunistic one is outside both
  # books (busy - oppn, as in slot_ok / fits / head_eta)
  [ $((busy - oppn + J_n[$1] + J_n[$2])) -gt "$CAP" ] || { [ "$MEMBUDGET" -gt 0 ] && [ $((memuse + J_n[$1] * J_mb[$1] + J_n[$2] * J_mb[$2])) -gt "$MEMBUDGET" ]; }
}

start_pending() {  # LPT order, but the widest waiting job is not starved by narrower ones (what lane.sh's queue does with RAM):
  # the head is the widest job that has not fit for at least 2 consecutive ticks (ties: LPT order). While it does not fit, later jobs
  # get only the slots and memory left after setting its need aside, unless their estimate is shorter than the time until it can
  # start (conservative backfill: they are out of the way before the head needs the slots and the memory).
  local i head= eta=
  for i in $order; do
    if [ "${J_blk[i]:-0}" -ge 2 ] && { [ -z "$head" ] || [ "${J_n[i]}" -gt "${J_n[head]}" ]; }; then head=$i; fi
  done
  starved=$head  # (the widest job that has not fit for 2+ ticks has the biggest charge and would be the likeliest kill: never opportunistic, tools/cloud-batch-opp.sh)
  if [ -n "$head" ] && [ $gate -eq 1 ] && admit "$head"; then start_job "$head"; started_over "$head"; J_blk[head]=0; head= starved=; fi
  for i in $order; do
    [ "${J_st[i]}" = 0 ] || continue
    if [ $gate -eq 0 ]; then pend=$((pend + 1)); continue; fi
    if ! admit "$i"; then
      J_blk[i]=$(( ${J_blk[i]:-0} + 1 )); pend=$((pend + 1))
      ! slot_ok "$i" || memblk=1  # the slots had room: it is the memory that holds this job back
      continue
    fi
    if [ -n "$head" ] && [ "$i" != "$head" ] && [ "$over" != 2 ]; then  # (an opportunistic job is outside the head's slots and memory)
      if head_waits "$i" "$head"; then
        [ -n "$eta" ] || eta=$(head_eta "$head")
        if [ $((J_est[i] * 60)) -ge "$eta" ]; then
          # too long to backfill in front of the head: the opportunistic tier takes it instead (outside the head's slots and memory,
          # killed first if the box runs short). 10-21: a 30-wide head waited on memory, every later job fitted the budget and was
          # held for the head, none was offered here: 161 queued, 8 of 40 slots busy.
          opp_fits "$i" || { pend=$((pend + 1)); continue; }
          over=2
        fi
      fi
    fi
    start_job "$i"; started_over "$i"; J_blk[i]=0
  done
}

write_status() {  # $bdir/status: the numbers `list --running` and other sessions read
  printf 'busy=%d slots=%d running=%d queued=%d memmb=%d membudgetmb=%d gates=%d cpudc=%d over=%d opp=%d cap=%d load=%d t=%d\n' "$busy" "$SLOTS" "$(set -- $running; echo $#)" "$pend" "$memuse" "$MEMBUDGET" "$gates_live" "$cpu_meas" "$over_starts" "$(set -- $(for i in $running; do [ "${J_opp[i]:-0}" = 1 ] && echo $i; done); echo $#)" "$CAP" "$load_c" "$(bnow)" > "$bdir/status.tmp" \
    && mv "$bdir/status.tmp" "$bdir/status"
}

schedule() {  # runs until the queue is drained (and, with --follow M, has stayed so for M minutes)
  local i pid rc now t0 wall gate sz why low=0 idle=0 stall=${SP2_BATCH_STALL_S:-1200} ms=${SP2_BATCH_MIN_S:-60} dt gbox prev_t= prev_idle=0 prev_memblk=0 prev_hold=0 memblk=0 prev_q=0 prev_low=0
  while :; do
    now=$(bnow)
    for i in $running; do
      pid=$(cat "$bdir/${J_id[i]}.pid")
      if ! kill -0 "$pid" 2>/dev/null; then
        wait "$pid" && rc=0 || rc=$?
        t0=$(cat "$bdir/${J_id[i]}.t0"); wall=$((now - t0))
        if [ $rc -eq 0 ]; then record_end "$i" 0 done
        elif [ $rc -eq 66 ]; then gone_job "$i"
        elif opp_lost "$i" "$rc"; then requeue_opp "$i" "$rc" "$wall"
        elif infra_failure "$i" "$rc" "$wall"; then requeue_job "$i" "$rc" "$wall"
        else record_end "$i" "$rc" failed; fi
      else  # still running: a log that has not grown for $stall s is a stalled job
        sz=$(( $(wc -c < "$bdir/${J_id[i]}.log" 2>/dev/null || echo 0) ))
        if [ "$sz" != "${J_osz[i]}" ]; then J_osz[i]=$sz J_oat[i]=$now J_save[i]=0
        elif [ $((now - J_oat[i])) -ge "$stall" ] && stall_check "$i" "$now" "$stall"; then  # (tools/cloud-batch-stall.sh: silent AND no CPU on the box)
          echo "cloud-batch: ${J_id[i]} silent for $((now - J_oat[i]))s and $why: killing (stalled)" >&2
          stall_kills=$((stall_kills + 1))
          kill_tree "$pid"; wait "$pid" 2>/dev/null || :
          record_end "$i" 124 stalled
        fi
      fi
    done
    if [ -n "$prev_t" ]; then  # the waste of the last tick's state, for as long as it lasted (the KPI: idle slots with work queued, memory-blocked, held for a gate)
      dt=$((now - prev_t))
      idle_work_slot_s=$((idle_work_slot_s + prev_idle * dt)); [ "$prev_memblk" != 1 ] || mem_blocked_s=$((mem_blocked_s + dt)); [ "$prev_hold" != 1 ] || gate_held_s=$((gate_held_s + dt))
      [ "$prev_q" != 1 ] || { queued_s=$((queued_s + dt)); [ "$prev_low" != 1 ] || lowload_s=$((lowload_s + dt)); }  # (measured: jobs queued while the box's load was under its vCPUs)
    fi
    refresh_jobs  # jobs `add`ed while the run goes are scheduled like the first ones
    hold_box
    set_budget
    pend=0 gate=1 memblk=0
    [ -z "${order// /}" ] || box_gate || gate=0  # no box (stopped, or ssh dead): nothing starts until it answers
    if [ $gate -eq 0 ] && [ -n "$gate_since" ] && [ $((now - gate_since)) -ge $(( ${SP2_BATCH_GIVEUP_MIN:-20} * ms )) ] && why=$(gate_blocked); then
      echo "cloud-batch: giving up: no box for $(( (now - gate_since) / ms )) min, $why; the queued jobs stay queued"
      giveup=1; break
    fi
    if [ $gate -eq 1 ]; then cpu_tick; cpu_meas=$(cpu_measure); mem_measure; opp_guard; else cpu_meas=-1 mem_avail_mb=-1 load_c=-1; fi  # (the box's measured busy cores: the over-the-slots admission, tools/cloud-batch-cpu.sh)
    gbox=$gate; [ "$gate_hold" != 1 ] || gate=0  # (a gate holds the batch: jobs count as pending, none starts)
    start_pending; gate=$gbox
    write_status
    prev_t=$now prev_idle=0 prev_memblk=$memblk prev_hold=$gate_hold prev_q=0 prev_low=0
    if [ "$pend" -gt 0 ] && [ "$load_c" -ge 0 ]; then prev_q=1; [ "$load_c" -ge $((nvcpu * 100)) ] || prev_low=1; fi
    [ "$pend" -eq 0 ] || prev_idle=$((SLOTS > busy ? SLOTS - busy : 0))
    if [ $((busy * 100)) -lt $((SLOTS * 60)) ]; then  # nudge: under 60 % of the slots for more than 3 minutes
      [ $low -ne 0 ] || low=$now
      if [ $((now - low)) -gt $((3 * ms)) ]; then echo "cloud-batch: box underused (busy $busy/$SLOTS): add jobs"; low=$now; fi
    else low=0; fi
    if [ "$pend" -eq 0 ] && [ -z "${running// /}" ]; then
      [ $idle -ne 0 ] || idle=$now
      [ $((now - idle)) -lt $((follow * ms)) ] || break
    else idle=0; fi
    bsleep
  done
}

write_summary() {
  local t1 wall i id rc w st dir
  t1=$(bnow); wall=$((t1 - t_start))
  {
    echo "# cloud batch $stamp"; echo
    [ $interrupted -eq 0 ] || echo "**Interrupted**: running jobs were killed, unstarted ones stay in the queue."; echo
    echo "| id | owner | exit | wall s | status | copy-back | log |"
    echo "|---|---|---|---|---|---|---|"
    for ((i = 0; i < ${N:-0}; i++)); do
      id=${J_id[i]}; rc=- w=- st="not run" dir=-
      if [ -f "$bdir/$id.exit" ]; then read -r rc w st < "$bdir/$id.exit"; fi
      case ${J_ref[i]} in @work) dir='design/out/cloud/work-*' ;; *) dir=design/out/cloud/$(git -C "${J_dir[i]}" rev-parse --short "${J_ref[i]}" 2>/dev/null || echo "${J_ref[i]}") ;; esac
      echo "| $id | ${J_owner[i]} | $rc | $w | $st | $dir | design/out/cloud/batch-$stamp/$id.log |"
    done
    echo
    awk -v wall="$wall" -v v="$nvcpu" -v r="${box_rate:-$CLOUD_RATE}" 'BEGIN { printf "box wall %d s x %d vCPU = %.2f vCPU·h bought; spend ~$%.2f at $%s/h (boot and shutdown included)\n", wall, v, wall / 3600 * v, wall / 3600 * r, r }'
    for ((i = 0; i < ${N:-0}; i++)); do
      id=${J_id[i]}; [ -f "$bdir/$id.exit" ] && { read -r rc w st < "$bdir/$id.exit"; echo "${J_n[i]} $w"; }
    done | awk -v wall="$wall" -v v="$nvcpu" '{ u += $1 * $2 / 3600 } END {
        b = wall / 3600 * v; printf "used (sum of n x job wall): %.2f vCPU·h = %.0f%% of bought\n", u, (b > 0 ? 100 * u / b : 0) }'
    echo; echo "sar: design/out/cloud/batch-$stamp/sar.txt"
  } > "$summary"
}

write_kpi() {  # the batch's KPI line (kpi.jsonl next to the batch dirs) and the same block at the end of its summary (tools/cloud_kpi.py)
  local out
  { echo "over_starts=$over_starts"; echo "opp_starts=$opp_starts"; echo "opp_kills=$opp_kills"; echo "opp_stops=$opp_stops"; echo "opp_lost_s=$opp_lost_s"; echo "opp_lost_low_s=$opp_lost_low_s"; echo "opp_lost_oom_s=$opp_lost_oom_s"; echo "stall_kills=$stall_kills"; echo "stall_saves=$stall_saves"; echo "queued_s=$queued_s"; echo "lowload_s=$lowload_s"; echo "hard=$HARD"; echo "idle_work_slot_s=$idle_work_slot_s"; echo "mem_blocked_s=$mem_blocked_s"; echo "gate_held_s=$gate_held_s"
    echo "t_start=$t_start"; echo "t_end=$(bnow)"; echo "nvcpu=$nvcpu"; echo "slots=$SLOTS"; echo "rate=${box_rate:-$CLOUD_RATE}"; echo "interrupted=$interrupted"; echo "queue=${Q%.tsv}"; } > "$bdir/meta"
  out=$(uv run --no-project python "$here/cloud_kpi.py" record "$bdir" --out "${SP2_BATCH_OUT:-$top/design/out/cloud}/kpi.jsonl" 2>&1) || out="KPI: failed: $out"
  { echo; echo '```'; printf '%s\n' "$out"; echo '```'; } >> "$summary"
  printf '%s\n' "$out" | tail -1
}
