#!/bin/sh
# Sourced by tools/lane.sh (not on the AWS box, whose lane counts its own RAM): what the lane's jobs HOLD, not what they declared (-m).
# 2026-10-24, oscar 16 GB: four frontier jobs declared 5 slots (2.5 GB) and held ~3.3 GB each, plus a montecarlo; every admission
# passed (plat_availgb 3.6 GB, pressure level 1, swapouts under the rate gate: the jobs grew AFTER they were admitted) and the machine
# ended at load 128, 8.9 GB swap, 0 % idle. Two parts:
#
# 1. Accounting. A running job registers $SP2_LANE_DIR/jobs/<its lane.sh pid>: "<slots> <admitted epoch> <start time>" (a recycled pid
#    does not match its start time; a dead one's entry is dropped). At each scan the lane charges each job max(its declared slots, its
#    measured RSS: the sum over the lane.sh process tree, plat_tree_rss, in half-GB slots). A job in its first SP2_LANE_RAMP_S s (60:
#    loading numba/the plant takes tens of seconds and RSS climbs the whole time) is charged at least its declared slots plus
#    SP2_LANE_RAMP_PCT % of them (50, at least one slot: the incident's overshoot was 32 %), so a second job does not join while the first
#    still grows into what it asked for. `over` = the slots charged beyond the declared ones (off the free slots); `unreal` = the GB the
#    jobs are charged but do not hold yet (off the available memory: plat_availgb already counts what they hold, not what they will).
#    RSS sums shared pages once a process: it over-counts, the safe direction; pages compressed or swapped leave RSS, which is what
#    the watchdog is for.
# 2. A watchdog (`lane.sh --memguard`, one per lane, its own session, started by any job or waiter like the guard, gone
#    SP2_LANE_WATCH_IDLE_S s after the lane empties). Every SP2_LANE_WATCH_TICK s (10) it reads the available memory, the swap-out rate
#    (plat_swapping) and the swap used (plat_swapused). When the available is under the floor, or the machine pages, or the swap grew
#    SP2_LANE_SWAPGROW_MB (512) within SP2_LANE_SWAPWIN_S (60), it SIGSTOPs the whole process tree of the most recently admitted running
#    lane job (at most one per SP2_LANE_SETTLE_S, 30: a stopped job still holds its pages, the effect shows late). It SIGCONTs the oldest
#    stopped job when the available is at least floor + that job's RSS (the larger of what it held at the stop and now: stopped pages
#    may have been compressed, resuming faults them back) with no paging. Never a kill, never a process outside a registered lane.sh's
#    tree. The watchdog's exit, and a stopped job whose lane.sh is gone (its recorded pid + start time, still stopped), release them.
#    $SP2_LANE_DIR/paused/<lane pid> says what is stopped and why (tools/where.sh: PAUSED); the log is $SP2_LANE_DIR/memguard.log.
jobs="$dir/jobs" paused="$dir/paused" floor=${SP2_LANE_FLOOR_GB:-2}
mkdir -p "$jobs" "$paused"

job_add() {  # job_add <slots>: this lane.sh is a running job (written whole: a reader never sees half of it)
  echo "$1 $(plat_now) $(plat_pstart $$)" >"$jobs/.$$" && mv -f "$jobs/.$$" "$jobs/$$"
}
job_del() { rm -f "$jobs/$$" "$jobs/.$$"; }
live_jobs() {  # "lane-pid slots admitted" of the live jobs, oldest first
  for f in "$jobs"/*; do
    [ -e "$f" ] || continue
    read -r s t st <"$f"
    if [ -n "$st" ] && [ "$(plat_pstart "${f##*/}")" = "$st" ]; then echo "${f##*/} $s $t"; else rm -f "$f"; fi
  done | sort -g -k3
}

