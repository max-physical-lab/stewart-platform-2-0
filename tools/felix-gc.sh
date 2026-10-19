#!/bin/sh
# sh tools/felix-gc.sh [-n]: sweep what felix-run/felix-test/felix-serve left on
# felix when their cleanup could not reach it (felix down, ssh cut): the run
# worktrees /tmp/sp2-{run,test,serve}-* with no live process, their
# refs/runs/<id>/* namespaces (and any namespace with no worktree at all),
# then `git worktree prune`. A run still going is left alone (its path is in a
# live process's command line). -n lists and deletes nothing.
set -eu
main() {
  dry=0; [ "${1:-}" != -n ] || dry=1
  felix=chenliangyu@100.118.39.104
  repo=project/stewart-platform-2-0
  ssh -o BatchMode=yes -o ConnectTimeout=10 -o ServerAliveInterval=30 -o ServerAliveCountMax=6 "$felix" \
    "dry=$dry; cd $repo || exit 1
  say() { if [ \$dry -eq 1 ]; then echo \"would: \$*\"; else echo \"\$*\"; fi; }
  do_() { [ \$dry -eq 1 ] || \"\$@\"; }
  live() { pgrep -f \"\$1(/| |\\\$)\" >/dev/null; }  # a process holds the path
  for d in /tmp/sp2-run-* /tmp/sp2-test-* /tmp/sp2-serve-*; do
    [ -e \"\$d\" ] || continue
    live \"\$d\" && { echo \"busy: \$d\"; continue; }
    say \"remove worktree \$d\"
    do_ git worktree remove --force \"\$d\" || do_ rm -rf \"\$d\"
  done
  do_ git worktree prune
  git for-each-ref --format='%(refname)' refs/runs | while read -r r; do
    id=\${r#refs/runs/}; id=\${id%%/*}
    busy=0
    for d in /tmp/sp2-run-\$id /tmp/sp2-test-\$id /tmp/sp2-serve-\$id; do [ ! -e \"\$d\" ] || busy=1; done
    [ \$busy -eq 0 ] || continue
    say \"delete \$r\"
    do_ git update-ref -d \"\$r\"
  done"
}
main "$@"
exit
