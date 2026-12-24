#!/bin/sh
# sh review-scripts/crp/run.sh quick K/N | emu K/N | timers | tilt     (in a clean checkout of the branch, a cloud session's)
export SP2_NO_JOBDESK='cloud session: no jobdesk'
here=$PWD
case $1 in
quick) # four worktrees, one venv: each mutates its own files
  uv sync -q --frozen 2>/dev/null; k=${2%/*}; n=${2#*/}
  export UV_NO_SYNC=1 UV_PROJECT_ENVIRONMENT="$here/.venv"
  for i in 0 1 2 3; do
    git worktree add -q --detach "../crp$i" HEAD || exit 3
    for made in $(git status --ignored --porcelain | sed -n 's|^!! \(.*[^/]\)/*$|\1|p' | grep -v __pycache__); do  # (the built products, node_modules)
      mkdir -p "../crp$i/$(dirname "$made")"; ln -s "$here/$made" "../crp$i/$made" 2>/dev/null
    done
    (cd "../crp$i" && "$here/.venv/bin/python" review-scripts/crp/mutants.py quick "$((k * 4 + i))/$((n * 4))"; echo "part $i rc $?") &
  done
  wait ;;
bound) uv run python review-scripts/crp/mutants.py bound 0/1 ;;
emu) shift; uv run python review-scripts/crp/mutants.py emu "$@" ;;
timers)
  printf 'closes 60\nsilent 60\nbeats 8\n' | xargs -P4 -L1 sh -c 'PYTHONPATH=. uv run python review-scripts/crp/timers.py "$0" "$1"' ;;
tilt)
  printf 'raises 0.4\nraises 0.8\nsilent 0.4\nsilent 0.8\nsilent 1.5\nquiet 0.4\nquiet 0.8\nquiet 1.5\n' | xargs -P4 -L1 sh -c 'PYTHONPATH=. uv run python review-scripts/crp/tilt.py "$0" "$1" 2>&1 | grep -v "^$" | tail -20' ;;
esac
