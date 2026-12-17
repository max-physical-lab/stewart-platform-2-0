#!/bin/sh
# deploy/build-assets.sh <sha|main>: a commit's built products into this Mac's product cache (source/publish.py keep_set), holding no deploy
# lock, so a build of hours refuses no other deploy (#830). `deploy-felix.sh --build-assets` runs this first; the locked prepare then takes the
# kept set in seconds (deploy/ops.json assets.repair_cmd). It builds in a worktree of its own (~/.cache/sp2-build/<sha12>, removed once the
# set is kept, left for a look when the build fails); a set this Mac already holds for the commit is not built again.
#   sh deploy/build-assets.sh --resolve <sha|main>   prints the commit's full sha (main: origin/main, fetched), so build and prepare agree
#   sh deploy/build-assets.sh --ship <sha|main>      the same, then the kept set to felix's product cache (deploy/ship-set.sh): the build is this Mac's
#                                                    (`jobdesk deploy-build`: a Mac with room), felix's prepare only takes the set and its switch is seconds (#836)
#   --staged (first, inside a jobdesk task)          a full build is a task of its own (`jobdesk asset-full`), sized by its own history, and this one
#                                                    waits for it: pulling and repairing take 0.15-1.35 GB, a full build up to 5.7 (#959)
#   sh deploy/build-assets.sh --full <sha>           that task: the full build, in the worktree the waiting run made and keeps locked
# Exit: 0 kept | 1 a step failed | 4 built and still not fresh | 64 usage | 75 this commit is being built.
set -u
here=$(cd "$(dirname "$0")" && pwd)
. "$here/../tools/plat.sh" || exit 78
say() { echo "build-assets: $*" >&2; }
resolve=0 ship= staged= full=
[ "${1:-}" != --resolve ] || { resolve=1; shift; }
[ "${1:-}" != --full ] || { full=1; shift; }
[ "${1:-}" != --staged ] || { staged=1; shift; }
[ "${1:-}" != --ship ] || { ship=1; shift; }
ref=${1:-}
[ -n "$ref" ] || { say "usage: sh deploy/build-assets.sh [--resolve|--full|--staged --ship|--ship] <sha|main>"; exit 64; }
repo=$(hwc_env REPO "$HOME/$(ops_get .checkout_rel)")
git -C "$repo" fetch -q origin || { say "git fetch failed"; exit 1; }
[ "$ref" != main ] || ref=origin/main
sha=$(git -C "$repo" rev-parse --verify -q "$ref^{commit}") || { say "no commit $ref"; exit 64; }
[ "$resolve" = 0 ] || { echo "$sha"; exit 0; }
sha12=$(printf '%s' "$sha" | cut -c1-12)
state=$(ops_state)
mkdir -p "$state/run" "$state/logs"
dir=$(hwc_env BUILD_DIR "$HOME/.cache/sp2-build")/$sha12
environment() {  # of a build in the current directory, the worktree
  venv=$(sh tools/felix-venv.sh ensure "$HOME/.cache/sp2-venv") || { say "the environment for this uv.lock is not ready"; exit 1; }
  export UV_PROJECT_ENVIRONMENT="$venv" UV_FROZEN=1 UV_NO_SYNC=1
  # A deploy takes what the judge takes (#832): when no whole set is fresh (a stale delivery table, say), a kept search the judge accepts is not
  # searched again for 100 minutes because the search's code has since changed (space/__main__.py; a developer's `npm run space` still matches code).
  export SP2_KEPT_BY_JUDGE=1
}
build_all() {  # every product, from an empty tree
  git clean -qfdx -- web/assets cad/out
  cmd=$(jq -r '.assets.build_cmd // empty' deploy/ops.json)
  [ -n "$cmd" ] || { say "deploy/ops.json has no assets.build_cmd"; exit 64; }
  log=$state/logs/assets-$sha12.log
  say "building: $cmd (log: $log)"
  sh -c "$cmd" >"$log" 2>&1 </dev/null || { say "the build failed (the worktree stays at $dir): tail of $log:"; tail -n 20 "$log" >&2; exit 1; }
}
if [ -n "$full" ]; then  # (the --staged run that submitted this holds the commit's lock and waits)
  cd "$dir" || { say "no build worktree $dir: --full runs only as the task deploy-build submits"; exit 64; }
  environment
  build_all
  exit 0
