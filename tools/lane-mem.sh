#!/bin/sh
# Sourced by tools/lane.sh: what the lane's jobs HOLD, not what they declared (-m).
# Its watchdog (lane.sh --memguard) SIGSTOPs jobs under memory pressure. Not tools/lanewatch.sh: that one only demotes QoS, never stops.
# 2026-10-24, oscar 16 GB: four frontier jobs declared 5 slots (2.5 GB) and held ~3.3 GB each, plus a montecarlo; every admission
# passed (plat_availgb 3.6 GB, pressure level 1, swapouts under the rate gate: the jobs grew AFTER they were admitted) and the machine
# ended at load 128, 8.9 GB swap, 0 % idle. Two parts:
#
# 1. Accounting. A running job registers $SP2_LANE_DIR/jobs/<its lane.sh pid>: "<slots> <admitted epoch> <start time>" (a recycled pid
#    does not match its start time; a dead one's entry is dropped). At each scan the lane charges each job max(its declared slots, its
#    measured RSS: the sum over the lane.sh process tree, in half-GB slots; one ps a scan for all the jobs, jobs_snap). A job in its first
#    SP2_LANE_RAMP_S s (60: loading numba/the plant takes tens of seconds and RSS climbs the whole time) is charged at least its declared
#    slots plus SP2_LANE_RAMP_PCT % of them (50, at least one slot: the incident's overshoot was 32 %), so a second job does not join while
#    the first still grows into what it asked for. `over` = the slots charged beyond the declared ones (off the free slots); `unreal` = the GB
#    the jobs are charged but do not hold yet (off the available memory: plat_availgb already counts what they hold, not what they will).
#    RSS sums shared pages once a process: it over-counts, the safe direction. On macOS `ps rss` leaves out the compressed pages (posecheck
#    workers: 1.5 GB footprint, 1.3 GB of it compressed, RSS lower), so a process is charged max(its RSS, its phys_footprint): plat_footprint
#    (top's MEM, one call ~0.4 s for all, cached 5 s in foot_snap); Linux and the watchdog's fault-back arithmetic (plat_tree_rss) stay RSS. The scan and the registration of an admitted job are one critical section (tools/lane.sh, admit.lock).
# 2. A watchdog (`lane.sh --memguard`, one per lane, its own session, started by any job or waiter like the guard, gone
#    SP2_LANE_WATCH_IDLE_S s after the lane empties). Every SP2_LANE_WATCH_TICK s (10) it reads the available memory, the swap-out rate
#    (plat_swapping) and the swap used (plat_swapused). When the available is under the floor, or the machine pages, or the swap grew
#    SP2_LANE_SWAPGROW_MB (512) within SP2_LANE_SWAPWIN_S (60), it SIGSTOPs the whole process tree of the most recently admitted running
#    lane job (at most one per SP2_LANE_SETTLE_S, 30: a stopped job still holds its pages, the effect shows late). It SIGCONTs the oldest
#    stopped job when the available is at least floor + what must be faulted back (what it held at the stop less its RSS now: plat_availgb
#    already excludes the stopped job's resident pages, so only what the compressor took needs new room; a resident job needs the floor
#    alone) with no paging; after SP2_LANE_MAXPAUSE_S (900) it is continued once the available is at least the floor, paging or not (a
#    stop is bounded: a job must not wait forever under pressure that is not its own). Never a kill, never a process outside a registered
#    lane.sh's tree. The watchdog's exit, and a stopped job whose lane.sh is gone (its recorded pid + start time, still stopped), release
#    them. $SP2_LANE_DIR/paused/<lane pid> says what is stopped and why (tools/where.sh: PAUSED); the log is $SP2_LANE_DIR/memguard.log.
jobs="$dir/jobs" paused="$dir/paused" floor=${SP2_LANE_FLOOR_GB:-2}
mkdir -p "$jobs" "$paused"