lane_account() {  # sets over (slots) and unreal (GB): see the header
  over=0 unreal=0
  [ -n "$(ls "$jobs" 2>/dev/null)" ] || return 0
  _r=$(now=$(plat_now); live_jobs | while read -r p s t; do echo "$s $t $(plat_tree_rss "$p")"; done | awk -v now="$now" \
    -v ramp="${SP2_LANE_RAMP_S:-60}" -v pct="${SP2_LANE_RAMP_PCT:-50}" '
    { s = $1; m = $3 / 524288; c = int(m); if (c < m) c++; if (c < s) c = s  # measured in half-GB slots
      if (now - $2 < ramp) { a = int(s * pct / 100); if (a * 100 < s * pct) a++; if (a < 1) a = 1; if (s + a > c) c = s + a }
      over += c - s; unreal += c / 2 - $3 / 1048576 }
    END { printf "%d %.2f", over, unreal }')
  over=${_r% *} unreal=${_r#* }
}

mg_log() {
  [ "$(plat_size "$dir/memguard.log")" -lt 1048576 ] || mv -f "$dir/memguard.log" "$dir/memguard.log.1"
  echo "$(date '+%Y-%m-%dT%H:%M:%S') $*" >>"$dir/memguard.log"
}
lt() { awk -v a="$1" -v b="$2" 'BEGIN { exit !(a < b) }'; }

job_pause() {  # job_pause <lane pid> <reason>: SIGSTOP the job's tree (two passes: a child forked meanwhile is caught by the second)
  _kb=$(plat_tree_rss "$1")
  echo "$(date +%s) $_kb $2" >"$paused/$1"  # first: the watchdog ending at any point after this still finds what to continue
  for _pass in 1 2; do for _q in $(plat_tree "$1" | awk '{ print $1 }'); do kill -STOP "$_q" 2>/dev/null; done; done
  { head -n 1 "$paused/$1"; plat_tree "$1" | while read -r _q _; do echo "$_q $(plat_pstart "$_q")"; done; } >"$paused/.$1"  # who, for a release after its lane.sh is gone
  mv -f "$paused/.$1" "$paused/$1"
  mg_log "PAUSE job=$1 rss=$(awk -v k="$_kb" 'BEGIN { printf "%.2f", k / 1048576 }')GB avail=$avail swapping=$sw swapgrow=${grew}MB: $2 :: $(ps -o command= -p "$1" | cut -c1-110)"
}
job_resume() {  # job_resume <lane pid>
  if [ -n "$(live_jobs | awk -v p="$1" '$1 == p')" ]; then
    for _q in $(plat_tree "$1" | awk '{ print $1 }'); do kill -CONT "$_q" 2>/dev/null; done
  else  # its lane.sh is gone: only what was recorded and has the same start time
    tail -n +2 "$paused/$1" 2>/dev/null | while read -r _q _s; do [ "$(plat_pstart "$_q")" != "$_s" ] || kill -CONT "$_q" 2>/dev/null; done
  fi
  rm -f "$paused/$1"
}
mg_release() {  # every stopped job
  for _f in "$paused"/*; do [ -e "$_f" ] || continue; job_resume "${_f##*/}"; mg_log "RELEASE job=${_f##*/} ($1)"; done
}
swap_growth() {  # swap_growth <now> <MB>: sets grew = MB grown over the window (0 when under the threshold), keeps the samples
  samples=$(printf '%s\n%s %s\n' "$samples" "$1" "$2" | awk -v now="$1" -v win="$win" 'NF == 2 && now - $1 <= win')
  grew=$(echo "$samples" | awk -v now="$1" -v win="$win" -v grow="$grow" 'NR == 1 { t = $1; m = $2 }
    END { g = $2 - m; a = now - t; if (a >= win / 2 && g >= grow * a / win) printf "%d", g; else print 0 }')
}

memguard() {
  tick=${SP2_LANE_WATCH_TICK:-10} settle=${SP2_LANE_SETTLE_S:-30} win=${SP2_LANE_SWAPWIN_S:-60} grow=${SP2_LANE_SWAPGROW_MB:-512}
  idle_s=${SP2_LANE_WATCH_IDLE_S:-20} samples= last=0 idle0=
  echo $$ >"$dir/memguard.pid"
  trap 'exit 0' INT TERM
  trap 'mg_release "the watchdog ended"' EXIT
  mg_log "START tick=${tick}s floor=${floor}GB settle=${settle}s swapgrow=${grow}MB/${win}s"
  while :; do
    now=$(plat_now) live=$(live_jobs) waiting=0
    for _f in "$paused"/*; do  # stopped, its lane.sh gone
      [ -e "$_f" ] || continue
      echo "$live" | awk -v p="${_f##*/}" -v r=1 '$1 == p { r = 0 } END { exit r }' || { job_resume "${_f##*/}"; mg_log "RELEASE job=${_f##*/} (its lane.sh is gone)"; }
    done
    for _t in $(ls "$dir/queue" 2>/dev/null); do _q=${_t#*-}; ! kill -0 "${_q%-*}" 2>/dev/null || waiting=1; done
    if [ -z "$live" ] && [ $waiting -eq 0 ]; then  # an empty lane: gone after idle_s
      [ -n "$idle0" ] || idle0=$now
      lt "$(awk -v n="$now" -v i="$idle0" 'BEGIN { print n - i }')" "$idle_s" || break
    else idle0=; fi
    avail=$(plat_availgb) sw=$(plat_swapping) reason=; swap_growth "$now" "$(plat_swapused)"
    lt "$avail" "$floor" && reason="available $avail GB under the $floor GB floor"
    [ "$sw" != 1 ] || reason="${reason:+$reason; }the machine pages (swap-out rate)"
    [ "$grew" = 0 ] || reason="${reason:+$reason; }swap grew ${grew} MB in ${win} s"
    settled=$(awk -v n="$now" -v l="$last" -v s="$settle" 'BEGIN { print (n - l >= s) ? 1 : 0 }')
    if [ -n "$reason" ]; then
      _p=$(echo "$live" | while read -r p _; do [ -e "$paused/$p" ] || echo "$p"; done | tail -n 1)  # the newest not stopped
      if [ "$settled" = 1 ] && [ -n "$_p" ]; then job_pause "$_p" "$reason"; last=$(plat_now) samples=; fi
    elif [ "$settled" = 1 ]; then
      _p=$(echo "$live" | while read -r p _; do [ ! -e "$paused/$p" ] || { echo "$p"; break; }; done)  # the oldest stopped
      if [ -n "$_p" ]; then
        _kb=$(awk '{ print $2; exit }' "$paused/$_p") _now=$(plat_tree_rss "$_p")
        _gb=$(awk -v a="$_kb" -v b="$_now" 'BEGIN { printf "%.2f", ((a > b) ? a : b) / 1048576 }')
        if ! lt "$avail" "$(awk -v f="$floor" -v g="$_gb" 'BEGIN { print f + g }')"; then
          job_resume "$_p"; last=$(plat_now); mg_log "RESUME job=$_p rss=${_gb}GB avail=$avail (floor $floor GB + its RSS)"
        fi
      fi
    fi
    sleep "$tick" & wait $!
  done
}
memguard_up() {  # one watchdog: in its own session, like guard_up
  lockf -k -s -t 0 "$dir/memguard.lock" true || return 0
  (perl -MPOSIX -e 'POSIX::setsid(); exec @ARGV' lockf -k -s -t 0 "$dir/memguard.lock" sh "$0" --memguard \
    </dev/null >/dev/null 2>&1 &)
}
