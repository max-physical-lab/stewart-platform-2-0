#!/bin/sh
# Piped over ssh by tools/cloud-ship.sh (`ssh box sh -s -- <mode> <id> …`), on
# the box. Shared state in ~ (all of it survives between jobs on a warm box):
#   sp2.git          bare repo: every ref shipped so far (the next bundle is relative to them)
#   assets/<hash>/   web/assets + cad/out as sent (sent only when the hash is new)
#   nm/<hash>/       node_modules by package-lock hash
#   .cache/sp2-numba the kernels' cache (source/jitdir.py): shared by every job's checkout
#   jobs/<id>/       one job: a worktree + its own .venv (uv's cache makes `uv sync` seconds)
# Modes:
#   prep <id> <ref> <hash>   worktree of <ref> in jobs/<id>, assets copied in, node_modules linked
#   run  <id> <p> <cmd>      uv sync, then <cmd> in tools/lane.sh (p processes; the box's RAM sizes the lane)
#   finish <id>              stop what still runs in jobs/<id>, remove it, keep the last 6 refs and 3 asset sets
set -eu
mode=$1 id=$2; shift 2
export PATH=$HOME/shims:$HOME/.local/bin:/usr/local/bin:$PATH
cd ~
case $mode in
prep)
  ref=$1 hash=$2
  git -C sp2.git update-ref "refs/heads/j-$id" "$ref"
  git -C sp2.git worktree add -q --detach "$HOME/jobs/$id" "$ref"
  cp -a "assets/$hash/." "jobs/$id/"
  cd "jobs/$id"
  if [ -f package-lock.json ]; then
    h=$(sha256sum package-lock.json | cut -c1-16)
    (flock 8; [ -d ~/nm/$h/node_modules ] || { mkdir -p ~/nm/$h; cp package.json package-lock.json ~/nm/$h/
      cd ~/nm/$h && npm ci --silent --no-audit --no-fund; }) 8>>~/nm.lock
    ln -s ~/nm/$h/node_modules node_modules
  fi ;;
run)
  p=$1 cmd=$2
  cd "jobs/$id"
  mem=$(awk '/MemTotal/ {print int($2/1048576)}' /proc/meminfo)
  echo "box: $(nproc) vCPU, ${mem} GB, $(uname -m); job $id, $p processes, numba cache $(du -sh ~/.cache/sp2-numba 2>/dev/null | cut -f1)"
  uv sync --frozen
  if [ -f tools/lane.sh ]; then exec sh tools/lane.sh "$p" sh -c "$cmd"; fi  # lockf, sysctl: ~/shims
  SP2_WORKERS=$p exec nice -n 10 sh -c "$cmd" ;;
finish)
  for d in /proc/[0-9]*; do  # whatever still has the job dir as its cwd (a dropped ssh does not stop its children)
    c=$(readlink "$d/cwd" 2>/dev/null || :)
    case $c in "$HOME/jobs/$id"|"$HOME/jobs/$id"/*) kill -9 "${d#/proc/}" 2>/dev/null || : ;; esac
  done
  git -C sp2.git worktree remove --force "$HOME/jobs/$id" 2>/dev/null || rm -rf "jobs/$id"
  git -C sp2.git worktree prune
  git -C sp2.git for-each-ref --sort=-committerdate --format='%(refname)' refs/heads/j-\* | tail -n +7 | xargs -r -n1 git -C sp2.git update-ref -d
  ls -dt assets/*/ 2>/dev/null | tail -n +4 | xargs -r rm -rf ;;
esac
