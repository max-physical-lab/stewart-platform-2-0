#!/bin/sh
# sh tools/felix-run.sh <ref> '<command>' [path …]: run a command of a commit
# on felix, the always-on Mac (long pipelines — `npm run space` — belong
# there, not on this laptop), then copy the named paths back here under
# design/out/felix/<short ref>/. The checkout, the venv and the build
# products (web/assets, cad/out: this working tree's) are set up as
# tools/felix-test.sh sets them up, and removed afterwards.
# Niced (10): the user's live twin (tools/felix-deploy.sh) comes first on felix.
# SP2_WORKERS: parallel jobs use every core felix has free (space/cores.py).
set -eu
(set -o pipefail) 2>/dev/null && set -o pipefail  # a failed tar is a failure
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
ssh_() { ssh -o BatchMode=yes -o ConnectTimeout=10 "$@"; }

cleanup() {
  ssh_ "$felix" "pkill -f '$run' ; cd $repo && git worktree remove --force $run ; \
    git for-each-ref --format='%(refname)' refs/runs/$id | xargs -n1 git update-ref -d" >/dev/null 2>&1 || true
}
trap cleanup EXIT
trap 'exit 130' INT TERM

ssh_ "$felix" "cd $repo && git fetch -q oscar '+refs/heads/*:refs/runs/$id/*' && git worktree add -q --detach $run $ref \
  && ln -s ~/$repo/node_modules $run/node_modules"
tar -C "$top" -cf - web/assets cad/out | ssh_ "$felix" "tar -C $run -xf -"
status=0
ssh_ "$felix" "cd $run && exec nice -n 10 env SP2_WORKERS=\$(sysctl -n hw.ncpu) PATH=\$HOME/.local/bin:/opt/homebrew/bin:\$PATH sh -c $(q "$cmd")" || status=$?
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
