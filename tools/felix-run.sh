#!/bin/sh
# sh tools/felix-run.sh <ref> '<command>' [path …]: run a command of a commit
# on felix, the always-on Mac (long pipelines — `npm run space` — belong
# there, not on this laptop), then copy the named paths back here under
# design/out/felix/<short ref>/. The checkout, the venv and the build
# products (web/assets, cad/out: this working tree's) are set up as
# tools/felix-test.sh sets them up, and removed afterwards.
# Niced (10): the user's live twin (tools/felix-deploy.sh) comes first on felix.
# Queued (tools/felix-slot.sh): two run slots, each on a quarter of the cores (SP2_WORKERS,
# space/cores.py); a third run waits for a free one.
# Whole script in main(): the shell reads a function whole, so editing this file
# while a run waits for hours does not shift the bytes it reads next.
# Locked on felix for its whole life (tools/felix-lib.sh felix_hold) so that
# tools/felix-gc.sh never sweeps a run that is still going. A cleanup that
# fails says so (tools/felix-gc.sh sweeps what it left).
set -eu
(set -o pipefail) 2>/dev/null && set -o pipefail  # a failed tar is a failure
main() {
  [ $# -ge 2 ] || { echo "usage: sh tools/felix-run.sh <ref> '<command>' [path …]" >&2; exit 2; }
  . "$(dirname "$0")/felix-lib.sh"
  tool=felix-run
  ref=$(git rev-parse --verify "$1^{commit}")
  [ "$ref" = "$(git rev-parse HEAD)" ] && git diff --quiet HEAD 2>/dev/null || \
    echo "felix-run: the assets (web/assets, cad/out) are this working tree's, built from other sources than $1's" >&2
  cmd=$2
  shift 2
  top=$(git rev-parse --show-toplevel)
  id=$ref-$$
  run=/tmp/sp2-run-$id
  back=$top/design/out/felix/$(git rev-parse --short "$ref")
  pid=  # set before the traps: an interrupt before the background ssh starts has nothing to kill

  felix_hold
  trap felix_cleanup EXIT
  trap '[ -z "$pid" ] || kill $pid 2>/dev/null || :; exit 130' INT TERM

  ssh_ "$felix" "cd $repo && git fetch -q oscar '+refs/heads/*:refs/runs/$id/*' && git worktree add -q --detach $run $ref \
    && ln -s ~/$repo/node_modules $run/node_modules"
  tar -C "$top" -cf - web/assets cad/out | ssh_ "$felix" "tar -C $run -xf -"
  ssh_ "$felix" "cat > $run/.slot.sh" < "$top/tools/felix-slot.sh"  # in $run: cleanup's pgrep finds a waiting one
  status=0
  # In the background and waited for: a TERM runs the cleanup now, not once the run ends.
  ssh_ "$felix" "cd $run && exec nice -n 10 env PATH=\$HOME/.local/bin:/opt/homebrew/bin:\$PATH sh $run/.slot.sh $(q "$cmd")" </dev/null &
  pid=$!
  wait $pid || status=$?
  if [ $# -gt 0 ]; then
    mkdir -p "$back"
    paths=; for f in "$@"; do paths="$paths $(q "$f")"; done
    if ssh_ "$felix" "cd $run && tar -cf -$paths" | tar -C "$back" -xf -; then
      echo "felix-run: copied$paths to $back"
    else
      echo "felix-run: copying$paths back failed" >&2
      [ "$status" -ne 0 ] || status=1
    fi
  fi
  echo "felix: $cmd at $(git rev-parse --short "$ref"): exit $status"
  exit $status
}
main "$@"
exit
