#!/bin/bash
# bash tools/cloud-batch.sh add|cancel|hold|release|prio|edit|retry|list|run: "boot -> saturate -> shut down". Heavy jobs are queued, then
# `run` boots the box once, keeps its vCPUs full with the queued jobs (highest priority, then longest estimate first; small ones
# fill the gaps) and shuts it down at the end.
#
#   bash tools/cloud-batch.sh add [--dir <checkout>] [--prio gate|urgent|normal|filler] [--mem GB] me HEAD 8 25 design/out/stability 'npm run battery'
#   bash tools/cloud-batch.sh cancel|hold|release <id>…       bash tools/cloud-batch.sh prio <id> urgent
#   bash tools/cloud-batch.sh edit <id> [--n N] [--est M] [--cmd C] [--paths P] [--prio X] [--mem GB] [--ref R | --pin]   # cancel + add, new id
#   bash tools/cloud-batch.sh retry <id>…                     # a job that ended failed/stalled, again as specified (same SHA and products), new id
#   bash tools/cloud-batch.sh list [--running|--done]
#   bash tools/cloud-batch.sh run [--slots S] [--keep] [--follow M]
#   bash tools/cloud-batch.sh kpi [<batch dir>] [--usage <jsonl>]      # the KPI line of a batch (replay of an old batch dir too)
#
# The queue is an append-only journal (tools/cloud-queue.sh: SP2_BATCH_QUEUE names it, default design/out/cloud-queue.tsv ->
# cloud-queue.journal); never edit it by hand, use the commands. A job is an immutable spec made at `add`: the commit SHA (ref
# resolved in the checkout, @work = HEAD + the working tree as a commit) and the build products published to S3 as a set
# (tools/cloud-spec.sh); the run ships exactly those (cloud-run --assets: the checkout's files are never read at start). add --dir D: the job's cloud-run runs with D as cwd.
# A row with NO product set (queued by an old tool, imported, SP2_BATCH_SNAPSHOT=0 at add) cannot be started as specified: it is HELD with a loud line, never run on the
# checkout's current files (`edit <id> --pin` snapshots them now under a new id; SP2_BATCH_UNPINNED=run starts such rows anyway, with a warning). A set that S3 no longer has
# (cloud-run exit 66, @@SP2 unavailable=gone) is an infrastructure failure: the job is HELD, no failure is recorded, no retry is spent, scheduling goes on.
# run: the box's size follows the queue (tools/cloud-size.sh pick: the smallest that finishes it in ~60 min, within the live vCPU quota,
# the widest job and the budget; SP2_BATCH_SIZE replaces the picker). Admission is WORK-CONSERVING: CPU is a rate the kernel time-slices (40 runnable
# processes on 32 cores lose no throughput, each just runs slower), memory is a capacity (exceeding it kills processes). So a job is admitted on its CHARGED
# MEMORY: the sum of n x GB-per-process stays within the lane's share of the RAM (90 %; SP2_BATCH_MEM_FRAC = 0.8 of that while a test gate is live), a job's GB being
# re-estimated on every change of the learned table (tools/cloud_mem.py: the peaks earlier runs measured; SP2_BATCH_MEM replaces it; `add --mem` is only the fallback
# for a job nobody measured; a job wider than the memory runs alone), and on a SOFT CAP on the processes forked: HARD = SP2_BATCH_HARD_PCT (300) % of the vCPUs, so a
# runaway queue cannot fork 500 of them. The nominal slots S = 1.25 x the box's vCPUs ($CLOUD_STATE/{vcpu,mem}, written by cloud-up; else 32 vCPU; --slots S sets both)
# are for display (status slots=, `list`, over= counts the starts above them) and are the cap while a gate is live. A gate (tools/cloud-run.sh --lane-prio 0, i.e. npm run
# test:changed, -m 'not slow and not timing') leaves $CLOUD_STATE/gate.<pid>: the batch goes on within the memory reserve and the nominal slots, nothing is started above
# them or opportunistically, and one opportunistic job is stopped, but only while the box lacks the memory the gate still has to take (tools/cloud-batch-opp.sh opp_guard); SP2_GATE_HOLD_S > 0 brings back the old hold (no new job at all that many seconds). Wide jobs are not
# starved: the widest job that has not fit for 2+ consecutive ticks is the head; while it does not fit, later jobs get only the cap and memory left after setting its
# need aside, unless their est is shorter than the time until the running jobs (at their est) free what the head needs (backfill).
# A batch job is never a test gate: --prio gate goes first in the order and on the lane (lane-prio 4 - prio: gate 1 ... filler 4) but leaves no gate marker.
# Measuring (tools/cloud-batch-cpu.sh): the box's /proc/stat counters, MemTotal/MemAvailable and loadavg are read over the batch's ssh every 10 s (tools/cloud-cpu.sh,
# <batch dir>/cpu.log; no dashboard, no sampler); status has cpudc= (busy cores x 10), load= (loadavg x 100), cap=, -1 when unknown or older than 30 s. The learned share of n
# (tools/cloud_cpu.py, the `@@SP2 cpu_s= wall_s= p=` line) is still recorded but admission no longer asks for it.
# Preemptible tier (tools/cloud-batch-opp.sh): a job is CHARGED its peak memory for its whole run but a heavy one is mostly far below it. A job refused for the CHARGED
# memory starts "opportunistically" on the box's MEASURED memory (MemTotal - MemAvailable + the full charge of guaranteed jobs under 5 min old, still ramping + the job's
# charge + a 15 % reserve <= the lane share), no CPU condition except a thrash guard (loadavg under 1.5 x vCPU, SP2_BATCH_LOAD_MAX_PCT), 20 s after the last start, under the hard cap, no gate live,
# never the starved head, never a job killed once (journal event noopp). It is outside the budget (no charged memory, no head reservation, not in the guaranteed jobs'
# slot test; in busy), runs at oom_score_adj 1000 in a lane of its own on the box (cloud-run --opp), and when the box takes it back (exit 137, or our stop with available
# memory under 6 % of the RAM: SIGTERM to the least sunk one, at most one per 30 s) it is requeued: no failure, no retry, then only by the normal rules.
# status has opp=; meta and the KPI: opp_starts, opp_kills, opp_stops, opp_lost_s (n x elapsed of the killed runs; by cause: opp_lost_low_s, opp_lost_oom_s), and, measured, mean_load and the share of the time with jobs
# queued during which the load was under the vCPUs (idle_with_work_load_pct: the number to judge by). SP2_BATCH_OPP=0 turns the tier off.
# The queue is re-read on every tick: jobs `add`ed while the run goes are scheduled like the first ones. --follow M: once drained,
# wait up to M minutes for new jobs before the summary/--down (default 0 = end when drained; on an empty queue, wait that long for
# the first job before booting). A box that cannot be had for SP2_BATCH_GIVEUP_MIN (20) minutes because the budget is spent or the spot
# quota is full ends the run (exit 75; the jobs stay queued). Busy/slots are in <batch dir>/status; `list --running` shows them with
# the running jobs; busy < 60 % of S for 3 min prints a "box underused" line to the log (slots are nominal now: read load= and the KPI).
# A job with no new log output for 20 min (SP2_BATCH_STALL_S) AND no CPU on the box over that window (SP2_BATCH_STALL_CPU_S: under 1 CPU-second a minute, read from its systemd
# unit by the 10 s probe; no reading: the log rule scaled by max(1, load/vCPU)) is killed and marked stalled; silent but burning CPU is "alive but silent" (tools/cloud-batch-stall.sh). Ctrl-C / kill: children are killed, the summary is written and the
# box goes down all the same. Finished or failed jobs get a done event (exit, wall s, status); jobs killed by an interrupt stay
# queued. Logs and sar: design/out/cloud/batch-<UTC stamp>/, summary: design/out/cloud/batch-<stamp>.md, and one KPI line
# in design/out/cloud/kpi.jsonl (tools/cloud_kpi.py). Helpers: tools/cloud-batch-lib.sh.
# Test hooks: SP2_BATCH_RUN / SP2_BATCH_UP (stub scripts), SP2_BATCH_SAR (command; $1 = output file), SP2_BATCH_SNAPSHOT=0 (no
# S3 set at add), SP2_BATCH_PUBLISH, SP2_BATCH_OUT (where batch dirs and the KPI file go), SP2_BATCH_POLL (seconds between scans),
# SP2_BATCH_STALL_S, SP2_BATCH_STALL_CPU_S, SP2_BATCH_LOAD_MAX_PCT, SP2_BATCH_MIN_S (seconds in a "minute" of --follow and the 3-minute nudge; default 60), SP2_BATCH_CPU (command printing "<busy> <total>"
# jiffies: the CPU reading's stand-in), SP2_CPU_LEARNED (cpu-learned.tsv), SP2_BATCH_CPU_{S,WIN_S,STALE_S,SPAN_S,GRACE_S}, SP2_BATCH_HARD_PCT, SP2_BATCH_OPP_{CHARGE_PCT,RESERVE_PCT,LOW_PCT,STOP_S,RAMP_S,GAP_S}.
# Deterministic tests: SP2_BATCH_CLOCK=<file with epoch seconds> is the scheduler's only clock, SP2_BATCH_TICKS=<dir> makes it
# advance one tick per <dir>/go.N (it writes <dir>/done.N after each).
set -eu
here=$(cd "$(dirname "$0")" && pwd)
top=$(git rev-parse --show-toplevel)
. "$here/cloud-state.sh"
Q=${SP2_BATCH_QUEUE:-$top/design/out/cloud-queue.tsv}
D=${Q%.tsv}.done.tsv  # (the old tools' done file: imported once)
J=${Q%.tsv}.journal
RUN=${SP2_BATCH_RUN:-$here/cloud-run.sh}
UP=${SP2_BATCH_UP:-$here/cloud-up.sh}
SIZE=${SP2_BATCH_SIZE:-$here/cloud-size.sh}
TAB=$(printf '\t')
. "$here/cloud-batch-lib.sh"
. "$here/cloud-batch-mem.sh"
. "$here/cloud-batch-cpu.sh"
. "$here/cloud-batch-opp.sh"
. "$here/cloud-batch-stall.sh"
. "$here/cloud-batch-box.sh"
. "$here/cloud-spec.sh"
. "$here/cloud-queue.sh"
mkdir -p "$(dirname "$Q")"
MEMTOOL=${SP2_BATCH_MEM:-$here/cloud_mem.py} CPUTOOL=${SP2_BATCH_CPUTOOL:-$here/cloud_cpu.py}
MEMFILE=${SP2_MEM_LEARNED:-$top/design/out/cloud/mem-learned.tsv} MEMSEED=${SP2_MEM_SEED:-$here/test-gb.txt}  # (what cloud_mem.py reads: a change re-estimates the queue)
declare -a J_free J_id J_owner J_ref J_n J_est J_paths J_cmd J_dir J_st J_try J_blk J_osz J_oat J_prio J_mem J_ah J_add J_mb J_mk J_chg J_opp J_noopp J_stop J_save
memuse=0 MEMBUDGET=0 MEMFULL=0 MEMRES=0 newjobs=0 mem_sig= gate_hold=0 gates_live=0 gates_age=0 idle_work_slot_s=0 mem_blocked_s=0 gate_held_s=0
infra_free=0 infra_up= infra_rc=0 infra_at=-1000000 N=0 running= order= busy=0 pend=0 interrupted=0 downed=0 keep=0 follow=0 SLOTS= stamp= bdir= summary= t_start=0 nvcpu=32 last_ok=0 up_pid= gate_since= giveup=0 box_gb=0 box_rate= retry_at=0 paused=0 lease_pid= last_lease=0 lease_name= tick_n=0
cpu_pid= cpu_at=0 cpu_meas=-1 last_start=0 over_starts=0 over=0
starved= victim= vic_e=0 load_c=-1 queued_s=0 lowload_s=0 HARD=0 CAP=0 slots_given=0 mem_avail_mb=-1 mem_total_mb=0 oppn=0 opp_starts=0 opp_kills=0 opp_stops=0 opp_requeues=0 opp_lost_s=0 last_stop=0 stall_kills=0 stall_saves=0 gates_need_mb=0 mem_at=0 opp_lost_low_s=0 opp_lost_oom_s=0

