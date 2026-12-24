#!/bin/sh
# sh review-scripts/cbr/run.sh quick K/N   (in a clean checkout of the branch, a cloud session's)
export SP2_NO_JOBDESK='cloud session: no jobdesk'
here=$PWD
case $1 in
quick) # four worktrees, one venv: each mutates its own files
  uv sync -q --frozen 2>/dev/null; k=${2%/*}; n=${2#*/}
  export UV_NO_SYNC=1 UV_PROJECT_ENVIRONMENT="$here/.venv"
  for i in 0 1 2 3; do
    git worktree add -q --detach "../cbr$$-$i" HEAD || exit 3
    for made in $(git status --ignored --porcelain | sed -n 's|^!! \(.*[^/]\)/*$|\1|p' | grep -v __pycache__); do  # (the built products, node_modules)
      mkdir -p "../cbr$$-$i/$(dirname "$made")"; ln -s "$here/$made" "../cbr$$-$i/$made" 2>/dev/null
    done
    (cd "../cbr$$-$i" && "$here/.venv/bin/python" review-scripts/cbr/mutants.py quick "$((k * 4 + i))/$((n * 4))"; echo "part $i rc $?") &
  done
  wait ;;
esac
