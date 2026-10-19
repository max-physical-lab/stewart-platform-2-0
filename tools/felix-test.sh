#!/bin/sh
# npm run test:felix [-- ref]: the whole suite (npm test) of a commit, run on
# felix, the always-on Mac (this laptop runs the sessions and is CPU-bound:
# 10:29 for pytest here vs 2:50 there). The commit is fetched from this
# laptop over ssh (felix's remote `oscar`, into a namespace of this run's
# own; nothing is pushed anywhere) and checked out in its own worktree with
# its own venv, next to a copy of this checkout's build products (web/assets,
# cad/out): they are the working tree's, so test the commit they were built
# for (a ref other than HEAD, or a dirty tree, is warned about). Interrupted
# or failed, the run is stopped and removed on felix.
# Niced (10): the user's live twin (tools/felix-deploy.sh) comes first on felix.
# Queued (lockf): one suite at a time, each on every idle core (space/cores.py:
# pytest -n, node --test-concurrency), not seven side by side on a core apiece.
# Half the cores: the other half is the two run slots (tools/felix-slot.sh), so
# the suite, both runs and the live twin together fit felix (at full width they
# froze it twice, 2026-10-19).
# SP2_STRICT_SKIPS=1: a check skipped on stale inputs (tests/conftest.py skip_stale: a JS-parity
# fixture after a CAD change, motion_space.json after a geometry change) fails the run.
# Whole script in main(): the shell reads a function whole, so editing this file
# while a suite waits in the queue does not shift the bytes it reads next.
# Locked on felix for its whole life (tools/felix-lib.sh felix_hold) so that
# tools/felix-gc.sh never sweeps a suite that is still going. A cleanup that
# fails says so (tools/felix-gc.sh sweeps what it left).
set -eu
(set -o pipefail) 2>/dev/null && set -o pipefail  # a failed tar is a failure
main() {
  . "$(dirname "$0")/felix-lib.sh"
  tool=felix-test
  ref=$(git rev-parse --verify "${1:-HEAD}^{commit}")
  top=$(git rev-parse --show-toplevel)
  id=$ref-$$
  run=/tmp/sp2-test-$id
  lock=/tmp/sp2-test.lock
  wait=10800  # s in the queue before giving up (exit 75): a hung suite does not hold every later one; 3600 timed out behind 5 queued ~30 min suites
  pid=  # set before the traps: an interrupt before the background ssh starts has nothing to kill
  [ "$ref" = "$(git rev-parse HEAD)" ] || echo "felix-test: $ref is not HEAD: the build products are HEAD's" >&2
  git diff --quiet HEAD -- || echo "felix-test: uncommitted changes are not tested" >&2

  felix_hold
  trap felix_cleanup EXIT
  trap '[ -z "$pid" ] || kill $pid 2>/dev/null || :; exit 130' INT TERM

  ssh_ "$felix" "cd $repo && git fetch -q oscar '+refs/heads/*:refs/runs/$id/*' && git worktree add -q --detach $run $ref \
    && ln -s ~/$repo/node_modules $run/node_modules"
  tar -C "$top" -cf - web/assets cad/out | ssh_ "$felix" "tar -C $run -xf -"
  status=0
  probe=0; ssh_ "$felix" "lockf -ks -t 0 $lock true" || probe=$?
  [ "$probe" -ne 75 ] || echo "felix-test: queued behind another suite (at most $wait s)" >&2  # 75: EX_TEMPFAIL, held
  # In the background and waited for: a TERM to this script runs the cleanup now,
  # not once the suite (or its hour in the queue) ends — sh defers traps behind a foreground child.
  ssh_ "$felix" "cd $run && exec nice -n 10 lockf -k -t $wait $lock env SP2_WORKERS=\$(( \$(sysctl -n hw.ncpu) / 2 )) SP2_STRICT_SKIPS=1 \
    PATH=\$HOME/.local/bin:/opt/homebrew/bin:\$PATH npm --prefix $run test" </dev/null &  # $run: cleanup's pgrep finds a waiting one
  pid=$!
  wait $pid || status=$?
  echo "felix: npm test at $(git rev-parse --short "$ref"): exit $status"
  exit $status
}
main "$@"
exit
