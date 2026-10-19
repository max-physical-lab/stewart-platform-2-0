#!/bin/bash
# bash tools/cloud-batch.sh add|list|run: "boot -> saturate -> shut down". Heavy jobs are queued
# (design/out/cloud-queue.tsv, SP2_BATCH_QUEUE), then `run` boots the box once, keeps its vCPUs full
# with the queued jobs (longest estimate first, small ones fill the gaps) and terminates it at the end.
#
#   bash tools/cloud-batch.sh add me HEAD 8 25 design/out/stability 'npm run battery'
#   bash tools/cloud-batch.sh list
#   bash tools/cloud-batch.sh run [--slots S] [--keep]
#
# Queue TSV columns: id owner ref(sha, or @work) n est_min copy-back-paths(comma) command. '#' = comment.
# run: S defaults to 1.25 x the box's vCPUs ($CLOUD_STATE/vcpu, else 32); the sum of running n never
# exceeds S (a job wider than S runs alone). A job with no new log output for 20 min (SP2_BATCH_STALL_S)
# is killed and marked stalled. Ctrl-C / kill: children are killed, the summary is written and the
# box goes down all the same. Finished or failed jobs move to cloud-queue.done.tsv (+ exit, wall s,
# status); jobs killed by an interrupt stay queued. Logs and sar: design/out/cloud/batch-<UTC stamp>/,
# summary: design/out/cloud/batch-<stamp>.md. Helpers: tools/cloud-batch-lib.sh.
# Test hooks: SP2_BATCH_RUN / SP2_BATCH_UP (stub scripts), SP2_BATCH_SAR (command; $1 = output file),
# SP2_BATCH_POLL (seconds between scans), SP2_BATCH_STALL_S.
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
declare -a J_id J_owner J_ref J_n J_est J_paths J_cmd J_st
N=0 running= busy=0 interrupted=0 downed=0 keep=0 SLOTS= stamp= bdir= summary= t_start=0 nvcpu=32

vcpus() { cat "$CLOUD_STATE/vcpu" 2>/dev/null || echo 32; }

jobs_lpt() {  # queue lines, longest est first (stable on queue order)
  { grep -v '^#\|^$' "$Q" 2>/dev/null || :; } | awk -F'\t' '{ print NR "\t" $0 }' | sort -t"$TAB" -k6,6nr -k1,1n | cut -f2-
}

cmd_add() {
  [ $# -eq 6 ] || { echo "usage: cloud-batch.sh add <owner> <ref> <n> <est_min> <paths,comma> '<cmd>'" >&2; exit 2; }
  local owner=$1 ref=$2 n=$3 est=$4 paths=$5 cmd=$6 sha id
  case "$n$est" in ''|*[!0-9]*) echo "add: n and est_min are whole numbers" >&2; exit 2 ;; esac
  case "$*" in *"$TAB"*|*$'\n'*) echo "add: no tabs or newlines in fields" >&2; exit 2 ;; esac
  if [ "$ref" = @work ]; then sha=@work; else sha=$(git rev-parse --verify "$ref^{commit}") || exit 2; fi
  q_lock
  id=j$(( $( { cat "$Q" "$D" 2>/dev/null || :; } | grep -vc '^#\|^$' || :) + 1 ))
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$id" "$owner" "$sha" "$n" "$est" "$paths" "$cmd" >> "$Q"
  q_unlock
  echo "queued $id ($owner, ${sha:0:9}, n=$n, ~${est} min)"
}

cmd_list() {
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
  for i in $running; do kill_tree "$(cat "$bdir/${J_id[i]}.pid" 2>/dev/null)"; done
  for i in $running; do record_end "$i" 130 killed; done
  fetch_sar "$bdir/sar.txt" 2>/dev/null
  if [ $keep -eq 0 ] && [ $downed -eq 0 ]; then downed=1; bash "$UP" --down; fi
  write_summary
  echo "cloud-batch: summary $summary"
}

cmd_run() {
  while [ $# -gt 0 ]; do case $1 in
    --slots) SLOTS=${2:?}; shift 2 ;;
    --keep) keep=1; shift ;;
    *) echo "usage: cloud-batch.sh run [--slots S] [--keep]" >&2; exit 2 ;;
  esac; done
  local list; list=$(jobs_lpt)
  [ -n "$list" ] || { echo "cloud-batch: queue empty ($Q)" >&2; exit 1; }
  nvcpu=$(vcpus); SLOTS=${SLOTS:-$(( nvcpu * 5 / 4 ))}
  stamp=$(date -u +%Y%m%dT%H%M%SZ)
  bdir=$top/design/out/cloud/batch-$stamp; mkdir -p "$bdir"
  summary=$top/design/out/cloud/batch-$stamp.md
  t_start=$(date +%s)
  trap 'interrupted=1; exit 130' INT TERM
  trap finish EXIT
  load_jobs "$list"  # so an interrupt during boot still lists every job in the summary
  bash "$UP"
  schedule
}

case "${1:-}" in
  add) shift; cmd_add "$@" ;;
  list) cmd_list ;;
  run) shift; cmd_run "$@" ;;
  *) echo "usage: bash tools/cloud-batch.sh add|list|run (see the header)" >&2; exit 2 ;;
esac
