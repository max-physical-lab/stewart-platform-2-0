#!/bin/sh
# deploy/crashreport.sh <svc> <status> <state dir> <checkout dir>: the crash reporter. deploy/sp2-host.sh runs it after a service exits
# abnormally (a status other than 0, and not a stop from launchd). It counts the service's crashes in a rolling window
# (CRASH_WINDOW_S, default 3600 s) in <state>/crashes/<svc>.crashes. On the 1st crash of a window and on every 10th it opens a GitHub
# issue for the crash's signature, or comments on the one already there (`gh issue list --search <signature>`, open or closed; labels
# crash and severity:high). The report: the fatal line (host/served/reallive.py _die: the log line whose event is "fatal"), the
# signature's basis with its numbers taken out, the last 50 lines of the service's error log, the host sha, the machine and the count.
# Only the crashed instance's own lines count (<state>/crashes/<svc>.run, written by deploy/sp2-host.sh); a KILL is attributed
# to its sender (the wrapper's KILL, or jetsam from a JetsamEvent report in CRASH_DIAG_DIR naming one of the instance's pids).
# No gh on PATH, or GitHub not answering: the report is written to <state>/crashes/report-<utc>-<svc>.md and this says so on stderr.
# CRASH_REPO: the repository (default max-physical-lab/stewart-platform-2-0; the tests point it at a fake). Always exits 0: the
# reporter never changes the restart (launchd's status is the wrapper's, not this script's).
set -u
svc=${1:?svc} rc=${2:-?} state=${3:?state dir} root=${4:?checkout dir}
# Exit-status contract (docs/entrypoints.md): status 128+N with N one of the stop signals the host traps (1 HUP, 2 INT, 15 TERM) is a
# stop: logged, never counted or filed. Every other status is a crash, a child killed by a crash signal (134 SIGABRT, 139 SIGSEGV) too.
case $rc in
  ''|*[!0-9]*) ;;
  *) if [ "$rc" -gt 128 ]; then
       case $((rc - 128)) in
         1|2|15)
           sig=$(kill -l $((rc - 128)) 2>/dev/null || echo "$((rc - 128))")
           echo "crashreport: $svc stopped by signal $sig (status $rc): not a crash, not filed" >&2
           exit 0 ;;
       esac
     fi ;;
esac
repo=${CRASH_REPO:-max-physical-lab/stewart-platform-2-0}
window=${CRASH_WINDOW_S:-3600}
dir="$state/crashes"
errlog="$state/logs/$svc.err.log"
mkdir -p "$dir" || exit 0
now=$(date +%s)
utc=$(date -u +%Y%m%dT%H%M%SZ)
machine="$(hostname -s 2>/dev/null || echo unknown)/${SP2_MACHINE:-?}"
sha=$(git -C "$root" rev-parse --short=12 HEAD 2>/dev/null || echo unknown)
# the issue is public: the account's home directory is written as ~ (the checkout path, the log's lines)
redact() { case ${HOME:-} in ''|/) cat ;; *) sed "s|$HOME|~|g" ;; esac; }

. "$(dirname "$0")/../tools/plat.sh"  # plat_mtime

# This instance's lines only (#388, #397, #371: the log holds every earlier instance, and its last fatal line was an older one's): the
# wrapper writes <state>/crashes/<svc>.run before it starts the service (start=<epoch>, from=<the log's size then>, pid=<uv>, then
# pid=<python>, and wrapper_kill=<grace> when its stop grace ran out and it KILLed them). No record (a hand run): the whole log.
runf="$dir/$svc.run"
field() { sed -n "s/^$1=\\([0-9][0-9]*\\)\$/\\1/p" "$runf" 2>/dev/null; }
start=$(field start | tail -n 1) from=$(field from | tail -n 1) pids=$(field pid | tr '\n' ' ') wkill=$(field wrapper_kill | tail -n 1)
seg="$dir/.$svc.segment"
trap 'rm -f "$seg"' EXIT
trap 'exit 0' HUP INT TERM  # (a stop while gh waits: the segment, up to a whole log, is still removed)
if [ -z "$from" ]; then
  cat "$errlog" > "$seg" 2>/dev/null || : > "$seg"
  scope="the whole log (no record of where this run began)"
elif [ "$(plat_size "$errlog")" -ge "$from" ]; then
  tail -c +"$((from + 1))" "$errlog" > "$seg" 2>/dev/null || : > "$seg"
  scope="this run's lines (the log from byte $from)"
else  # (shorter than at the start: cut during the run, so what it holds is this run's)
  cat "$errlog" > "$seg" 2>/dev/null || : > "$seg"
  scope="the whole log (cut during this run: shorter than at its start)"
fi

# A KILL (status 137) is never the process's own end, so the basis is who sent it: the wrapper (its stop grace ran out) or the kernel's
# memory killer (a JetsamEvent report written during this run names one of its pids with a reason; macOS kills with SIGKILL). No record
# names the sender: this run's fatal line if it logged one (it declared its end, then was killed: distinct fatals stay distinct issues),
# never its ERROR records (a failing hub logs them until jetsam kills it: they are not why it died), else "sender unknown". A fault
# signal (ABRT, SEGV, BUS…) is the process's own: its lines are the basis. A status above 128 that names no signal is an exit status.
basis= signame= killer= detail=
case $rc in ''|*[!0-9]*) ;; *) [ "$rc" -le 128 ] || signame=$(kill -l $((rc - 128)) 2>/dev/null | grep -v '^[0-9]*$') ;; esac
if [ "$signame" = KILL ]; then
  if [ -n "$wkill" ]; then
    killer="the wrapper" detail="it was still running $wkill s after the stop"
  elif [ -n "$start" ] && [ -n "$pids" ]; then
    for ips in "${CRASH_DIAG_DIR:-/Library/Logs/DiagnosticReports}"/JetsamEvent-*.ips; do
      [ -e "$ips" ] && [ "$(plat_mtime "$ips")" -ge "$start" ] || continue
      for p in $pids; do
        why=$(tail -n +2 "$ips" | jq -r --argjson p "$p" '.processes[]? | select(.pid == $p and .reason != null) | .reason' 2>/dev/null | head -n 1)
        [ -n "$why" ] || continue
        killer="jetsam ($why)" detail="$(basename "$ips"): pid $p; the largest process: $(tail -n +2 "$ips" | jq -r '.largestProcess // "?"' 2>/dev/null)"
        break 2
      done
    done
  fi
