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
# A cleanup that fails says so (tools/felix-gc.sh sweeps what it left).
set -eu
(set -o pipefail) 2>/dev/null && set -o pipefail  # a failed tar is a failure
main() {
  [ $# -ge 2 ] || { echo "usage: sh tools/felix-run.sh <ref> '<command>' [path …]" >&2; exit 2; }
  ref=$(git rev-parse --verify "$1^{commit}")
  [ "$ref" = "$(git rev-parse HEAD)" ] && git diff --quiet HEAD 2>/dev/null || \
    echo "felix-run: the assets (web/assets, cad/out) are this working tree's, built from other sources than $1's" >&2
  cmd=$2
  shift 2
  q() { printf "'%s'" "$(printf '%s' "$1" | sed "s/'/'\\\\''/g")"; }  # one shell word, quotes and all
  top=$(git rev-parse --show-toplevel)
  felix=chenliangyu@100.118.39.104
  repo=project/stewart-platform-2-0
  id=$ref-$$
  run=/tmp/sp2-run-$id
  back=$top/design/out/felix/$(git rev-parse --short "$ref")
  ssh_() { ssh -o BatchMode=yes -o ConnectTimeout=10 -o ServerAliveInterval=30 -o ServerAliveCountMax=6 "$@"; }
  pid=  # set before the trap: an interrupt before the background ssh starts has nothing to kill

  # The run's whole process group (its ssh session): the children's command lines
  # do not hold $run (pytest, lockf's). Not this shell's: it holds $run too.
  # The pattern ends at the run's path: a pid that is another's prefix is not matched.
  cleanup() {
    ssh_ "$felix" "for p in \$(pgrep -f '$run(/| |\$)'); do g=\$(ps -o pgid= -p \$p) && [ \$g -ne \$(ps -o pgid= -p \$\$) ] && kill -- -\$g; done ; rc=0
      cd $repo && { [ ! -e $run ] || git worktree remove --force $run; } || rc=1
      git for-each-ref --format='%(refname)' refs/runs/$id | xargs -n1 git update-ref -d || rc=1
      exit \$rc" >/dev/null 2>&1 || echo "felix-run: cleanup of $run / refs/runs/$id on felix failed (felix down?); tools/felix-gc.sh sweeps it" >&2
  }
  trap cleanup EXIT
  trap '[ -z "$pid" ] || kill $pid 2>/dev/null; exit 130' INT TERM

  ssh_ "$felix" "cd $repo && git fetch -q oscar '+refs/heads/*:refs/runs/$id/*' && git worktree add -q --detach $run $ref \
    && ln -s ~/$repo/node_modules $run/node_modules"
  tar -C "$top" -cf - web/assets cad/out | ssh_ "$felix" "tar -C $run -xf -"
  ssh_ "$felix" "cat > $run/.slot.sh" < "$top/tools/felix-slot.sh"  # in $run: cleanup's pkill finds a waiting one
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
