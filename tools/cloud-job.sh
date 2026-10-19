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
#   status <id>              EXIT <n> (the job ended with n) | RUNNING | NOTSTARTED
#   back <id>                tar of what the job wrote (newer than its start mark)
#   finish <id>            stop what still runs in jobs/<id>, remove it, keep the last 6 refs and 3 asset sets
set -eu
mode=$1 id=$2; shift 2
export PATH=$HOME/shims:$HOME/.local/bin:/usr/local/bin:$PATH
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1  # one BLAS summation order on every box (tests/conftest.py sets the same)
cd ~
case $mode in prep|finish) exec 9>>~/git.lock; flock 9 ;; esac  # jobs share one bare repo: one at a time in it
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
  # jobs/<id>.started: the command may have run (a dropped ssh is not a failed job); jobs/<id>.exit: its
  # own exit status, written when it ends (`status`): the client tells ssh's 255 from the job's.
  rm -f "jobs/$id.exit"; : > "jobs/$id.started"
  cd "jobs/$id"
  mem=$(awk '/MemTotal/ {print int($2/1048576)}' /proc/meminfo)
  echo "box: $(nproc --all) vCPU, ${mem} GB, $(uname -m); job $id, $p processes, numba cache $(du -sh ~/.cache/sp2-numba 2>/dev/null | cut -f1)"
  uv sync --frozen -q
  touch .sp2-mark; sleep 1  # what the job writes is newer than this (`back`)
  # The lane is ~/lane.sh, the caller's tools/lane.sh as of the ship (an older checkout's lane
  # counts RAM): one slot per vCPU (SP2_LANE_CPU), oversubscribed 2× (SP2_LANE_SLOTS = 2·ncpu): jobs
  # hold their slots through serial phases (a build, a merge step), so 1× left the box at load 7 of 32.
  # SP2_ON_BOX: a lane.sh called by the job does not forward again.
  r=0
  env SP2_ON_BOX=1 SP2_LANE_CPU=1 SP2_LANE_SLOTS="${SP2_LANE_SLOTS:-$((2 * $(nproc --all)))}" sh ~/lane.sh "$p" sh -c "$cmd" || r=$?  # lockf, sysctl: ~/shims
  echo "$r" > "$HOME/jobs/$id.exit"
  exit "$r" ;;
status)  # EXIT <n> | RUNNING | NOTSTARTED
  if [ -f "jobs/$id.exit" ]; then echo "EXIT $(cat "jobs/$id.exit")"
  elif [ -f "jobs/$id.started" ]; then echo RUNNING
  else echo NOTSTARTED; fi ;;
back)  # the mark itself goes first: the stream is never empty, and a missing job dir fails here
  cd "jobs/$id"
  { printf './.sp2-mark\0'
    find . \( -path ./.venv -o -path ./node_modules -o -path ./.git -o -name __pycache__ -o -name .pytest_cache -o -name .ruff_cache \) -prune \
      -o -type f -newer .sp2-mark ! -name .sp2-mark -print0; } | tar --null -T - -cf - ;;
finish)
  for d in /proc/[0-9]*; do  # whatever still has the job dir as its cwd (a dropped ssh does not stop its children)
    c=$(readlink "$d/cwd" 2>/dev/null || :)
    case $c in "$HOME/jobs/$id"|"$HOME/jobs/$id"/*) kill -9 "${d#/proc/}" 2>/dev/null || : ;; esac
  done
  git -C sp2.git worktree remove --force "$HOME/jobs/$id" 2>/dev/null || rm -rf "jobs/$id"
  rm -f "jobs/$id.started" "jobs/$id.exit"
  git -C sp2.git worktree prune
  # Housekeeping never touches another caller's live job: a ref whose job dir exists stays, an asset set is
  # removed only when it is not one of the 3 newest AND untouched for an hour (a prep may be copying it).
  git -C sp2.git for-each-ref --sort=-committerdate --format='%(refname)' refs/heads/j-\* | tail -n +7 \
    | while read -r r; do [ -d "jobs/${r#refs/heads/j-}" ] || git -C sp2.git update-ref -d "$r"; done
  ls -dt assets/*/ 2>/dev/null | tail -n +4 | while read -r d; do [ -n "$(find "$d" -maxdepth 0 -mmin +60)" ] && rm -rf "$d"; done ;;
esac
