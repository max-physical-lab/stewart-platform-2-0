#!/bin/bash
# bash tools/cloud-batch.sh add|list|run: "boot -> saturate -> shut down". Heavy jobs are queued
# (design/out/cloud-queue.tsv, SP2_BATCH_QUEUE), then `run` boots the box once, keeps its vCPUs full
# with the queued jobs (longest estimate first, small ones fill the gaps) and terminates it at the end.
#
#   bash tools/cloud-batch.sh add [--dir <checkout>] me HEAD 8 25 design/out/stability 'npm run battery'
#   bash tools/cloud-batch.sh list [--running]
#   bash tools/cloud-batch.sh run [--slots S] [--keep] [--follow M]
#
# Queue TSV columns: id owner ref(sha, or @work) n est_min copy-back-paths(comma; '-' = none) command
# checkout(abs path; absent in old 7-column lines = the checkout `run` is started in). '#' = comment.
# The done file has the queue columns + exit, wall s, status.
# add --dir D: the job's cloud-run runs with D as cwd, so D's web/assets and cad/out ship (default: the
# checkout `add` runs in); ref is resolved in D.
# run: S defaults to 1.25 x the box's vCPUs ($CLOUD_STATE/vcpu, else 32); the sum of running n never
# exceeds S (a job wider than S runs alone). Wide jobs are not starved: the widest job that has not fit for 2+
# consecutive ticks is the head; while it does not fit, later jobs get only S - busy - need(head), unless
# their est is shorter than the time until the running jobs (at their est) free the head's slots (backfill). The queue is re-read on every tick: jobs `add`ed while the
# run goes are scheduled like the first ones. --follow M: once drained, wait up to M minutes for new
# jobs before the summary/--down (default 0 = end when drained; on an empty queue, wait that long for
# the first job before booting). Busy/slots are in <batch dir>/status; `list --running` shows them with
# the running jobs; busy < 60 % of S for 3 min prints a "box underused" line to the log.
# A job with no new log output for 20 min (SP2_BATCH_STALL_S)
# is killed and marked stalled. Ctrl-C / kill: children are killed, the summary is written and the
# box goes down all the same. Finished or failed jobs move to cloud-queue.done.tsv (+ exit, wall s,
# status); jobs killed by an interrupt stay queued. Logs and sar: design/out/cloud/batch-<UTC stamp>/,
# summary: design/out/cloud/batch-<stamp>.md. Helpers: tools/cloud-batch-lib.sh.
# Test hooks: SP2_BATCH_RUN / SP2_BATCH_UP (stub scripts), SP2_BATCH_SAR (command; $1 = output file),
# SP2_BATCH_POLL (seconds between scans), SP2_BATCH_STALL_S, SP2_BATCH_MIN_S (seconds in a "minute" of
# --follow and the 3-minute nudge; default 60). Deterministic tests: SP2_BATCH_CLOCK=<file with epoch seconds> is the
# scheduler's only clock, SP2_BATCH_TICKS=<dir> makes it advance one tick per <dir>/go.N (it writes <dir>/done.N after each).
set -eu
here=$(cd "$(dirname "$0")" && pwd)
top=$(git rev-parse --show-toplevel)
. "$here/cloud-state.sh"
Q=${SP2_BATCH_QUEUE:-$top/design/out/cloud-queue.tsv}
D=${Q%.tsv}.done.tsv
RUN=${SP2_BATCH_RUN:-$here/cloud-run.sh}
UP=${SP2_BATCH_UP:-$here/cloud-up.sh}
TAB=$(printf '\t')
. "$here/cloud-batch-lib.sh"
mkdir -p "$(dirname "$Q")"
declare -a J_id J_owner J_ref J_n J_est J_paths J_cmd J_dir J_st J_try J_blk J_osz J_oat
N=0 running= order= busy=0 pend=0 interrupted=0 downed=0 keep=0 follow=0 SLOTS= stamp= bdir= summary= t_start=0 nvcpu=32 last_ok=0 retry_at=0 paused=0 lease_pid= last_lease=0 lease_name= tick_n=0

vcpus() { cat "$CLOUD_STATE/vcpu" 2>/dev/null || echo 32; }

jobs_lpt() {  # queue lines, longest est first (stable on queue order)
  { grep -v '^#\|^$' "$Q" 2>/dev/null || :; } | awk -F'\t' '{ print NR "\t" $0 }' | sort -t"$TAB" -k6,6nr -k1,1n | cut -f2-
}

cmd_add() {
  local dir=$top
  if [ "${1:-}" = --dir ]; then dir=${2:?add: --dir wants a checkout}; shift 2; fi
  [ $# -eq 6 ] || { echo "usage: cloud-batch.sh add [--dir <checkout>] <owner> <ref> <n> <est_min> <paths,comma> '<cmd>'" >&2; exit 2; }
  local owner=$1 ref=$2 n=$3 est=$4 paths=$5 cmd=$6 sha id
  case "$n$est" in ''|*[!0-9]*) echo "add: n and est_min are whole numbers" >&2; exit 2 ;; esac
  case "$*$dir" in *"$TAB"*|*$'\n'*) echo "add: no tabs or newlines in fields" >&2; exit 2 ;; esac
  dir=$(git -C "$dir" rev-parse --show-toplevel 2>/dev/null) || { echo "add: --dir is not a git checkout" >&2; exit 2; }
  if [ "$ref" = @work ]; then sha=@work; else sha=$(git -C "$dir" rev-parse --verify "$ref^{commit}") || exit 2; fi
  [ -n "$paths" ] || paths=-  # read with a tab IFS would swallow an empty field
  q_lock
  # (the highest id ever queued or finished + 1: a row count collides once rows have left the queue; j32 was handed out twice)
  id=j$(( $( { cat "$Q" "$D" 2>/dev/null || :; } | awk -F'\t' '/^#/ || !NF { next } { i = $1; sub(/^j/, "", i); if (i ~ /^[0-9]+$/ && i + 0 > m) m = i + 0 } END { print m + 0 }' ) + 1 ))
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$id" "$owner" "$sha" "$n" "$est" "$paths" "$cmd" "$dir" >> "$Q"
  q_unlock
  echo "queued $id ($owner, ${sha:0:9}, n=$n, ~${est} min, $dir)"
}