fi
if [ -z "${SP2_BUILD_LOCKED:-}" ]; then  # one build of a commit at a time
  SP2_BUILD_LOCKED=1 exec $(plat_lockf_cmd "$HWC_OPS_SH") -k -t 0 "$state/run/build-$sha12.lock" sh "$0" ${staged:+--staged} ${ship:+--ship} "$sha"
fi
git -C "$repo" worktree remove --force "$dir" >/dev/null 2>&1
rm -rf "$dir"
git -C "$repo" worktree prune
mkdir -p "${dir%/*}" && git -C "$repo" worktree add -q --detach "$dir" "$sha" && cd "$dir" || { say "could not make the build worktree $dir"; exit 1; }
environment
judge() {  # 0 fresh, 1 stale; a judge that gave no verdict ends the run: a crash is not a stale product (#827)
  said=$(uv run python -m source.assetsfresh 2>&1); rc=$?
  case $rc in 0 | 1) return "$rc" ;; esac
  say "the freshness judge gave no verdict (status $rc): $said"
  exit 1
}
sh tools/assets-pull.sh local; [ $? -ne 73 ] || { say "a kept copy was not judged (see above)"; exit 1; }
if ! judge; then
  # Repair before building (#915): a copy one repair from fresh (a stale delivery table, say) is taken, from this Mac or else from felix, which
  # keeps the newest sets, and repaired in minutes. Whatever that leaves stale is built, from an empty tree.
  sh tools/assets-pull.sh --repairable local >&2
  sh tools/assets-pull.sh --repairable felix >&2
  log=$state/logs/repair-$sha12.log
  say "repairing, if a repair can (log: $log)"
  uv run python -m source.assetsfresh --repair >"$log" 2>&1 </dev/null
fi
if ! judge; then
  if [ -n "$staged" ] && [ -n "${JOBDESK_TASK:-}" ]; then  # submitted from this script's checkout: its .jobdesk.toml places and sizes it
    jd=${SP2_JOBDESK:-$HOME/.local/bin/jobdesk}
    id=$(cd "$here/.." && "$jd" asset-full "$sha" --why "full asset build $sha12" --no-wait) || { say "the full build could not be submitted"; exit 1; }
    say "no copy can be repaired: the full build is task $id"
    trap '"$jd" kill "$id" >/dev/null 2>&1; exit 1' HUP INT TERM
    "$jd" wait "$id" >&2 || { say "the full build (task $id) failed; the worktree stays at $dir"; exit 1; }
    trap - HUP INT TERM
  else
    build_all
  fi
  judge || { say "built, and still not fresh: $said"; exit 4; }
fi
kept=$(uv run python -m source.publish --require-set 2>&1 >/dev/null) || { echo "$kept" >&2; say "the set was not kept (the worktree stays at $dir)"; exit 1; }
echo "$kept" >&2
# #1285: a deploy's build also builds the commit's rtcore daemon (keyed by its rtcore tree, built in this worktree) and ships it to felix's cache,
# so the deploy's check finds it; without it the service would run the frozen Python runner. cargo is this Mac's (oscar); a missing one fails here.
if [ -n "$ship" ]; then
  (cd "$dir" && sh deploy/build-rtcore.sh --ship) >&2 || { say "the rtcore daemon of $sha12 did not build or ship (the worktree stays at $dir)"; exit 1; }
fi
cd "$repo" && git worktree remove --force "$dir"
say "the set of $sha12 is in the product cache"
[ -z "$ship" ] && exit 0
set_dir=$(printf '%s\n' "$kept" | sed -n 's/^publish: set kept in //p' | tail -n 1)
[ -d "$set_dir" ] || { say "publish named no kept set directory: '$set_dir'"; exit 1; }
sh "$here/ship-set.sh" "$set_dir"