fi
fatal=$(grep -F '"event": "fatal"' "$seg" 2>/dev/null | tail -n 1)
if [ "$signame" = KILL ]; then
  # (only from this run's own segment: without a record of where it began, the log's fatal line may be an earlier instance's, #397)
  [ -n "$killer" ] || [ -z "$from" ] || basis=$(printf '%s\n' "$fatal" | jq -r '.msg // empty' 2>/dev/null)
  [ -n "$basis" ] || basis="$svc killed by signal $signame: ${killer:-sender unknown}"
fi
# the basis of any other exit, most specific first: the fatal line's message; the last exception line of a traceback (a JSON record's
# "exc", or a raw traceback the interpreter wrote); the last ERROR or CRITICAL record; else the status. Never the raw tail: aiohttp's
# access lines are INFO records, no failure (#246), and would be the signature.
[ -n "$basis" ] || basis=$(printf '%s\n' "$fatal" | jq -r '.msg // empty' 2>/dev/null)
[ -n "$basis" ] || basis=$(grep -F '"exc": "' "$seg" 2>/dev/null | tail -n 1 | jq -r '.exc | split("\n") | last // empty' 2>/dev/null)
[ -n "$basis" ] || basis=$(awk '/^Traceback \(most recent call last\):/ {t = 1; next} t && /^[^ \t]/ {last = $0; t = 0} END {print last}' "$seg" 2>/dev/null)
[ -n "$basis" ] || basis=$(grep -E '"level": "(ERROR|CRITICAL)"' "$seg" 2>/dev/null | tail -n 1 | jq -r '.msg // empty' 2>/dev/null)
[ -n "$basis" ] || [ -z "$signame" ] || basis="$svc killed by signal $signame"
[ -n "$basis" ] || basis="$svc exit $rc"
basis=$(printf '%s\n' "$basis" | redact)
norm=$(printf '%s' "$basis" | sed 's/[0-9][0-9.e+-]*/#/g')
if command -v shasum >/dev/null 2>&1; then hash="shasum -a 256"; else hash="sha256sum"; fi
sig=$(printf '%s %s\n' "$svc" "$norm" | $hash | cut -c1-12)

cf="$dir/$svc.crashes"  # one line a crash: "<epoch> <signature>"
touch "$cf"
awk -v keep=$((now - window)) '$1 > keep' "$cf" > "$cf.tmp" && mv "$cf.tmp" "$cf"
printf '%s %s\n' "$now" "$sig" >> "$cf"
n=$(wc -l < "$cf" | tr -d ' ')
if [ "$n" -ne 1 ] && [ $((n % 10)) -ne 0 ]; then
  echo "crashreport: $svc crash $n in ${window} s (signature $sig): counted, reported on the 1st and every 10th" >&2
  exit 0
fi

report="$dir/report-$utc-$svc.md"
{  # the report is public (the issue body): every path in it is redacted below
  printf '<!-- crash-signature: %s -->\n' "$sig"
  printf 'Service `%s` on `%s` exited with status %s: crash %s in the last %s s.\n\n' "$svc" "$machine" "$rc" "$n" "$window"
  printf -- '- signature: `%s` (the basis with its numbers taken out: `%s`)\n' "$sig" "$norm"
  printf -- '- host sha: `%s`, checkout `%s`\n- time: %s\n\n' "$sha" "$root" "$utc"
  [ "$signame" != KILL ] || printf 'Killed by signal KILL: %s%s.\n\n' "${killer:-no record names the sender}" "${detail:+ ($detail)}"
  printf 'Fatal line of this run:\n```\n%s\n```\n\n' "${fatal:-(none: this run logged no fatal line)}"
  printf 'Last 50 of %s, %s:\n```\n' "$errlog" "$scope"
  tail -n 50 "$seg" 2>/dev/null
  printf '```\n'
} | redact > "$report"
title="host crash: $svc: $(printf '%s' "$basis" | cut -c1-90)"

offline=
if ! command -v gh >/dev/null 2>&1; then
  offline="gh is not on PATH"
elif ! found=$(gh issue list -R "$repo" --label crash --state all --search "$sig in:body" --json number --jq '.[0].number // empty' 2>/dev/null); then
  offline="gh could not list the issues (offline?)"
fi
done=
if [ -z "$offline" ]; then
  if [ -n "$found" ]; then
    gh issue comment "$found" -R "$repo" --body-file "$report" >/dev/null 2>&1 && done="comment on #$found"
  else
    gh label create crash -R "$repo" --force --color B60205 >/dev/null 2>&1
    url=$(gh issue create -R "$repo" --title "$title" --body-file "$report" --label crash --label severity:high 2>/dev/null) && done="opened $url"
  fi
  [ -n "$done" ] || offline="gh could not write the issue (offline?)"
fi
if [ -n "$done" ]; then
  echo "crashreport: $svc crash $n (signature $sig): $done" >&2
else
  echo "crashreport: $svc crash $n (signature $sig): $offline; the report is $report" >&2
fi
exit 0
