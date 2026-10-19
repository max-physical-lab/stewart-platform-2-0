#!/bin/sh
# sh tools/felix-gc.sh [-n]: sweep what felix-run/felix-test/felix-serve left on
# felix when their cleanup could not reach it (felix down, ssh cut): the run
# worktrees /tmp/sp2-{run,test,serve}-* that nothing holds, their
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
dry=$1; cd ~/"$2" || exit 1
say() { if [ "$dry" = 1 ]; then echo "would: $*"; else echo "$*"; fi; }
do_() { [ "$dry" = 1 ] || "$@"; }
held() { lockf -ksn -t 0 "$1" true; [ $? -eq 75 ]; }  # 75: EX_TEMPFAIL, the lock is held (69: no such file)
live() { held "/tmp/sp2-lock-$2" || pgrep -f "$1(/| |\$)" >/dev/null; }
gone=
for d in /tmp/sp2-run-* /tmp/sp2-test-* /tmp/sp2-serve-*; do
  [ -d "$d" ] || continue
  id=${d##*/}; id=${id#sp2-*-}
  if live "$d" "$id"; then echo "busy: $d"; continue; fi
  say "remove worktree $d"
  do_ git worktree remove --force "$d" 2>/dev/null || do_ rm -rf "$d"
  gone="$gone $d"
done
do_ git worktree prune
git for-each-ref --format='%(refname)' refs/runs | while read -r r; do
  id=${r#refs/runs/}; id=${id%%/*}
  busy=0
  held "/tmp/sp2-lock-$id" && busy=1
  for d in /tmp/sp2-run-$id /tmp/sp2-test-$id /tmp/sp2-serve-$id; do
    [ ! -e "$d" ] || case " $gone " in (*" $d "*) ;; (*) busy=1 ;; esac  # a dry run left it
  done
  [ $busy -eq 0 ] || continue
  say "delete $r"
  do_ git update-ref -d "$r"
done
# A lock file nobody holds, and not just made (lockf creates it before it locks).
for l in $(find -H /tmp -maxdepth 1 -name 'sp2-lock-*' -mmin +10); do
  held "$l" || { say "remove lock $l"; do_ rm -f "$l"; }
done
exit 0
REMOTE
)
  ssh_ "$felix" "sh -c $(q "$script") sh $dry $(q "$repo")"
  exit 0
}
main "$@"
exit
