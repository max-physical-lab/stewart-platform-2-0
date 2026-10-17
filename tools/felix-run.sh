#!/bin/sh
# sh tools/felix-run.sh <ref> '<command>' [path …]: run a command of a commit
# on felix, the always-on Mac (long pipelines — `npm run space` — belong
# there, not on this laptop), then copy the named paths back here under
# design/out/felix/<short ref>/. The checkout, the venv and the build
# products (web/assets, cad/out: this working tree's) are set up as
# tools/felix-test.sh sets them up, and removed afterwards.
set -eu
[ $# -ge 2 ] || { echo "usage: sh tools/felix-run.sh <ref> '<command>' [path …]" >&2; exit 2; }
ref=$(git rev-parse --verify "$1^{commit}")
cmd=$2
shift 2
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
ssh_ "$felix" "cd $run && exec env PATH=\$HOME/.local/bin:/opt/homebrew/bin:\$PATH sh -c '$cmd'" || status=$?
if [ $# -gt 0 ]; then
  mkdir -p "$back"
  ssh_ "$felix" "cd $run && tar -cf - $*" | tar -C "$back" -xf - && echo "felix-run: copied $* to $back"
fi
echo "felix: $cmd at $(git rev-parse --short "$ref"): exit $status"
exit $status
