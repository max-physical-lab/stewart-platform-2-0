#!/bin/sh
# sh tools/felix-serve.sh [ref] [port]: the host (host/server.py) of a commit
# served from felix, the always-on Mac, through an ssh tunnel: the page is
# http://localhost:<port>/control.html here (default 8731; the deployed main,
# tools/felix-deploy.sh, is on 8730). The live session
# runs at felix's speed, not this laptop's (on battery in Low Power Mode,
# oscar ran a plant step 2.7× slower: 137 vs 55 µs). The checkout, venv and
# build products (web/assets, cad/out: this working tree's) are set up as
# tools/felix-test.sh sets them up; stopped (Ctrl-C), the server and its
# checkout are removed on felix.
# Niced (10): the user's live twin (tools/felix-deploy.sh) comes first on felix.
set -eu
(set -o pipefail) 2>/dev/null && set -o pipefail  # a failed tar is a failure
cd "$(dirname "$0")/.."  # launch.json runs it from anywhere
ref=$(git rev-parse --verify "${1:-HEAD}^{commit}")
port=${2:-8731}
top=$(git rev-parse --show-toplevel)
felix=chenliangyu@100.118.39.104
repo=project/stewart-platform-2-0
id=$ref-$$
run=/tmp/sp2-serve-$id
ssh_() { ssh -o BatchMode=yes -o ConnectTimeout=10 "$@"; }
[ "$ref" = "$(git rev-parse HEAD)" ] && git diff --quiet HEAD 2>/dev/null || \
  echo "felix-serve: the assets (web/assets, cad/out) are this working tree's; uncommitted code is not served" >&2

cleanup() {
  ssh_ "$felix" "pkill -f '$run' ; cd $repo && git worktree remove --force $run ; \
    git for-each-ref --format='%(refname)' refs/runs/$id | xargs -n1 git update-ref -d" >/dev/null 2>&1 || true
}
trap cleanup EXIT
trap 'exit 130' INT TERM

ssh_ "$felix" "cd $repo && git fetch -q oscar '+refs/heads/*:refs/runs/$id/*' && git worktree add -q --detach $run $ref"
tar -C "$top" -cf - web/assets cad/out | ssh_ "$felix" "tar -C $run -xf -"
echo "felix-serve: $(git rev-parse --short "$ref") on felix, page at http://localhost:$port/control.html"
ssh_ -o ExitOnForwardFailure=yes -L "$port:127.0.0.1:$port" "$felix" \
  "cd $run && exec nice -n 10 env PATH=\$HOME/.local/bin:/opt/homebrew/bin:\$PATH uv run python -m host.server $port" &
wait $!  # in the background: a TERM to this shell runs its trap (cleanup) at once
