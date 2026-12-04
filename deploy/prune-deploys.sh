#!/bin/sh
# sh deploy/prune-deploys.sh [<deploy dir>]: the releases a deploy leaves behind (#349). Keeps every ~/deploy/<svc> symlink's target, sp2-live
# (com.stewart2.twin's rollback), and the newest SP2_DEPLOY_KEEP (3) others: the last switches' rollback targets. The rest are git worktrees of
# the repo and go with `git worktree remove`. deploy/deploy-felix.sh runs it after each switch that answers: the one step that adds a release.
# One line per release removed (or refused) on stdout; exit 0 even when one cannot be removed (a deploy that went live does not fail on it).
set -u
deploys=${1:-${SP2_DEPLOY_DIR:-$HOME/deploy}}
keep=${SP2_DEPLOY_KEEP:-3}
[ -d "$deploys" ] || exit 0
live=$(for l in "$deploys"/*; do [ -L "$l" ] && readlink "$l" | sed 's|.*/||'; done)
ls -dt "$deploys"/sp2-* 2>/dev/null | while IFS= read -r d; do
  name=${d##*/}
  [ -L "$d" ] && continue
  [ "$name" != sp2-live ] || continue
  printf '%s\n' "$live" | grep -qxF "$name" && continue
  echo "$d"
done | tail -n +"$((keep + 1))" | while IFS= read -r d; do
  repo=$(git -C "$d" rev-parse --path-format=absolute --git-common-dir 2>/dev/null)
  if [ -n "$repo" ] && git -C "$repo" worktree remove --force "$d"; then echo "pruned ${d##*/}"; else echo "could not remove $d"; fi
done
exit 0
