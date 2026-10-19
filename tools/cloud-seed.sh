#!/bin/bash
# bash tools/cloud-seed.sh [--bg] [<checkout>]: put a checkout's build products (web/assets, cad/out; default: the
# main checkout) into the S3 artifact store and make them the `main` set (tools/cloud-publish.sh --as main; what
# `tools/cloud-pull.sh main` serves). Idempotent and resumable: only the objects S3 lacks go up, one object at a
# time (a lost link costs at most the object in flight), so run it again after any interruption, or after
# `npm run assets` changed something. About 3 min at 430 kB/s for a first seed (zstd: 149 MB -> 77 MB); a re-seed of
# an unchanged set sends 0 bytes. After it, a worktree that copied main's products ships nothing for them.
# --bg: detach (nohup), log to $CLOUD_STATE/seed.log.
set -eu
tool=cloud-seed
. "$(dirname "$0")/cloud-lib.sh"
. "$here/cloud-ship.sh"
bg=0
[ "${1:-}" != --bg ] || { bg=1; shift; }
if [ -n "${1:-}" ]; then
  top=$(cd "$1" && pwd)
else
  top=$(dirname "$(cd "$(git rev-parse --git-common-dir)" && pwd)")  # the main checkout, from any worktree of it
fi
if [ $bg = 1 ]; then
  nohup bash "$0" "$top" > "$CLOUD_STATE/seed.log" 2>&1 < /dev/null &
  echo "$tool: seeding $top in the background (log: $CLOUD_STATE/seed.log; pid $!)"
  exit 0
fi
tmp=$(mktemp -d "${TMPDIR:-/tmp}/sp2-seed.XXXXXX")
trap 'rm -rf "$tmp"' EXIT
t0=$(date +%s)
cloud_manifest "$top" "$tmp/manifest"
[ "$ah" != none ] || { echo "$tool: $top has no web/assets or cad/out" >&2; exit 1; }
echo "$tool: $top: $(wc -l < "$tmp/manifest" | tr -d ' ') files, assets $ah"
ship_lock "seed-$ah"  # one seed of a set per machine (not the job ship lock: a crawling legacy tar upload of the same set would hold us for hours)
bash "$here/cloud-publish.sh" "$top" --as main --job seed --sha "$(git -C "$top" rev-parse HEAD)" > /dev/null
echo "$tool: done in $(( $(date +%s) - t0 )) s"