job_add() {  # job_add <slots>: this lane.sh is a running job (written whole: a reader never sees half of it)
  echo "$1 $(plat_now) $(plat_pstart $$)" >"$jobs/.$$" && mv -f "$jobs/.$$" "$jobs/$$"
}
job_unique_kb() {  # job_unique_kb <pid>: the KB the job's tree holds, each page once (#133: summed RSS counts a page a forked child shares in every
  # process). macOS: the tree's phys_footprint (dirty and compressed pages: a clean page a child only reads is not in the child's). Linux: the
  # tree's Pss (a shared page split among its sharers). Empty when neither reads: the report then gives the RSS.
  local _tree _p
  _tree="$1 $(plat_tree "$1" | awk '{ print $1 }' | tr '\n' ' ')"
  if [ -n "${SP2_PLAT_FOOT_FILE:-}" ] || [ "$(plat_os)" = darwin ]; then
    foot_snap | awk -v t=" $_tree " 'index(t, " " $1 " ") { s += $2; n++ } END { if (n) print s }'
  else
    for _p in $_tree; do awk '/^Pss:/ { print $2 }' "/proc/$_p/smaps_rollup" 2>/dev/null; done | awk '{ s += $1; n++ } END { if (n) print s }'
  fi
}
job_del() {  # the entry goes; a record of a stop of this job (its processes are done or going) is continued and dropped
  rm -f "$jobs/$$" "$jobs/.$$"
  [ ! -e "$paused/$$" ] || job_resume "$$"
}
foot_snap() {  # plat_footprint, kept SP2_LANE_FOOT_TTL_S s (5) in $dir/foot.snap: every waiter scans every 2 s and top takes 0.4 s; nothing off macOS
  [ -n "${SP2_PLAT_FOOT_FILE:-}" ] && { plat_footprint; return 0; }  # tests: the file itself, at each call
  [ "$(plat_os)" = darwin ] || return 0
  _f="$dir/foot.snap"
  if [ "$(awk -v n="$(plat_now)" -v m="$(plat_mtime "$_f")" -v t="${SP2_LANE_FOOT_TTL_S:-5}" 'BEGIN { print (n - m < t) ? 1 : 0 }')" = 0 ]; then
    plat_footprint >"$_f.$$" && mv -f "$_f.$$" "$_f"
  fi
  cat "$_f" 2>/dev/null || :
}
jobs_snap() {  # [snapshot]: "lane-pid slots admitted tree-rss-kb" of the live jobs, oldest first; ONE process snapshot whatever the job count: the
  # caller's plat_procsnap when it passes one (a round that reads several things reads the processes once), else its own; a dead or recycled pid's entry is dropped
  # Status 2 when a job is registered and the process list cannot be read (ps printed nothing): nothing is printed, no record is dropped,
  # and no job can be judged dead or live, so each caller waits or keeps what it has. No registered job: nothing to judge, status 0.
  _j=$(for _f in "$jobs"/*; do [ -e "$_f" ] || continue; _s= _t= _st=; read -r _s _t _st <"$_f"; echo "J ${_f##*/} ${_s:-0} ${_t:-0} ${_st:--}"; done)
  [ -n "$_j" ] || return 0
  if [ $# -gt 0 ]; then _procs=$1; else _procs=$(plat_procsnap); fi
  [ -n "$_procs" ] || return 2
  { echo "$_j"; [ -z "${SP2_PLAT_RSS_FILE:-}" ] || [ ! -r "$SP2_PLAT_RSS_FILE" ] || sed 's/^/O /' "$SP2_PLAT_RSS_FILE"; foot_snap | sed 's/^/F /'; echo "$_procs" | sed 's/^/P /'; } | awk '
    $1 == "J" { jp[++nj] = $2; js[$2] = $3; jt[$2] = $4; jst[$2] = $5; next }
    $1 == "O" { ov[$2] = $3; next }  # tests: the RSS of a pid as given (SP2_PLAT_RSS_FILE)
    $1 == "F" { fp[$2] = $3; next }  # phys_footprint (macOS): resident + compressed pages
    $1 == "P" { start[$2] = $5; kid[$3] = kid[$3] " " $2; rss[$2] = $4 }
    END { for (p in fp) if ((p in rss) && fp[p] > rss[p]) rss[p] = fp[p]  # a process is charged the larger of its two sizes
      for (j = 1; j <= nj; j++) { p = jp[j]
        if (!(p in start) || start[p] != jst[p]) { print "dead", p; continue }
        if (p in ov) k = ov[p]
        else { k = rss[p]; q[0] = p; h = 0; t = 1; split("", seen); seen[p] = 1  # seen: a pid-reuse cycle in a non-atomic /proc scan must not loop
          while (h < t) { n = split(kid[q[h++]], c, " "); for (i = 1; i <= n; i++) if (!(c[i] in seen)) { seen[c[i]] = 1; q[t++] = c[i]; k += rss[c[i]] } } }
        print "live", p, js[p], jt[p], k } }' | while read -r _k _p _s _t _kb; do
    if [ "$_k" = dead ]; then rm -f "$jobs/$_p"; else echo "$_p $_s $_t $_kb"; fi
  done | sort -g -k3
}
live_jobs() { jobs_snap "$@"; }  # its status passes on: 2 = the process list cannot be read (see jobs_snap)
start_of() {  # start_of <pid> <snapshot>: the pid's start time as plat_pstart spells it, from a plat_procsnap snapshot; empty: not in it (gone)
  printf '%s\n' "$2" | awk -v p="$1" '$1 == p { print $4; exit }'
}
tree_snap() {  # tree_snap <pid> <snapshot>: the descendants of <pid> (not itself) in a plat_procsnap snapshot, "pid rss_kb start" each, parents first
  printf '%s\n' "$2" | awk -v root="$1" '
    { kid[$2] = kid[$2] " " $1; rss[$1] = $3; st[$1] = $4 }
    END { q[0] = root; h = 0; t = 1; seen[root] = 1  # seen: a pid-reuse cycle in a non-atomic /proc scan must not loop
      while (h < t) { n = split(kid[q[h++]], c, " "); for (i = 1; i <= n; i++) if (!(c[i] in seen)) { seen[c[i]] = 1; q[t++] = c[i]; print c[i], rss[c[i]], st[c[i]] } } }'
}
registered_pids() { ls "$jobs" 2>/dev/null | tr '\n' ' '; }  # the lane.sh pids with a job entry (the registry as written, not checked against ps)

lane_account() {  # sets over (slots), reg (slots the registered jobs declared), unreal (GB), charged (GB, the whole charge of the running jobs) and acct_ok (0: unknown, the charge above is 0 and means nothing): see the header
  over=0 reg=0 unreal=0 charged=0 acct_ok=1
  _snap=$(jobs_snap); _st=$?
  [ "$_st" != 2 ] || { acct_ok=0; return 0; }
  _r=$(printf '%s\n' "$_snap" | awk -v now="$(plat_now)" -v ramp="${SP2_LANE_RAMP_S:-60}" -v pct="${SP2_LANE_RAMP_PCT:-50}" '
    { s = $2; m = $4 / 524288; c = int(m); if (c < m) c++; if (c < s) c = s  # measured in half-GB slots
      if (now - $3 < ramp) { a = int(s * pct / 100); if (a * 100 < s * pct) a++; if (a < 1) a = 1; if (s + a > c) c = s + a }
      over += c - s; reg += s; unreal += c / 2 - $4 / 1048576; charged += c / 2 }
    END { printf "%d %d %.2f %.2f", over, reg, unreal, charged }')
  over=${_r%% *} _r=${_r#* } reg=${_r%% *} _r=${_r#* } unreal=${_r%% *} charged=${_r#* }
}

# A request that can never be admitted: 2026-10-25, felix idle (24/24 slots free, 11.5 GB available), `-m 1.2 8 …` = 9.6 GB = 20 slots + the 2 GB floor
# = 11.6 > 11.5, waited 26+ min, and two of them sat at the head of the queue. never_fits: the available memory plus what ALL the running lane jobs
# are charged (the most they could give back; a ramping job counts at its charge, not its RSS: the lenient side) is under n/2 GB + the floor, so it
# would not be admitted even with the lane empty (waiting only helps a job when a lane job ends; here only memory OUTSIDE the lane could). More
# slots than the lane has are not a case: lane.sh runs fewer processes ("do not fit the lane"). Sets nv_gap (GB short, 2 places).
never_fits() {
  nv_gap=$(awk -v a="$(plat_availgb)" -v h="$charged" -v n="$n" -v f="$floor" 'BEGIN { printf "%.2f", n / 2 + f - a - h }')
  awk -v g="$nv_gap" 'BEGIN { exit !(g > 0) }'
}
never_msg() {  # the numbers and the largest request that does fit now (same -m with fewer processes, or the same processes with a smaller -m)
  awk -v a="$(plat_availgb)" -v h="$charged" -v f="$floor" -v n="$n" -v p="$p" -v g="$gb" 'function ceil(x) { return (x == int(x)) ? x : int(x) + 1 }
    BEGIN { m = a + h - f; printf "%.1f GB available + %.1f GB the running lane jobs hold = %.1f GB, less the %s GB floor, is under the %.1f GB asked (%d slots); ", a, h, a + h, f, n / 2, n
      if (m < 0.1) { print "nothing fits on this machine now"; exit }
      k = int(m / g); while (k > 0 && ceil(2 * k * g) / 2 > m) k--
      s = int(m / p * 10) / 10; while (s > 0 && ceil(2 * p * s) / 2 > m) s -= 0.1
      printf "the largest that fits: %s", (k > 0) ? sprintf("%d processes at -m %s", k, g) : "not even 1 process at that -m"
      if (s >= 0.1) printf ", or %d processes at -m %.1f", p, s
      print "" }'
}
never_gate() {  # each round of a waiter, after the scan: a shortfall that holds SP2_LANE_NEVER_S s (60) running ends it, exit 76 (a flicker of memory outside the lane does not)
  [ "$acct_ok" = 1 ] || return 0  # the running jobs cannot be counted (ps failed): no verdict on the lane's charge
  if ! never_fits; then never0= nv_said=; return 0; fi
  [ -n "$never0" ] || never0=$(date +%s)
  if [ $(($(date +%s) - never0)) -ge "${SP2_LANE_NEVER_S:-60}" ]; then
    echo "lane: refused (exit 76): this request can never be admitted on this machine, even with the lane empty: $(never_msg). Resubmit with that, or run it where there is room (sh tools/run.sh)." >&2
    exit 76
  elif [ -z "$nv_said" ]; then
    echo "lane: WARNING: this request does not fit this machine even with the lane empty ($(never_msg)); only memory outside the lane freeing up can admit it: it is refused (exit 76) in ${SP2_LANE_NEVER_S:-60} s unless that happens (SP2_LANE_NEVER_S)" >&2
    nv_said=1
  fi
}

mg_log() {
  [ "$(plat_size "$dir/memguard.log")" -lt 1048576 ] || mv -f "$dir/memguard.log" "$dir/memguard.log.1"
  echo "$(date '+%Y-%m-%dT%H:%M:%S') $*" >>"$dir/memguard.log"
}
lt() { awk -v a="$1" -v b="$2" 'BEGIN { exit !(a < b) }'; }

paused_ok() {  # paused_ok <lane pid> <snapshot>: the record of <lane pid> is of the lane.sh that runs now (its start time on line 2, against the snapshot; a recycled
  # pid's stale record has another); an older record without it passes
  _rec=$(awk -v p="$1" 'NR == 2 && $1 == p { print $2 }' "$paused/$1" 2>/dev/null)
  [ -z "$_rec" ] || [ "$_rec" = "$(start_of "$1" "$2")" ]
}
job_pause() {  # job_pause <lane pid> <reason>: SIGSTOP the job's tree, in passes (a child forked meanwhile is caught by the second). Status 0 only when a
  # SIGSTOP was sent: then, and only then, the PAUSE record and its log line. Every pid and start time in a record comes from a plat_procsnap read, so a
  # recorded pid always has its start time. No process list, no tree, or no signal sent: 1, and no record is left behind.
  _sent= _wrote= _procs=$(plat_procsnap)
  _pst=$(start_of "$1" "$_procs")
  [ -n "$_pst" ] || return 1  # (the job's lane.sh is gone, or the process list cannot be read)
  _kb=$(plat_tree_rss "$1") _t=$(date +%s)
  for _pass in 1 2; do
    [ "$_pass" = 1 ] || _procs=$(plat_procsnap)
    _who=$(tree_snap "$1" "$_procs")
    [ -n "$_who" ] || break
    { echo "$_t $_kb $2"; echo "$1 $_pst"; echo "$_who" | awk '{ print $1, $3 }'; } >"$paused/.$1" && mv -f "$paused/.$1" "$paused/$1"  # first: the watchdog ending at any point after this still finds what to continue
    _wrote=1
    for _q in $(echo "$_who" | awk '{ print $1 }'); do kill -STOP "$_q" 2>/dev/null && _sent=1; done
  done
  [ "$_sent" = 1 ] || { [ -z "$_wrote" ] || rm -f "$paused/$1"; return 1; }  # every process of it had gone: nothing is stopped, nothing to record
  mg_log "PAUSE job=$1 rss=$(awk -v k="$_kb" 'BEGIN { printf "%.2f", k / 1048576 }')GB avail=$avail swapping=$sw swapgrow=${grew}MB: $2 :: $(ps -o command= -p "$1" | cut -c1-110)"
  return 0
}
job_resume() {  # job_resume <lane pid>: 0 when the record is acted on and dropped; 2 when nothing can be judged (the process list cannot be read, or a recorded
  # pid that is still there has no start time recorded, so it may be a recycled pid): nothing is sent for that, and the record stays. One process snapshot serves it all.
  _procs=$(plat_procsnap); [ -n "$_procs" ] || return 2
  _live=$(live_jobs "$_procs"); [ $? != 2 ] || return 2
  if [ -n "$(echo "$_live" | awk -v p="$1" '$1 == p')" ] && paused_ok "$1" "$_procs"; then  # (its live lane.sh: the tree is ours; a recycled pid's stale record is not)
    tree_snap "$1" "$_procs" | while read -r _q _; do kill -CONT "$_q" 2>/dev/null; done
  fi
  cont_recorded "$1" "$_procs" || return 2  # the record's own pids: its lane.sh is gone, or the record is a stale one
  rm -f "$paused/$1"
}
cont_recorded() {  # cont_recorded <lane pid> <snapshot>: SIGCONT each pid of the record whose start time the snapshot still gives. A recorded pid absent from the
  # snapshot is gone, one with another start time is recycled: neither gets a signal. 2 (nothing judged) when the snapshot is empty, or a recorded pid that is
  # there has no start time recorded (it cannot be told from a recycled pid); 0 when every recorded pid was continued or is verifiably gone.
  [ -n "$2" ] || return 2
  _unsure= _ln=0
  while read -r _q _s; do
    _ln=$((_ln + 1)); [ "$_ln" -gt 2 ] || continue  # (line 1: when and why; line 2: the lane.sh)
    _now=$(start_of "$_q" "$2")
    [ -n "$_now" ] || continue  # gone
    if [ -z "$_s" ]; then _unsure=1; continue; fi  # present, its start was never recorded
    [ "$_now" != "$_s" ] || kill -CONT "$_q" 2>/dev/null
  done 2>/dev/null <"$paused/$1"
  [ -z "$_unsure" ]
}
mg_release() {  # every stopped job the watchdog stopped (a manual pause is held until `lane.sh --resume`)
  for _f in "$paused"/*; do [ -e "$_f" ] || continue; manual_hold "${_f##*/}" && continue; job_resume "${_f##*/}" && mg_log "RELEASE job=${_f##*/} ($1)"; done
}
swap_growth() {  # swap_growth <now> <MB>: sets grew = MB grown over the window (0 when under the threshold), keeps the samples
  samples=$(printf '%s\n%s %s\n' "$samples" "$1" "$2" | awk -v now="$1" -v win="$win" 'NF == 2 && now - $1 <= win')
  grew=$(echo "$samples" | awk -v now="$1" -v win="$win" -v grow="$grow" 'NR == 1 { t = $1; m = $2 }
    END { g = $2 - m; a = now - t; if (a >= win / 2 && g >= grow * a / win) printf "%d", g; else print 0 }')
}

memguard() {
  tick=${SP2_LANE_WATCH_TICK:-10} settle=${SP2_LANE_SETTLE_S:-30} win=${SP2_LANE_SWAPWIN_S:-60} grow=${SP2_LANE_SWAPGROW_MB:-512}
  idle_s=${SP2_LANE_WATCH_IDLE_S:-20} maxpause=${SP2_LANE_MAXPAUSE_S:-900} samples= last=0 idle0=
  echo $$ >"$dir/memguard.pid"
  trap 'exit 0' INT TERM
  trap 'mg_release "the watchdog ended"' EXIT
  mg_log "START tick=${tick}s floor=${floor}GB settle=${settle}s swapgrow=${grow}MB/${win}s maxpause=${maxpause}s"
  while :; do
    now=$(plat_now)
    procs=$(plat_procsnap)  # one process read for this tick: the live jobs and the records' start times
    live=$(live_jobs "$procs"); live_rc=$?
    if [ "$live_rc" = 2 ]; then sleep "$tick" & wait $!; continue; fi  # no process list (ps failed): this tick judges nothing: no pause, resume or drop
    waiting=0
    for _f in "$paused"/*; do  # stopped, its lane.sh gone (or a recycled pid's stale record)
      [ -e "$_f" ] || continue
      if echo "$live" | awk -v p="${_f##*/}" -v r=1 '$1 == p { r = 0 } END { exit r }'; then
        paused_ok "${_f##*/}" "$procs" || { cont_recorded "${_f##*/}" "$procs" && { rm -f "$_f"; mg_log "DROP job=${_f##*/} (a stale record: another lane.sh has the pid)"; }; }
      else job_resume "${_f##*/}" && mg_log "RELEASE job=${_f##*/} (its lane.sh is gone)"; fi
    done
    for _t in $(ls "$dir/queue" 2>/dev/null); do _q=${_t#*-}; ! kill -0 "${_q%-*}" 2>/dev/null || waiting=1; done
    if [ -z "$live" ] && [ $waiting -eq 0 ]; then  # an empty lane: gone after idle_s
      [ -n "$idle0" ] || idle0=$now
      lt "$(awk -v n="$now" -v i="$idle0" 'BEGIN { print n - i }')" "$idle_s" || break
    else idle0=; fi
    avail=$(plat_availgb) sw=$(plat_swapping) reason= stopped_now=; swap_growth "$now" "$(plat_swapused)"
    lt "$avail" "$floor" && reason="available $avail GB under the $floor GB floor"
    [ "$sw" != 1 ] || reason="${reason:+$reason; }the machine pages (swap-out rate)"
    [ "$grew" = 0 ] || reason="${reason:+$reason; }swap grew ${grew} MB in ${win} s"
    settled=$(awk -v n="$now" -v l="$last" -v s="$settle" 'BEGIN { print (n - l >= s) ? 1 : 0 }')
    if [ -n "$reason" ]; then
      _p=$(echo "$live" | while read -r p _; do [ -e "$paused/$p" ] || echo "$p"; done | tail -n 1)  # the newest not stopped
      if [ "$settled" = 1 ] && [ -n "$_p" ] && job_pause "$_p" "$reason"; then last=$(plat_now) samples= stopped_now=1; fi
    fi
    if [ "$settled" = 1 ] && [ -z "$stopped_now" ]; then
      _p=$(echo "$live" | while read -r p _; do if [ -e "$paused/$p" ] && ! manual_hold "$p"; then echo "$p"; break; fi; done)  # the oldest stopped by the watchdog (a manual pause is not its to resume)
      if [ -n "$_p" ] && read -r _t0 _kb _ 2>/dev/null <"$paused/$_p" && [ -n "$_kb" ]; then  # the record can vanish meanwhile (job_del, DROP): set -u
        _now=$(plat_tree_rss "$_p")
        _back=$(awk -v a="$_kb" -v b="$_now" 'BEGIN { d = a - b; printf "%.2f", ((d > 0) ? d : 0) / 1048576 }')  # what must be faulted back from the compressor
        _age=$(awk -v n="$now" -v t="$_t0" 'BEGIN { printf "%d", n - t }')
        if { [ -z "$reason" ] && ! lt "$avail" "$(awk -v f="$floor" -v g="$_back" 'BEGIN { print f + g }')"; } ||
           { [ "$_age" -ge "$maxpause" ] && ! lt "$avail" "$floor"; }; then
          job_resume "$_p" && { last=$(plat_now); mg_log "RESUME job=$_p faultback=${_back}GB avail=$avail stopped=${_age}s (floor $floor GB + what faults back, or the ${maxpause}s maximum)"; }
        fi
      fi
    fi
    sleep "$tick" & wait $!
  done
}
manual_hold() {  # manual_hold <lane pid>: the stop was asked by hand (`lane.sh --pause`, tools/labctl.py pause): its record's line 1 says "manual"
  awk 'NR == 1 && $3 == "manual" { f = 1 } END { exit !f }' "$paused/$1" 2>/dev/null
}
manual_pause() {  # lane.sh --pause <pid>: SIGSTOP a registered lane job's tree and hold it until `--resume`
  [ -e "$jobs/$1" ] || { echo "lane: $1 is not a running lane job on this Mac" >&2; return 1; }
  avail=$(plat_availgb) sw=$(plat_swapping) grew=0  # (what the record's log line says)
  job_pause "$1" "manual (labctl pause)" || { echo "lane: $1: nothing to stop (gone, or the process list cannot be read)" >&2; return 1; }
  echo "lane: $1 paused (held: the watchdog will not resume it)"
}
manual_resume() {  # lane.sh --resume <pid>: the hold goes and the tree is continued
  [ -e "$paused/$1" ] || { echo "lane: $1 is not paused" >&2; return 1; }
  job_resume "$1" || { echo "lane: $1: its record cannot be judged (the process list is unreadable): still paused" >&2; return 1; }
  echo "lane: $1 resumed"
}
report() {  # lane.sh --report: this lane's facts, one line each, changing nothing (tools/labctl.py reads them; the format is its contract)
  #   machine <name>
  #   mem total_gb <n> avail_gb <n> swap_mb <n> swapping <0|1> load <n> cores <n>
  #   slots total <N> held <n> free <n>
  #   job <pid> slots <n> admitted <epoch> rss_kb <n> unique_kb <n> paused <0|1> reason <words_joined_by_underscores|-> cmd <…>
  #   wait <ticket> prio <n> slots <n> pid <pid> alive <0|1> age_s <n>
  local _h=0 _i=0 _snap _st _pid _slots _adm _kb _pd _rs _pz _cmd _t _key _prio _rest _wp _wsl _a _now _t0 _u
  echo "machine $(plat_machine)"
  echo "mem total_gb $(plat_memgb) avail_gb $(plat_availgb) swap_mb $(plat_swapused) swapping $(plat_swapping) load $(plat_loadavg) cores $(plat_ncpu)"
  while [ $_i -lt "$N" ]; do lane_slot_free "$dir/$_i.lock" || _h=$((_h + 1)); _i=$((_i + 1)); done
  echo "slots total $N held $_h free $((N - _h))"
  _snap=$(jobs_snap); _st=$?
  if [ "$_st" = 2 ]; then echo "jobs unreadable (ps failed)"; else
    printf '%s\n' "$_snap" | while read -r _pid _slots _adm _kb; do
      [ -n "$_pid" ] || continue
      _pz=0 _rs=-; _pd="$paused/$_pid"
      if [ -e "$_pd" ]; then _pz=1; _rs=$(sed -n 1p "$_pd" | cut -d' ' -f3- | tr ' ' _); fi
      _cmd=$(ps -o command= -p "$_pid" 2>/dev/null | cut -c1-200)
      _u=$(job_unique_kb "$_pid")
      echo "job $_pid slots $_slots admitted $_adm rss_kb $_kb unique_kb ${_u:-$_kb} paused $_pz reason $_rs cmd $_cmd"
    done
  fi
  _now=$(date +%s)
  for _t in $(ls "$dir/queue" 2>/dev/null); do
    _key=${_t%%-*} _rest=${_t#*-} _wp=${_rest%-*} _wsl=${_t##*-}
    _prio=$(awk -v k="$_key" 'BEGIN { printf "%d", k / 10000000000 }')
    _t0=$(awk -v k="$_key" -v p="$_prio" 'BEGIN { printf "%d", k - p * 10000000000 }')
    _a=0; kill -0 "$_wp" 2>/dev/null && _a=1
    echo "wait $_t prio $_prio slots $_wsl pid $_wp alive $_a age_s $((_now - _t0))"
  done
}
memguard_up() {  # one watchdog: in its own session, like guard_up
  ${lockf_cmd:-$(plat_lockf_cmd "$(dirname "$0")")} -k -s -t 0 "$dir/memguard.lock" true || return 0
  (perl -MPOSIX -e 'POSIX::setsid(); exec @ARGV' ${lockf_cmd:-$(plat_lockf_cmd "$(dirname "$0")")} -k -s -t 0 "$dir/memguard.lock" sh "$0" --memguard \
    </dev/null >/dev/null 2>&1 &)
}

# `lane.sh --room [-m GB] <n>`: would a job of n processes be admitted NOW? The admission's own reads (scan, ahead, memok: the spare slots, the oldest
# waiter's need, available − unreal − n/2 against the floor), a verdict, nothing started and no lock taken. tools/run.sh asks both Macs (this file
# goes to the other one over ssh beside lane.sh and plat.sh) and puts the job where it fits. One line:
#   room <fit 0|1|2|3> <score> <processes> <GB> <slots n> <slots N> <spare> <queued slots> <unreal GB> <avail GB> <swapping 0|1>
# fit 2 = never here (never_fits: not even with the lane empty; score = the GB short then); fit 3 = the process list cannot be read (no verdict; score 99). score = 0 when it fits, else the GB that must still be freed before it would: the larger of the slots short (n + every live waiter's slots − spare, in
# GB) and the memory short (floor + n/2 + unreal − available; a paging machine counts as having none), at least 0.1: what run.sh compares.
room_report() {
  nv_gap=0  # (set on every path: never_fits sets it only when the process list reads; the awk below takes it under set -u)
  scan; _s1=$spare; sleep 0.2; scan  # (a slot a waiter probes at that instant reads held: twice, the larger)
  [ "$spare" -ge "$_s1" ] || spare=$_s1
  _ahead=$(ahead) _q=0
  for _t in $(ls "$dir/queue" 2>/dev/null); do _w=${_t#*-}; ! kill -0 "${_w%-*}" 2>/dev/null || _q=$((_q + ${_t##*-})); done
  _ok=0; memok && _ok=1
  _fit=0; [ "$acct_ok" = 1 ] && [ "$spare" -ge $((n + _ahead)) ] && [ $_ok -eq 1 ] && _fit=1
  [ "$acct_ok" = 1 ] && never_fits && _fit=2  # never here, even with the lane empty: the score is the GB still short then
  [ "$acct_ok" = 1 ] || _fit=3  # the process list cannot be read: no verdict either way; score 99, the least preferred Mac (tools/run.sh says so)
  echo "room $_fit $(awk -v f=$_fit -v g="$nv_gap" -v n="$n" -v sp="$spare" -v q="$_q" -v u="$unreal" -v a="$avail" -v fl="$floor" -v s="$swapping" -v ok="$acct_ok" 'BEGIN {
    sd = (n + q - sp) / 2; md = fl + n / 2 + u - a; if (s == 1 && md < fl + n / 2) md = fl + n / 2
    sc = (sd > md) ? sd : md; if (f == 2) sc = g; if (ok == 0) sc = 99; if (sc < 0.1) sc = 0.1; printf "%.1f", (f == 1) ? 0 : sc }') $p $gb $n $N $spare $_q $unreal $avail $swapping"
}
