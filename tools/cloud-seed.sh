#!/bin/bash
# bash tools/cloud-seed.sh [--bg] [<checkout>]: put a checkout's build products (web/assets, cad/out; default: the
# main checkout) into the S3 artifact store (tools/cloud-s3.sh) and write their manifest. Idempotent and
# resumable: it uploads only the objects S3 lacks, one object at a time (a lost link costs at most the object in
# flight), so run it again after any interruption, or after `npm run assets` changed something. About 10 min
# for a first seed at 270 kB/s (zstd halves the 149 MB); a re-seed of an unchanged set sends 0 bytes.
# --bg: detach (nohup), log to $CLOUD_STATE/seed.log. Once a main manifest exists, a job whose assets are main's
# ships nothing: the box fetches the set from S3.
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
s3_publish "$ah" "$top" "$tmp/manifest"
echo "$tool: done in $(( $(date +%s) - t0 )) s"
