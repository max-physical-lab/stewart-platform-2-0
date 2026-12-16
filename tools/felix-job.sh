#!/bin/sh
# sh tools/felix-job.sh <verb> …: the felix-side half of tools/felix-run.sh, run over ssh with this file on stdin
# (`ssh … "sh -s -- <verb> …" < tools/felix-job.sh`: the client's copy always runs, whatever commit the job is). Verbs:
#   start <id> <run> <sha> <short> <n> <gb> <cmd> <jobline> <ins> <ins_sha> [path …]  launch the job detached; prints "started <id> pgid <pid>"
#       (<ins>: the gitignored inputs shipped with it, space-separated, for a rerun; <ins_sha>: their sha256 digests in the same order, as shipped;
#       "" when none)
#   follow <id> <offset>  the log from byte <offset> on, until the job is over (rc written, or gone without one)
#   status <id>           "running - <c>" | "done <rc> <c>" | "lost - <c>"; c=1 once collected (outputs fetched, or cancelled)
#   cancel <id> <signal>  send that signal (2 INT, 15 TERM) to the job's group, KILL after a grace; rc = 128+signal unless it had ended; marked collected
#   collected <id>        the outputs are fetched (or nothing is wanted): the record is done
#   meta <id>             the record's meta JSON
#   list                  one line per record: id, state, age, sha, cmd, last log line
# A record is ~/sp2-state/jobs/<id>/ (its own folder, not the recordings' runs/: #1064): meta JSON (at start), log (the job's stdout and stderr), pgid (its session: setsid makes
# the job's wrapper the group leader, so the group id is the pid perl ran), rc (the exit status, written atomically when the job
# ends), collected (marker). The job starts under perl's POSIX::setsid (macOS has no setsid(1)) with stdin from /dev/null and
# all output into log: the ssh that started it holds nothing of it, so its death or a SIGHUP does not reach the job.
set -u
STATE=$HOME/sp2-state/jobs
OLD=$HOME/sp2-state/runs  # a job started by a felix-job.sh from before #1064 keeps its record here, also when its client's checkout moves on mid-job
rec() { if [ ! -d "$STATE/$1" ] && [ -d "$OLD/$1" ]; then echo "$OLD/$1"; else echo "$STATE/$1"; fi; }
jesc() { printf '%s' "$1" | perl -0777 -pe 's/\\/\\\\/g; s/"/\\"/g; s/\n/\\n/g; s/\t/\\t/g; s/\r/\\r/g'; }  # a JSON string: newline, tab, CR escaped so jq decodes the exact bytes (the record is what --rerun replays)
alive() { [ -n "$1" ] && kill -s 0 -- "-$1" 2>/dev/null; }  # (kill -s: dash, Linux's /bin/sh, rejects "kill -0 -- -PID")
pgid_of() { cat "$(rec "$1")/pgid" 2>/dev/null | tr -d ' \n'; }

# state <id>: running | done <rc> | lost. The rc is checked again after the group looks dead: the wrapper writes it just before it exits.
state() {
  d=$(rec "$1")
  if [ -f "$d/rc" ]; then echo "done $(cat "$d/rc")"; return 0; fi
  if alive "$(pgid_of "$1")"; then echo running; return 0; fi
  if [ -f "$d/rc" ]; then echo "done $(cat "$d/rc")"; else echo lost; fi
}

start() {  # start <id> <run> <sha> <short> <n> <gb> <cmd> <jobline> [path …]
  id=$1 run=$2 sha=$3 short=$4 n=$5 gb=$6 cmd=$7 job=$8 ins=$9 ins_sha=${10}
  shift 10
  d=$(rec "$id")
  mkdir -p "$d" || exit 1
  {
    printf "%s\n" '{'
    printf "%s\n" " \"id\": \"$(jesc "$id")\","
    printf "%s\n" " \"sha\": \"$(jesc "$sha")\","
    printf "%s\n" " \"short\": \"$(jesc "$short")\","
    printf "%s\n" " \"cmd\": \"$(jesc "$cmd")\","
    printf "%s\n" " \"n\": $n,"
    printf "%s\n" " \"gb\": \"$(jesc "$gb")\","
    printf "%s\n" " \"run\": \"$(jesc "$run")\","
    printf "%s\n" " \"started\": $(date +%s),"
    printf ' "ins": ['
    sep=
    for p in $ins; do printf '%s"%s"' "$sep" "$(jesc "$p")"; sep=,; done
    printf "%s\n" '],'
    printf ' "ins_sha": ['
    sep=
    for h in $ins_sha; do printf '%s"%s"' "$sep" "$h"; sep=,; done
    printf "%s\n" '],'
    printf ' "outs": ['
    sep=
    for p in "$@"; do printf '%s"%s"' "$sep" "$(jesc "$p")"; sep=,; done
    printf "%s\n" ']'
    printf "%s\n" '}'
  } >"$d/meta.tmp" && mv "$d/meta.tmp" "$d/meta.json" || exit 1
  : >"$d/log"
  # The wrapper reports its own id *after* setsid. Redirecting stdout to the log closes
  # the readiness pipe before the job runs. A failed launch closes it without a group id.
  wrap='echo "$$" >"$1/pgid" || exit 1; echo "$$"; exec </dev/null >>"$1/log" 2>&1; sh -c "$2"; r=$?; echo $r >"$1/rc.tmp" && mv "$1/rc.tmp" "$1/rc"'
  pg=$(perl -MPOSIX -e 'POSIX::setsid() or die "setsid: $!\n"; $SIG{INT} = $SIG{QUIT} = "DEFAULT"; exec @ARGV' sh -c "$wrap" felix-job "$d" "$job" </dev/null 2>>"$d/log" &)
  [ -n "$pg" ] || { echo "felix-job: could not start $id (see $d/log)" >&2; exit 1; }
  echo "started $id pgid $pg"
}

