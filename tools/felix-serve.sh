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
# Locked on felix for its whole life (tools/felix-lib.sh felix_hold) so that
# tools/felix-gc.sh never sweeps a server that is still up; a cleanup that
# fails says so (tools/felix-gc.sh sweeps what it left).
set -eu
(set -o pipefail) 2>/dev/null && set -o pipefail  # a failed tar is a failure
cd "$(dirname "$0")/.."  # launch.json runs it from anywhere
. tools/felix-lib.sh
tool=felix-serve
ref=$(git rev-parse --verify "${1:-HEAD}^{commit}")
port=${2:-8731}
top=$(git rev-parse --show-toplevel)
id=$ref-$$
run=/tmp/sp2-serve-$id
pid=  # set before the traps: an interrupt before the background ssh starts has nothing to kill
[ "$ref" = "$(git rev-parse HEAD)" ] && git diff --quiet HEAD 2>/dev/null || \
  echo "felix-serve: the assets (web/assets, cad/out) are this working tree's; uncommitted code is not served" >&2

felix_hold
trap felix_cleanup EXIT
trap '[ -z "$pid" ] || kill $pid 2>/dev/null || :; exit 130' INT TERM

ssh_ "$felix" "cd $repo && git fetch -q oscar '+refs/heads/*:refs/runs/$id/*' && git worktree add -q --detach $run $ref"
tar -C "$top" -cf - web/assets cad/out | ssh_ "$felix" "tar -C $run -xf -"
echo "felix-serve: $(git rev-parse --short "$ref") on felix, page at http://localhost:$port/control.html"
# In the background and waited for: a TERM to this shell runs its trap (cleanup) at once.
# --project $run: uv execs python, whose command line then has the venv path in
# $run (and uv's own, while it syncs, has this one): cleanup's pgrep finds the process.
ssh_ -o ExitOnForwardFailure=yes -L "$port:127.0.0.1:$port" "$felix" \
  "cd $run && exec nice -n 10 env PATH=\$HOME/.local/bin:/opt/homebrew/bin:\$PATH uv run --project $run python -m host.server $port" &
pid=$!
wait $pid
