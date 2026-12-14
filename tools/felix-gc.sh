#!/bin/sh
# sh tools/felix-gc.sh [-n]: sweep what felix-run left on
# felix when their cleanup could not reach it (felix down, ssh cut): the run
# worktrees /tmp/sp2-run-* that nothing holds, their
# refs/runs/<id>/* namespaces (and any namespace with no worktree at all),
# stale /tmp/sp2-lock-* files, then `git worktree prune`. -n lists and deletes
# nothing.
# A run still going is left alone: it holds /tmp/sp2-lock-<id> from before its
# first ssh to its cleanup (tools/felix-lib.sh felix_hold; the gaps between its
# ssh sessions have no process with its path in the command line), and a
# process with the path in its command line counts too.
# Runs under `sh -c` on felix: its login shell is zsh, where a glob with no match
# ends the script ("no matches found").
set -eu
main() {
  dry=0
  case "${1:-}" in
    "") ;;
    -n) dry=1 ;;
    *) echo "usage: sh tools/felix-gc.sh [-n]" >&2; exit 2 ;;
  esac
  . "$(dirname "$0")/felix-lib.sh"
  script=$(cat <<'REMOTE'
dry=$1; cd ~/"$2" || exit 1; marker=$3
say() { if [ "$dry" = 1 ]; then echo "would: $*"; else echo "$*"; fi; }
do_() { [ "$dry" = 1 ] || "$@"; }
held() { lockf -ksn -t 0 "$1" true; [ $? -eq 75 ]; }  # 75: EX_TEMPFAIL, the lock is held (69: no such file)
live() { held "/tmp/sp2-lock-$2" || pgrep -f "$1(/| |\$)" >/dev/null; }
# job_busy <id>: the job of a run is going, or it ended (or was lost) and its outputs are not collected yet and its record is under 3 days old
# (tools/felix-job.sh: a record with no rc and no live group is lost; a collected or cancelled one is done with).
job_busy() {
  rec=$HOME/sp2-state/jobs/$1
  [ -d "$rec" ] && [ ! -f "$rec/collected" ] || return 1
  if [ ! -f "$rec/rc" ]; then
    pg=$(cat "$rec/pgid" 2>/dev/null | tr -d ' \n')
    if [ -n "$pg" ] && kill -s 0 -- "-$pg" 2>/dev/null; then return 0; fi
  fi
  # the 3 days run from the end (rc, written when the job ends), not from the start (meta JSON): a job that ran for days and has just
  # ended is not old. A lost one (no rc) counts from its start.
  stamp=$rec/meta.json; [ ! -f "$rec/rc" ] || stamp=$rec/rc
  [ -n "$(find "$stamp" -mmin -4320 2>/dev/null)" ]
}
gone=
for d in "$marker"*; do
  [ -d "$d" ] || continue
  id=${d#"$marker"}
  if live "$d" "$id"; then echo "busy: $d"; continue; fi
  if job_busy "$id"; then echo "busy (job running or outputs not collected): $d"; continue; fi
  say "remove worktree $d"
  do_ git worktree remove --force "$d" 2>/dev/null || do_ rm -rf "$d"
  gone="$gone $d"
done
do_ git worktree prune
git for-each-ref --format='%(refname)' refs/runs | while read -r r; do
  id=${r#refs/runs/}; id=${id%%/*}
  busy=0
  held "/tmp/sp2-lock-$id" && busy=1
  job_busy "$id" && busy=1
  for d in "$marker$id"; do
    [ ! -e "$d" ] || case " $gone " in (*" $d "*) ;; (*) busy=1 ;; esac  # a dry run left it
  done
  [ $busy -eq 0 ] || continue
  say "delete $r"
  do_ git update-ref -d "$r"
done
# Job records 3 days after their folder last changed (the rc at the end, the collected mark), and not busy: the client keeps its own copy of
# the log (.git/sp2-runs), so this one is history (#1064: 14 days held ~430 MB a day on felix's own disk).
for rec in $(find -H "$HOME/sp2-state/jobs" -mindepth 1 -maxdepth 1 -type d -mmin +4320 2>/dev/null); do
  job_busy "${rec##*/}" && continue
  say "trim record $rec"
  do_ rm -rf "$rec"
done
# A lock file nobody holds, and not just made (lockf creates it before it locks).
for l in $(find -H /tmp -maxdepth 1 -name 'sp2-lock-*' -mmin +10); do
  held "$l" || { say "remove lock $l"; do_ rm -f "$l"; }
done
exit 0
REMOTE
)
  ssh_ "$target" "sh -c $(q "$script") sh $dry $(q "$repo") $(q "$run_marker")"
  exit 0
}
main "$@"
exit
