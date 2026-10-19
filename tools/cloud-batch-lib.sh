# Sourced (bash) by tools/cloud-batch.sh: the queue lock, the scheduler loop and the summary.
# Expects from the caller: $Q $D $RUN $bdir $SLOTS $nvcpu $t_start $summary $TAB; globals $running (indices) $busy.

q_lock() {  # mkdir is atomic everywhere; a lock older than 60 s is a dead holder's
  local i=0
  until mkdir "$Q.lock" 2>/dev/null; do
    [ "$(mtime_age "$Q.lock")" -lt 60 ] || { rmdir "$Q.lock" 2>/dev/null || :; continue; }
    i=$((i + 1)); [ $i -lt 200 ] || { echo "cloud-batch: queue lock stuck ($Q.lock)" >&2; exit 1; }
    sleep 0.05
  done
}
q_unlock() { rmdir "$Q.lock" 2>/dev/null || :; }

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

load_jobs() {  # fills J_id[] J_owner[] J_ref[] J_n[] J_est[] J_paths[] J_cmd[] from the LPT-ordered list
  N=0
  while IFS="$TAB" read -r id owner ref n est paths cmd; do
    J_id[N]=$id J_owner[N]=$owner J_ref[N]=$ref J_n[N]=$n J_est[N]=$est J_paths[N]=$paths J_cmd[N]=$cmd
    J_st[N]=0; N=$((N + 1))
  done <<< "$1"
}

start_job() {  # start_job <index>
  local i=$1 id p; id=${J_id[i]}
  local -a paths=()
  IFS=, read -ra paths <<< "${J_paths[i]}" || :
  ( exec bash "$RUN" -w "${J_n[i]}" "${J_ref[i]}" "${J_cmd[i]}" ${paths[@]+"${paths[@]}"} ) > "$bdir/$id.log" 2>&1 &
  p=$!
  echo "$p" > "$bdir/$id.pid"; date +%s > "$bdir/$id.t0"
  J_st[i]=1; running="$running $i"; busy=$((busy + J_n[i]))
  echo "cloud-batch: start $id (${J_owner[i]}, n=${J_n[i]}, est ${J_est[i]} min) busy=$busy/$SLOTS"
}

record_end() {  # record_end <index> <exit> <status>: done/failed/stalled leave the queue; killed (interrupted) stay
  local i=$1 rc=$2 st=$3 id=${J_id[$1]} t1 wall line
  [ "${J_st[i]}" = 1 ] || return 0
  t1=$(date +%s); wall=$((t1 - $(cat "$bdir/$id.t0")))
  echo "$rc $wall $st" > "$bdir/$id.exit"
  J_st[i]=2; busy=$((busy - J_n[i]))
  running=$(printf '%s\n' $running | grep -vx "$i" | tr '\n' ' ' || :)
  [ "$st" != killed ] || return 0
  q_lock
  line=$(grep -m1 "^$id$TAB" "$Q" || :)
  if [ -n "$line" ]; then
    printf '%s\t%s\t%s\t%s\n' "$line" "$rc" "$wall" "$st" >> "$D"
    awk -F'\t' -v id="$id" '$1 != id' "$Q" > "$Q.tmp.$$" && mv "$Q.tmp.$$" "$Q"
  fi
  q_unlock
  echo "cloud-batch: end $id $st exit=$rc wall=${wall}s"
}

schedule() {  # schedule <lpt-ordered queue lines>: runs until every job has ended
  local i pid rc stall=${SP2_BATCH_STALL_S:-1200} poll=${SP2_BATCH_POLL:-5} left
  while :; do
    for i in $running; do
      pid=$(cat "$bdir/${J_id[i]}.pid")
      if ! kill -0 "$pid" 2>/dev/null; then
        wait "$pid" && rc=0 || rc=$?
        if [ $rc -eq 0 ]; then record_end "$i" 0 done; else record_end "$i" "$rc" failed; fi
      elif [ "$(mtime_age "$bdir/${J_id[i]}.log")" -ge "$stall" ]; then
        echo "cloud-batch: ${J_id[i]} silent for ${stall}s: killing (stalled)" >&2
        kill_tree "$pid"; wait "$pid" 2>/dev/null || :
        record_end "$i" 124 stalled
      fi
    done
    left=0
    for ((i = 0; i < N; i++)); do
      [ "${J_st[i]}" = 0 ] || continue
      left=1
      # LPT order; a job that does not fit is skipped, so small ones fill the gap. A job wider than
      # the box runs alone.
      if [ $((busy + J_n[i])) -le "$SLOTS" ] || [ "$busy" -eq 0 ]; then start_job "$i"; fi
    done
    [ $left -eq 1 ] || [ -n "${running// /}" ] || break
    sleep "$poll"
  done
}

write_summary() {
  local t1 wall i id rc w st dir
  t1=$(date +%s); wall=$((t1 - t_start))
  {
    echo "# cloud batch $stamp"; echo
    [ $interrupted -eq 0 ] || echo "**Interrupted**: running jobs were killed, unstarted ones stay in the queue."; echo
    echo "| id | owner | exit | wall s | status | copy-back | log |"
    echo "|---|---|---|---|---|---|---|"
    for ((i = 0; i < ${N:-0}; i++)); do
      id=${J_id[i]}; rc=- w=- st="not run" dir=-
      if [ -f "$bdir/$id.exit" ]; then read -r rc w st < "$bdir/$id.exit"; fi
      case ${J_ref[i]} in @work) dir='design/out/cloud/work-*' ;; *) dir=design/out/cloud/$(git rev-parse --short "${J_ref[i]}" 2>/dev/null || echo "${J_ref[i]}") ;; esac
      echo "| $id | ${J_owner[i]} | $rc | $w | $st | $dir | design/out/cloud/batch-$stamp/$id.log |"
    done
    echo
    awk -v wall="$wall" -v v="$nvcpu" -v r="$CLOUD_RATE" 'BEGIN { printf "box wall %d s x %d vCPU = %.2f vCPU·h bought; spend ~$%.2f at $%s/h (boot and shutdown included)\n", wall, v, wall / 3600 * v, wall / 3600 * r, r }'
    for ((i = 0; i < ${N:-0}; i++)); do
      id=${J_id[i]}; [ -f "$bdir/$id.exit" ] && { read -r rc w st < "$bdir/$id.exit"; echo "${J_n[i]} $w"; }
    done | awk -v wall="$wall" -v v="$nvcpu" '{ u += $1 * $2 / 3600 } END {
        b = wall / 3600 * v; printf "used (sum of n x job wall): %.2f vCPU·h = %.0f%% of bought\n", u, (b > 0 ? 100 * u / b : 0) }'
    echo; echo "sar: design/out/cloud/batch-$stamp/sar.txt"
  } > "$summary"
}
