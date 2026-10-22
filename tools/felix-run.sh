#!/bin/sh
# sh tools/felix-run.sh [-m GB] <n> <ref> '<command>' [path …]: a heavy job of a commit on felix's lane
# (user, 2026-10-23: felix, the always-on M3 Air, is a full lane beside oscar's; `sh tools/where.sh`
# says which has room). The commit is fetched from this laptop over ssh (felix's remote `oscar`, else
# origin when pushed) into a run worktree /tmp/sp2-run-<sha>-<pid> on felix, the command runs there
# under felix's own `sh tools/lane.sh [-m GB] <n> sh -c '<command>'` (n processes of GB each, as for
# the local lane; its memory gate and slots apply), niced (10); the output streams here; the named
# paths are copied back under design/out/felix/<short ref>/ (never in place); the worktree goes.
# Before each run felix's main checkout is fast-forwarded to oscar's main when it is clean: lane.sh
# hands over to that checkout's copy of itself, so this keeps felix's lane current.
# Build products: web/assets and cad/out are this checkout's. When their asset signature is felix
# main's (space/signature.py; same bytes of rig/catalog/joint_limits and the same code constants) the
# run worktree links to felix main's two directories (SP2_FELIX_ASSETS=ship tars this checkout's
# instead: for a job that rewrites them — `npm run assets` — a link would write into felix main's);
# otherwise they are tarred over (tar | ssh: macOS openrsync cannot push). venv: `uv sync --frozen
# --group rl` in the worktree (uv's cache makes it quick); node_modules: felix main's.
# Cancelled (INT/TERM), the run's whole process group on felix is killed and its worktree removed.
# Whole script in main(): the shell reads a function whole, so editing this file while a run waits
# does not shift the bytes it reads next. Locked on felix for the run's life (tools/felix-lib.sh
# felix_hold) so tools/felix-gc.sh never sweeps a run that is still going; a cleanup that fails says
# so (felix-gc sweeps what it left).
#   sh tools/felix-run.sh 1 HEAD 'uv run pytest -q tests/test_rl_pivot.py'
#   sh tools/felix-run.sh -m 2 4 HEAD 'npm run space' web/assets/motion_space.json
set -eu
(set -o pipefail) 2>/dev/null && set -o pipefail  # a failed tar is a failure
main() {
  gb=
  if [ "${1:-}" = -m ]; then [ $# -ge 2 ] || usage_; gb=$2; shift 2; fi
  [ $# -ge 3 ] || usage_
  case $gb in '' | [0-9]*) ;; *) usage_ ;; esac
  case $1 in '' | *[!0-9]* | 0*) usage_ ;; esac
  n=$1 cmd=$3
  . "$(dirname "$0")/felix-lib.sh"
  tool=felix-run
  ref=$(git rev-parse --verify "$2^{commit}") || exit 2
  shift 3
  top=$(git rev-parse --show-toplevel)
  short=$(git rev-parse --short "$ref")
  id=$ref-$$
  run=/tmp/sp2-run-$id
  back=$top/design/out/felix/$short
  pid=  # set before the traps: an interrupt before the background ssh starts has nothing to kill

  felix_hold  # (felix down: it says so and fails)
  trap felix_cleanup EXIT
  trap '[ -z "$pid" ] || kill $pid 2>/dev/null || :; exit 130' INT TERM

  # felix main fast-forwarded (clean, on main only), then the commit: from oscar by its sha (git's v2 protocol
  # serves any sha), else origin; kept under refs/runs/<id> (the cleanup deletes it) for the worktree.
  ssh_ "$felix" "cd $repo && if [ \"\$(git branch --show-current)\" = main ] && git diff --quiet && git diff --cached --quiet \
    && git fetch -q oscar main 2>/dev/null && git merge -q --ff-only FETCH_HEAD 2>/dev/null; then :; \
    else echo 'felix-run: felix main not fast-forwarded (dirty, off main, or no news)' >&2; fi" || :
  ssh_ "$felix" "cd $repo && { git cat-file -e $ref 2>/dev/null && git update-ref refs/runs/$id/ref $ref \
    || git fetch -q oscar $ref:refs/runs/$id/ref || git fetch -q origin $ref:refs/runs/$id/ref; } \
    && git worktree add -q --detach $run $ref && ln -s ~/$repo/node_modules $run/node_modules" \
    || { echo "felix-run: $short could not be fetched on felix (not on oscar's repo or origin?)" >&2; exit 69; }

  assets_
  # uv sync before the lane (it is light; the lane's memory is the job's); UV_FROZEN: the run never rewrites uv.lock
  ssh_ "$felix" "cd $run && PATH=\$HOME/.local/bin:/opt/homebrew/bin:\$PATH nice -n 10 uv sync --frozen --group rl -q" >&2 \
    || { echo "felix-run: uv sync failed on felix" >&2; exit 1; }

  # In the background and waited for: a TERM runs the cleanup now, not once the run ends. A plain sh -c, no
  # exec: its command line holds $run, which is how the cleanup finds the group (the job's own need not).
  status=0
  job='cd "$1" && shift && nice -n 10 env PATH=$HOME/.local/bin:/opt/homebrew/bin:$PATH UV_FROZEN=1 SP2_LOCAL=1 sh "$@"; r=$?; exit $r'
  ssh_ "$felix" "sh -c $(q "$job") felix-run $(q "$run") tools/lane.sh ${gb:+-m $gb} $n sh -c $(q "$cmd")" </dev/null &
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
  echo "felix: $cmd at $short: exit $status"
  exit $status
}
usage_() { echo "usage: sh tools/felix-run.sh [-m GB] <processes ≥ 1> <ref> '<command>' [path …]" >&2; exit 2; }
# assets_: web/assets and cad/out into the run worktree: linked to felix main's when their signature is the same, else tarred.
assets_() {
  [ -d "$top/web/assets" ] || { echo "felix-run: this checkout has no web/assets: none shipped (npm run assets builds them)" >&2; return 0; }
  sig='from space.signature import assets_signature as s; print(s())'
  mine=$(cd "$top" && uv run python -c "$sig" 2>/dev/null) || mine=
  there=$(ssh_ "$felix" "cd $repo && PATH=\$HOME/.local/bin:/opt/homebrew/bin:\$PATH uv run python -c $(q "$sig")" 2>/dev/null) || there=
  if [ -n "$mine" ] && [ "$mine" = "$there" ] && [ "${SP2_FELIX_ASSETS:-}" != ship ]; then
    ssh_ "$felix" "mkdir -p $run/web $run/cad && ln -s ~/$repo/web/assets $run/web/assets && ln -s ~/$repo/cad/out $run/cad/out"
    echo "felix-run: web/assets, cad/out: felix main's (signature $mine)" >&2
  else
    COPYFILE_DISABLE=1 tar --no-xattrs -C "$top" -cf - web/assets cad/out | ssh_ "$felix" "tar -C $run -xf -"
    echo "felix-run: web/assets, cad/out: shipped (signature here ${mine:-?}, felix main ${there:-?})" >&2
  fi
}
main "$@"
exit