vcpus() { cat "$CLOUD_STATE/vcpu" 2>/dev/null || echo 32; }

cmd_running() {  # the live run: busy/slots from its status file, then every running job with its elapsed time
  local pid= bd= f id e now busy slots running queued t
  read -r pid bd 2>/dev/null < "$Q.run" || :
  if [ -z "$pid" ] || ! kill -0 "$pid" 2>/dev/null; then echo "no run in progress ($Q.run)"; return 0; fi
  busy=0 slots=0 running=0 queued=0
  eval "$(tr ' ' '\n' 2>/dev/null < "$bd/status" | grep '^[a-z]*=[0-9]*$' || :)"
  echo "run $(basename "$bd"): busy $busy/$slots slots, $running running, $queued queued"
  now=$(bnow)
  for f in "$bd"/*.t0; do
    [ -e "$f" ] || continue
    id=$(basename "$f" .t0)
    if [ -e "$bd/$id.exit" ]; then continue; fi
    e=$((now - $(cat "$f")))
    { q_replay all | awk -F'\t' -v id="$id" '$2 == id' | cut -f2- | grep . || echo "$id"; } | awk -F'\t' -v e="$e" '
      { printf "%-6s %-10s n=%-3d est=%-4d elapsed %dm%02ds  %s\n", $1, $2, $4, $5, e / 60, e % 60, $7 }'
  done
}

cmd_list() {
  q_import_legacy
  if [ "${1:-}" = --running ]; then cmd_running; return 0; fi
  if [ "${1:-}" = --done ]; then q_replay done | awk -F'\t' '{ printf "%-6s %-10s %-9s n=%-3d %s exit %s in %ss (%s)\n", $1, $2, substr($3, 1, 9), $4, $7, $9, $10, $11 }'; return 0; fi
  local s=${SLOTS:-$(( $(vcpus) * 5 / 4 ))} held
  held=$(q_replay all | awk -F'\t' '$13 == 1 { printf "%-6s %-10s HELD  n=%-3d est=%-4d %s\n", $2, $3, $5, $6, $8 }')
  [ -z "$held" ] || printf '%s\n' "$held"
  [ -n "$(jobs_lpt)" ] || { echo "queue empty ($J)"; return 0; }
  jobs_lpt | awk -F'\t' -v s="$s" -v v="$(vcpus)" '
    BEGIN { split("filler normal urgent gate", pn, " ") }
    { printf "%-6s %-10s %-9s n=%-3d est=%-4d %-6s %s -> %s\n", $1, $2, substr($3, 1, 9), $4, $5, pn[$9 + 1], $7, $6; w += $4 * $5; if ($5 > m) m = $5 }
    END { t = w / s; if (t < m) t = m
          printf "total %d vCPU·min over %d jobs; expected wall ~%.0f min at %d slots (box %d vCPU; longest job %d min)\n", w, NR, t, s, v, m }'
}

finish() {
  local i
  trap - EXIT INT TERM USR1
  set +e
  run_lock_release
  rm -f "$Q.run"
  kill_tree "$up_pid"  # (a cloud-up still starting a box)
  kill_tree "$cpu_pid"  # (a CPU reading still out)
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
  write_kpi
  echo "cloud-batch: summary $summary"
}

# X23: one runner per queue. The lock is the directory $Q.runner (mkdir is atomic) holding the runner's pid (not $Q.lock: that is
# cloud-queue.sh's short queue lock, held for each queue write). A second runner is refused
# and names the holder: with --follow it exits 0 ("already followed by pid N": nothing to do, the holder runs the queue); without, 1.
# A holder that is gone (its pid dead) is taken over. The lock goes when the runner ends (finish, or the EXIT trap before finish is set).
run_lock_acquire() {  # sets RUN_HOLDER when refused
  local lk=$Q.runner holder= try
  for try in 1 2 3 4 5; do
    if mkdir "$lk" 2>/dev/null; then echo $$ > "$lk/pid"; return 0; fi
    holder=$(cat "$lk/pid" 2>/dev/null) || holder=
    if [ -z "$holder" ]; then sleep 0.2; continue; fi  # a runner is writing its pid right now
    if kill -0 "$holder" 2>/dev/null; then RUN_HOLDER=$holder; return 1; fi
    mv "$lk" "$lk.stale.$$" 2>/dev/null && rm -rf "$lk.stale.$$"  # the holder is gone: take the stale lock over (only one mv wins)
  done
  RUN_HOLDER=${holder:-unknown}
  return 1
}

run_lock_release() {  # the lock goes if this runner holds it (another's is never removed)
  [ "$(cat "$Q.runner/pid" 2>/dev/null)" = "$$" ] && rm -rf "$Q.runner" || :
}

cmd_run() {
  while [ $# -gt 0 ]; do case $1 in
    --slots) SLOTS=${2:?} slots_given=1; shift 2 ;;
    --keep) keep=1; shift ;;
    --follow) follow=${2:?}; followed=1; shift 2 ;;
    *) echo "usage: cloud-batch.sh run [--slots S] [--keep] [--follow M]" >&2; exit 2 ;;
  esac; done
  case "$follow" in ''|*[!0-9]*) echo "run: --follow wants whole minutes" >&2; exit 2 ;; esac
  if ! run_lock_acquire; then
    if [ "${followed:-0}" = 1 ]; then echo "cloud-batch: run: already followed by pid $RUN_HOLDER (the queue is $Q)"; exit 0; fi
    echo "cloud-batch: run: already running as pid $RUN_HOLDER (the queue is $Q): a second run would launch the same jobs" >&2
    exit 1
  fi
  trap 'run_lock_release' EXIT  # (finish replaces this trap once the box is up)
  local t_wait=$(( $(bnow) + follow * ${SP2_BATCH_MIN_S:-60} ))
  q_import_legacy
  until [ -n "$(jobs_lpt)" ]; do  # an empty queue: with --follow, wait for the first job before booting
    [ "$(bnow)" -lt "$t_wait" ] || { echo "cloud-batch: queue empty ($J)" >&2; exit 1; }
    bsleep
  done
  nvcpu=$(vcpus)
  stamp=$(date -u +%Y%m%dT%H%M%SZ)
  lease_name=batch-$stamp
  bdir=${SP2_BATCH_OUT:-$top/design/out/cloud}/batch-$stamp; mkdir -p "$bdir"  # (SP2_BATCH_OUT: tests keep their runs apart)
  summary=${SP2_BATCH_OUT:-$top/design/out/cloud}/batch-$stamp.md
  t_start=$(bnow)
  trap 'interrupted=1; exit 130' INT TERM
  # USR1 = a handoff (a restart onto new scheduler code): the running jobs end as on an interrupt, but the box stays up for the
  # next runner (2026-10-20: a TERM restart stopped it, and the new runner's start then hit the stop's IncorrectSpotRequestState)
  trap 'interrupted=1 keep=1; exit 130' USR1
  trap finish EXIT
  echo "$$ $bdir" > "$Q.run"  # `list --running` finds the live run (and its status file) here
  refresh_jobs  # so an interrupt during boot still lists every job in the summary
  # the box follows the queue (tools/cloud-size.sh: the smallest size that finishes it in ~SP2_BATCH_TARGET_MIN, within the quota just read)
  local want= sz
  sz=$(jobs_lpt | awk -F'\t' '{ w += $4 * $5; if ($4 > n) n = $4; if ($5 > e) e = $5 } END { print w + 0, n + 0, e + 0 }')
  want=$(bash "$SIZE" pick $sz) || { want=; echo "cloud-batch: no size picked; the box is the default (tools/cloud-size.sh)"; }
  bash "$UP" ${want:+-t "$want"}
  last_ok=$(bnow)
  nvcpu=$(vcpus); box_gb=$(cat "$CLOUD_STATE/mem" 2>/dev/null || echo 0)
  box_rate=$(cloud_rate_of "$(cat "$CLOUD_STATE/type" 2>/dev/null)" 2>/dev/null) || box_rate=$CLOUD_RATE
  SLOTS=${SLOTS:-$(box_slots "$nvcpu" "$box_gb")}
  # the soft cap on the processes forked: memory is the capacity, the slots are the nominal 1.25 x vCPU (display; the cap while a test gate is about). --slots S is the cap itself.
  HARD=$((nvcpu * ${SP2_BATCH_HARD_PCT:-300} / 100)); [ "$slots_given" -eq 0 ] || HARD=$SLOTS; [ "$HARD" -ge "$SLOTS" ] || HARD=$SLOTS; CAP=$HARD
  # the batch's memory: with no gate about, the lane's whole share (MEMFULL: 90 % of the RAM the kernel shows, 95 % of the nominal GB); while a gate is on its way
  # or running, only the reserve (MEMRES, SP2_BATCH_MEM_FRAC = 0.8 of it) and nothing new starts (cloud-batch-mem.sh set_budget). 0 = RAM unknown, no limit.
  MEMFULL=$(awk -v g="$box_gb" 'BEGIN { printf "%d", g * 1000 * 0.9 * 0.95 }')
  MEMRES=$(awk -v m="$MEMFULL" -v f="${SP2_BATCH_MEM_FRAC:-0.8}" 'BEGIN { printf "%d", m * f }')
  MEMBUDGET=$MEMFULL
  echo "cloud-batch: box $(cat "$CLOUD_STATE/type" 2>/dev/null || echo '?'): $nvcpu vCPU, ${box_gb} GB, $SLOTS slots (hard cap $HARD), \$$box_rate/h"
  schedule
  [ $giveup -eq 0 ] || exit 75  # (finish still runs: running jobs are killed and stay queued, the summary and KPI are written)
}

# (in braces, with the exit inside: bash reads a script as it runs it, so a run that outlives an edit of this file read a torn tail
# at its end, "syntax error near unexpected token" (r5, 10-21); a braced block is parsed whole before it runs, and nothing after it is read)
{
case "${1:-}" in
  add) shift; cmd_add "$@" ;;
  cancel|hold|release) op=$1; shift; q_event "$op" "$@" ;;
  prio) shift; cmd_prio "$@" ;;
  edit) shift; cmd_edit "$@" ;;
  retry) shift; cmd_retry "$@" ;;
  list) shift; cmd_list "$@" ;;
  run) shift; cmd_run "$@" ;;
  kpi) shift; exec uv run python "$here/cloud_kpi.py" replay "$@" ;;
  *) echo "usage: bash tools/cloud-batch.sh add|cancel|hold|release|prio|edit|retry|list|run|kpi (see the header)" >&2; exit 2 ;;
esac
exit
}