cmd_running() {  # the live run: busy/slots from its status file, then every running job with its elapsed time
  local pid= bd= f id e now busy slots running queued t
  read -r pid bd < "$Q.run" 2>/dev/null || :
  if [ -z "$pid" ] || ! kill -0 "$pid" 2>/dev/null; then echo "no run in progress ($Q.run)"; return 0; fi
  busy=0 slots=0 running=0 queued=0
  eval "$(tr ' ' '\n' < "$bd/status" 2>/dev/null | grep '^[a-z]*=[0-9]*$' || :)"
  echo "run $(basename "$bd"): busy $busy/$slots slots, $running running, $queued queued"
  now=$(bnow)
  for f in "$bd"/*.t0; do
    [ -e "$f" ] || continue
    id=$(basename "$f" .t0)
    if [ -e "$bd/$id.exit" ]; then continue; fi
    e=$((now - $(cat "$f")))
    { grep -m1 "^$id$TAB" "$Q" || echo "$id"; } | awk -F'\t' -v e="$e" '
      { printf "%-6s %-10s n=%-3d est=%-4d elapsed %dm%02ds  %s\n", $1, $2, $4, $5, e / 60, e % 60, $7 }'
  done
}

cmd_list() {
  if [ "${1:-}" = --running ]; then cmd_running; return 0; fi
  [ -n "$(jobs_lpt)" ] || { echo "queue empty ($Q)"; return 0; }
  local s=${SLOTS:-$(( $(vcpus) * 5 / 4 ))}
  jobs_lpt | awk -F'\t' -v s="$s" -v v="$(vcpus)" '
    { printf "%-6s %-10s %-9s n=%-3d est=%-4d %s -> %s\n", $1, $2, substr($3, 1, 9), $4, $5, $7, $6; w += $4 * $5; if ($5 > m) m = $5 }
    END { t = w / s; if (t < m) t = m
          printf "total %d vCPU·min over %d jobs; expected wall ~%.0f min at %d slots (box %d vCPU; longest job %d min)\n", w, NR, t, s, v, m }'
}

finish() {
  local i
  trap - EXIT INT TERM
  set +e
  rm -f "$Q.run"
  for i in $running; do kill_tree "$(cat "$bdir/${J_id[i]}.pid" 2>/dev/null)"; done
  for i in $running; do record_end "$i" 130 killed; done
  fetch_sar "$bdir/sar.txt" 2>/dev/null
  if [ -n "$lease_pid" ]; then kill_tree "$lease_pid"; wait "$lease_pid" 2>/dev/null; fi  # (a late renewal must not land after the release)
  if [ $keep -eq 0 ] && [ $downed -eq 0 ]; then
    downed=1
    # our own end: drops our lease; any other job, batch or lease on the box still refuses (tools/cloud-guard.sh) and the idle watchdog takes it
    bash "$UP" --down --batch-finish "${lease_name:-batch-none}" || echo "cloud-batch: the box stays up: something else is using it (the idle watchdog stops it when that ends)" >&2
  elif [ -n "$lease_name" ]; then bash "$UP" --release "$lease_name" || :; fi
  write_summary
  echo "cloud-batch: summary $summary"
}

cmd_run() {
  while [ $# -gt 0 ]; do case $1 in
    --slots) SLOTS=${2:?}; shift 2 ;;
    --keep) keep=1; shift ;;
    --follow) follow=${2:?}; shift 2 ;;
    *) echo "usage: cloud-batch.sh run [--slots S] [--keep] [--follow M]" >&2; exit 2 ;;
  esac; done
  case "$follow" in ''|*[!0-9]*) echo "run: --follow wants whole minutes" >&2; exit 2 ;; esac
  local t_wait=$(( $(bnow) + follow * ${SP2_BATCH_MIN_S:-60} ))
  until [ -n "$(jobs_lpt)" ]; do  # an empty queue: with --follow, wait for the first job before booting
    [ "$(bnow)" -lt "$t_wait" ] || { echo "cloud-batch: queue empty ($Q)" >&2; exit 1; }
    bsleep
  done
  nvcpu=$(vcpus); SLOTS=${SLOTS:-$(( nvcpu * 5 / 4 ))}
  stamp=$(date -u +%Y%m%dT%H%M%SZ)
  lease_name=batch-$stamp
  bdir=${SP2_BATCH_OUT:-$top/design/out/cloud}/batch-$stamp; mkdir -p "$bdir"  # (SP2_BATCH_OUT: tests keep their runs apart)
  summary=${SP2_BATCH_OUT:-$top/design/out/cloud}/batch-$stamp.md
  t_start=$(bnow)
  trap 'interrupted=1; exit 130' INT TERM
  trap finish EXIT
  echo "$$ $bdir" > "$Q.run"  # `list --running` finds the live run (and its status file) here
  refresh_jobs  # so an interrupt during boot still lists every job in the summary
  bash "$UP"
  last_ok=$(bnow)
  schedule
}

case "${1:-}" in
  add) shift; cmd_add "$@" ;;
  list) shift; cmd_list "$@" ;;
  run) shift; cmd_run "$@" ;;
  *) echo "usage: bash tools/cloud-batch.sh add|list|run (see the header)" >&2; exit 2 ;;
esac
