#!/bin/sh
# npm run test:felix [-- ref]: the whole suite (npm test) of a commit, run on
# felix, the always-on Mac (this laptop runs the sessions and is CPU-bound:
# 10:29 for pytest here vs 2:50 there). The commit is fetched from this
# laptop over ssh (felix's remote `oscar`; nothing is pushed anywhere), checked
# out in its own worktree there with its own venv, next to a copy of this
# checkout's build products (web/assets, cad/out: they must be the commit's).
set -eu
ref=$(git rev-parse "${1:-HEAD}")
top=$(git rev-parse --show-toplevel)
felix=chenliangyu@100.118.39.104
repo=project/stewart-platform-2-0
run=/tmp/sp2-test-$ref-$$
ssh "$felix" "cd $repo && git fetch -q oscar '+refs/heads/*:refs/remotes/oscar/*' && git worktree add -q --detach $run $ref \
  && ln -s ~/$repo/node_modules $run/node_modules"
tar -C "$top" -cf - web/assets cad/out | ssh "$felix" "tar -C $run -xf -"
status=0
ssh "$felix" "cd $run && PATH=\$HOME/.local/bin:/opt/homebrew/bin:\$PATH npm test" || status=$?
ssh "$felix" "cd $repo && git worktree remove --force $run"
echo "felix: npm test at $(git rev-parse --short "$ref"): exit $status"
exit $status
