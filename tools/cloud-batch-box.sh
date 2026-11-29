# Sourced (bash) by tools/cloud-batch.sh: does the box answer (and a box that is not there is started in the background), why cloud-up cannot give one, and how many slots it has.
# Expects the globals of cloud-batch.sh ($UP $bdir $last_ok $retry_at $up_pid $gate_since $paused ...).

box_gate() {  # 0: the box answers (asked at most every SP2_BATCH_CHECK_S s); 1: not now. A box that does not answer is started by cloud-up IN THE
  # BACKGROUND: the scheduler's ticks (status file, lease, give-up clock) go on while it boots, and only SP2_BATCH_UP_GRACE_S (3) s of each tick are spent waiting.
  local now i rc=0; now=$(bnow)
  if [ -z "$up_pid" ]; then
    [ $((now - last_ok)) -ge "${SP2_BATCH_CHECK_S:-20}" ] || return 0
    [ "$now" -ge "$retry_at" ] || return 1
    if bash "$UP" --check >/dev/null 2>&1; then last_ok=$now; return 0; fi
    bash "$UP" >> "$bdir/up.log" 2>&1 & up_pid=$!
    [ -n "$gate_since" ] || gate_since=$now
  fi
  for ((i = 0; i < ${SP2_BATCH_UP_GRACE_S:-3} * 20; i++)); do kill -0 "$up_pid" 2>/dev/null || break; sleep 0.05; done
  kill -0 "$up_pid" 2>/dev/null && return 1  # still starting: the next tick looks again
  wait "$up_pid" || rc=$?
  up_pid=
  if [ $rc -eq 0 ]; then
    last_ok=$(bnow); [ $paused -eq 0 ] || echo "cloud-batch: the box answers again; scheduling resumes"; paused=0 gate_since=; return 0
  fi
  [ $paused -ne 0 ] || echo "cloud-batch: the box does not answer (cloud-up failed, see $bdir/up.log); scheduling paused, retrying every ${SP2_BATCH_RETRY_S:-20}s"
  paused=1; retry_at=$(( $(bnow) + ${SP2_BATCH_RETRY_S:-20} )); return 1
}

gate_blocked() {  # prints why cloud-up cannot give this batch a box when it is the budget or the quota (waiting does not fix those), else returns 1
  local t; t=$(tail -n 20 "$bdir/up.log" 2>/dev/null) || return 1
  case $t in
    *"has reached the"*"budget"*) echo "the budget is spent (cloud-up: $(printf '%s\n' "$t" | grep 'has reached the' | tail -1))" ;;
    *MaxSpotInstanceCountExceeded*|*VcpuLimitExceeded*|*InstanceLimitExceeded*) echo "the spot vCPU quota is full ($(printf '%s\n' "$t" | grep -E 'Exceeded' | tail -1))" ;;
    *) return 1 ;;
  esac
}

box_slots() {  # box_slots <vCPU> <GB RAM, 0 unknown>: 1.25 x vCPU. The RAM is no longer a flat 1.5 GB a slot (at 40 slots on 62 GB a batch peaked at
  # 60.8 GB and a job's workers died of memory; a flat figure is also wrong both ways): every job is charged its measured GB (fits, MEMBUDGET) and the
  # box's lane waits for memory (tools/lane.sh). SP2_BATCH_GB_PER_SLOT=<GB> brings the flat cap back.
  local s=$(( $1 * 5 / 4 )) m
  if [ "${2:-0}" -gt 0 ] && [ -n "${SP2_BATCH_GB_PER_SLOT:-}" ]; then
    m=$(awk -v g="$2" -v p="$SP2_BATCH_GB_PER_SLOT" 'BEGIN { print int(g * 0.9 / p) }')
    [ "$m" -ge "$s" ] || s=$m
  fi
  echo "$s"
}

infra_failure() {  # infra_failure <index> <exit> <wall s>: 0 when the exit is the box's, not the job's. Sets infra_free (1 = no retry spent) and infra_up.
  # Any exit, when the box answers with an uptime shorter than the job's wall: it stopped and started under the job, whatever ran there is gone,
  # and that is free (2026-10-20 r5: the hard cap stopped the box mid-batch, its jobs were killed as stalled and their ships burned the retries),
  # up to SP2_BATCH_FREE (3) times a job: one that keeps taking the box down with it (OOM, panic) is then counted like any other.
  # The --check is shared for SP2_BATCH_INFRA_CACHE_S (10) s: 14 jobs ending at once (r5) cost one ssh, not 14 inside one tick.
  # Else at most SP2_BATCH_RETRIES (2) times a job: any exit while the box does not answer; 69 (could not ship) / 255 (ssh) within SP2_BATCH_INFRA_S
  # (60) of its start. (75, "the job may or may not have started", with the box up is a failure to look at, never a blind rerun.)
  local rc now; now=$(bnow)
  infra_free=0
  if [ $((now - infra_at)) -ge "${SP2_BATCH_INFRA_CACHE_S:-10}" ]; then
    infra_rc=0; infra_up=$(bash "$UP" --check 2>/dev/null) || infra_rc=$?
    case $infra_up in ''|*[!0-9]*) infra_up= ;; esac
    infra_at=$now
  fi
  rc=$infra_rc
  [ $rc -ne 4 ] || rc=0  # 4 (cloud-up --check): the box answers but has no needrestart override; box_gate's plain cloud-up runs its prep on it
  if [ $rc -eq 0 ] && [ -n "$infra_up" ] && [ "$((infra_up + now - infra_at))" -lt "$3" ] && [ "${J_free[$1]:-0}" -lt "${SP2_BATCH_FREE:-3}" ]; then
    infra_free=1; return 0
  fi
  [ "${J_try[$1]:-0}" -lt "${SP2_BATCH_RETRIES:-2}" ] || return 1
  [ $rc -eq 0 ] || return 0
  case $2 in 69|255) [ "$3" -lt "${SP2_BATCH_INFRA_S:-60}" ] ;; *) return 1 ;; esac
}