follow() {  # follow <id> <offset>: prints the log from byte <offset>; each pass reads the log only after it has looked at the job
  # (a pass starts two processes, wc and sleep: the group id is read once, start wrote it before it answered; 8 a pass made 3-4 followers
  # felix's largest source of new processes, stewart#1109)
  d=$(rec "$1") off=$2 pg=$(pgid_of "$1")
  [ -f "$d/log" ] || { echo "felix-job: no job $1 here" >&2; exit 4; }
  while :; do
    fin=0 up=0
    [ -f "$d/rc" ] && fin=1
    alive "$pg" && up=1
    sz=$(($(wc -c <"$d/log")))
    [ "$sz" -le "$off" ] || { tail -c +$((off + 1)) "$d/log" | head -c $((sz - off)); off=$sz; }  # exactly the bytes counted: a write since wc is the next pass's
    [ "$fin" = 1 ] && exit 0
    [ "$up" = 1 ] || exit 0  # gone without an rc: lost; the client reads the state
    sleep 1
  done
}

status() {  # status <id>
  s=$(state "$1")
  c=0
  [ -f "$(rec "$1")/collected" ] && c=1
  case $s in
    done\ *) echo "done ${s#done } $c" ;;
    *) echo "$s - $c" ;;
  esac
}

cancel() {  # cancel <id> <signal>
  d=$(rec "$1")
  [ -d "$d" ] || exit 0
  pg=$(pgid_of "$1")
  if alive "$pg"; then
    case $2 in 2) sig=INT ;; *) sig=TERM ;; esac  # the signal asked for, not always TERM (the rc says 128+$2)
    kill -s "$sig" -- "-$pg" 2>/dev/null
    i=0
    while alive "$pg" && [ "$i" -lt 50 ]; do sleep 0.1; i=$((i + 1)); done
    alive "$pg" && kill -s KILL -- "-$pg" 2>/dev/null
  fi
  [ -f "$d/rc" ] || { echo $((128 + $2)) >"$d/rc.tmp" && mv "$d/rc.tmp" "$d/rc"; }
  : >"$d/collected"
}

list() {
  [ -d "$STATE" ] || return 0
  for d in "$STATE"/*/; do
    [ -d "$d" ] || continue
    id=$(basename "$d")
    c=
    [ -f "$d/collected" ] && c=", collected"
    started=$(sed -n 's/^ "started": \([0-9]*\),$/\1/p' "$d/meta.json" 2>/dev/null)
    sha=$(sed -n 's/^ "short": "\(.*\)",$/\1/p' "$d/meta.json" 2>/dev/null)
    cmd=$(sed -n 's/^ "cmd": "\(.*\)",$/\1/p' "$d/meta.json" 2>/dev/null)
    last=$(tail -n 1 "$d/log" 2>/dev/null | cut -c 1-80)
    s=$(state "$id")
    [ "$s" != lost ] || s="lost (rerunnable)"  # no rc, no live group: the machine rebooted or the job died with it; never rerun by itself
    printf '%s  %s%s  %ss ago  %s  %s  | %s\n' "$id" "$s" "$c" "$(($(date +%s) - ${started:-0}))" "$sha" "$cmd" "$last"
  done
}

case ${1:-} in
  start) shift; start "$@" ;;
  follow) shift; follow "$@" ;;
  status) shift; status "$@" ;;
  cancel) shift; cancel "$@" ;;
  collected) shift; [ -d "$(rec "$1")" ] && : >"$(rec "$1")/collected" ;;
  meta) cat "$(rec "$2")/meta.json" ;;
  list) list ;;
  *) echo "felix-job.sh: no verb '${1:-}' (start follow status cancel collected meta list)" >&2; exit 2 ;;
esac
