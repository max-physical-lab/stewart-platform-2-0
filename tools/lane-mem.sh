#!/bin/sh
# Sourced by tools/lane.sh (not on the AWS box, whose lane counts its own RAM): what the lane's jobs HOLD, not what they declared (-m).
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
jobs_snap() {  # "lane-pid slots admitted tree-rss-kb" of the live jobs, oldest first; ONE ps whatever the job count; a dead or recycled pid's entry is dropped
  _j=$(for _f in "$jobs"/*; do [ -e "$_f" ] || continue; _s= _t= _st=; read -r _s _t _st <"$_f"; echo "J ${_f##*/} ${_s:-0} ${_t:-0} ${_st:--}"; done)
  [ -n "$_j" ] || return 0
  { echo "$_j"; [ -z "${SP2_PLAT_RSS_FILE:-}" ] || [ ! -r "$SP2_PLAT_RSS_FILE" ] || sed 's/^/O /' "$SP2_PLAT_RSS_FILE"; foot_snap | sed 's/^/F /'; plat_procsnap | sed 's/^/P /'; } | awk '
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
live_jobs() { jobs_snap; }

lane_account() {  # sets over (slots) and unreal (GB): see the header
  over=0 unreal=0
  _r=$(jobs_snap | awk -v now="$(plat_now)" -v ramp="${SP2_LANE_RAMP_S:-60}" -v pct="${SP2_LANE_RAMP_PCT:-50}" '
    { s = $2; m = $4 / 524288; c = int(m); if (c < m) c++; if (c < s) c = s  # measured in half-GB slots
      if (now - $3 < ramp) { a = int(s * pct / 100); if (a * 100 < s * pct) a++; if (a < 1) a = 1; if (s + a > c) c = s + a }
      over += c - s; unreal += c / 2 - $4 / 1048576 }
    END { printf "%d %.2f", over, unreal }')
  over=${_r% *} unreal=${_r#* }
}

mg_log() {
  [ "$(plat_size "$dir/memguard.log")" -lt 1048576 ] || mv -f "$dir/memguard.log" "$dir/memguard.log.1"
  echo "$(date '+%Y-%m-%dT%H:%M:%S') $*" >>"$dir/memguard.log"
}
lt() { awk -v a="$1" -v b="$2" 'BEGIN { exit !(a < b) }'; }

paused_ok() {  # the record of <lane pid> is of the lane.sh that runs now (its start time on line 2; a recycled pid's stale record has another); an older record without it passes
  _rec=$(awk -v p="$1" 'NR == 2 && $1 == p { print "x " $2 }' "$paused/$1" 2>/dev/null)
  [ -z "$_rec" ] || [ "$_rec" = "x $(plat_pstart "$1")" ]
}
job_pause() {  # job_pause <lane pid> <reason>: SIGSTOP the job's tree (two passes: a child forked meanwhile is caught by the second)
  _kb=$(plat_tree_rss "$1")
  { echo "$(date +%s) $_kb $2"; echo "$1 $(plat_pstart "$1")"; } >"$paused/.$1" && mv -f "$paused/.$1" "$paused/$1"  # first: the watchdog ending at any point after this still finds what to continue
  for _pass in 1 2; do for _q in $(plat_tree "$1" | awk '{ print $1 }'); do kill -STOP "$_q" 2>/dev/null; done; done
  { head -n 2 "$paused/$1"; plat_tree "$1" | while read -r _q _; do echo "$_q $(plat_pstart "$_q")"; done; } >"$paused/.$1"  # who, for a release after its lane.sh is gone
  mv -f "$paused/.$1" "$paused/$1"
  mg_log "PAUSE job=$1 rss=$(awk -v k="$_kb" 'BEGIN { printf "%.2f", k / 1048576 }')GB avail=$avail swapping=$sw swapgrow=${grew}MB: $2 :: $(ps -o command= -p "$1" | cut -c1-110)"
}
job_resume() {  # job_resume <lane pid>
  if [ -n "$(live_jobs | awk -v p="$1" '$1 == p')" ]; then
    if paused_ok "$1"; then for _q in $(plat_tree "$1" | awk '{ print $1 }'); do kill -CONT "$_q" 2>/dev/null; done; fi  # (not a recycled pid's: nothing of it was stopped by us)
  else cont_recorded "$1"; fi  # its lane.sh is gone
  rm -f "$paused/$1"
}
cont_recorded() {  # only what the record of <lane pid> lists and has the same start time
  tail -n +2 "$paused/$1" 2>/dev/null | while read -r _q _s; do [ "$(plat_pstart "$_q")" != "$_s" ] || kill -CONT "$_q" 2>/dev/null; done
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
  idle_s=${SP2_LANE_WATCH_IDLE_S:-20} maxpause=${SP2_LANE_MAXPAUSE_S:-900} samples= last=0 idle0=
  echo $$ >"$dir/memguard.pid"
  trap 'exit 0' INT TERM
  trap 'mg_release "the watchdog ended"' EXIT
  mg_log "START tick=${tick}s floor=${floor}GB settle=${settle}s swapgrow=${grow}MB/${win}s maxpause=${maxpause}s"
  while :; do
    now=$(plat_now) live=$(live_jobs) waiting=0
    for _f in "$paused"/*; do  # stopped, its lane.sh gone (or a recycled pid's stale record)
      [ -e "$_f" ] || continue
      if echo "$live" | awk -v p="${_f##*/}" -v r=1 '$1 == p { r = 0 } END { exit r }'; then
        paused_ok "${_f##*/}" || { cont_recorded "${_f##*/}"; rm -f "$_f"; mg_log "DROP job=${_f##*/} (a stale record: another lane.sh has the pid)"; }
      else job_resume "${_f##*/}"; mg_log "RELEASE job=${_f##*/} (its lane.sh is gone)"; fi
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
      if [ "$settled" = 1 ] && [ -n "$_p" ]; then job_pause "$_p" "$reason"; last=$(plat_now) samples= stopped_now=1; fi
    fi
    if [ "$settled" = 1 ] && [ -z "$stopped_now" ]; then
      _p=$(echo "$live" | while read -r p _; do [ ! -e "$paused/$p" ] || { echo "$p"; break; }; done)  # the oldest stopped
      if [ -n "$_p" ] && read -r _t0 _kb _ 2>/dev/null <"$paused/$_p" && [ -n "$_kb" ]; then  # the record can vanish meanwhile (job_del, DROP): set -u
        _now=$(plat_tree_rss "$_p")
        _back=$(awk -v a="$_kb" -v b="$_now" 'BEGIN { d = a - b; printf "%.2f", ((d > 0) ? d : 0) / 1048576 }')  # what must be faulted back from the compressor
        _age=$(awk -v n="$now" -v t="$_t0" 'BEGIN { printf "%d", n - t }')
        if { [ -z "$reason" ] && ! lt "$avail" "$(awk -v f="$floor" -v g="$_back" 'BEGIN { print f + g }')"; } ||
           { [ "$_age" -ge "$maxpause" ] && ! lt "$avail" "$floor"; }; then
          job_resume "$_p"; last=$(plat_now); mg_log "RESUME job=$_p faultback=${_back}GB avail=$avail stopped=${_age}s (floor $floor GB + what faults back, or the ${maxpause}s maximum)"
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

# `lane.sh --room [-m GB] <n>`: would a job of n processes be admitted NOW? The admission's own reads (scan, ahead, memok: the spare slots, the oldest
# waiter's need, available − unreal − n/2 against the floor), a verdict, nothing started and no lock taken. tools/run.sh asks both Macs (this file
# goes to the other one over ssh beside lane.sh and plat.sh) and puts the job where it fits. One line:
#   room <fit 0|1> <score> <processes> <GB> <slots n> <slots N> <spare> <queued slots> <unreal GB> <avail GB> <swapping 0|1>
# score = 0 when it fits, else the GB that must still be freed before it would: the larger of the slots short (n + every live waiter's slots − spare, in
# GB) and the memory short (floor + n/2 + unreal − available; a paging machine counts as having none), at least 0.1: what run.sh compares.
room_report() {
  scan; _s1=$spare; sleep 0.2; scan  # (a slot the guard or a waiter probes at that instant reads held: twice, the larger)
  [ "$spare" -ge "$_s1" ] || spare=$_s1
  _ahead=$(ahead) _q=0
  for _t in $(ls "$dir/queue" 2>/dev/null); do _w=${_t#*-}; ! kill -0 "${_w%-*}" 2>/dev/null || _q=$((_q + ${_t##*-})); done
  _ok=0; memok && _ok=1
  _fit=0; [ "$spare" -ge $((n + _ahead)) ] && [ $_ok -eq 1 ] && _fit=1
  echo "room $_fit $(awk -v f=$_fit -v n="$n" -v sp="$spare" -v q="$_q" -v u="$unreal" -v a="$avail" -v fl="$floor" -v s="$swapping" 'BEGIN {
    sd = (n + q - sp) / 2; md = fl + n / 2 + u - a; if (s == 1 && md < fl + n / 2) md = fl + n / 2
    sc = (sd > md) ? sd : md; if (sc < 0.1) sc = 0.1; printf "%.1f", f ? 0 : sc }') $p $gb $n $N $spare $_q $unreal $avail $swapping"
}
