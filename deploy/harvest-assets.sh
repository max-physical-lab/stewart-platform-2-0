#!/bin/sh
# deploy/harvest-assets.sh <lane dir> <sha12>: take the build products of a lane run (a felix-run checkout, or any checkout whose
# web/assets and cad/out were built: the stamp-day lane) into the staged deploy ~/deploy/sp2-<sha12>, instead of rebuilding them
# (npm run assets: about an hour). An APFS clone (cp -c: no extra disk). Then the staged checkout judges them with its own code
# (source/assetsfresh.py: the provenance's stale products): a stale product is exit 4, and nothing is switched. Run it before tools/felix-gc.sh removes
# the lane dir. deploy-felix.sh calls it for --assets-from; it may be run by itself too. Refuses a deploy a service runs now.
set -u
lane=${1:-} sha12=${2:-}
[ -n "$lane" ] && [ -n "$sha12" ] || { echo "usage: sh deploy/harvest-assets.sh <lane dir> <sha12>" >&2; exit 64; }
here=$(cd "$(dirname "$0")" && pwd)
. "$here/../tools/plat.sh"  # plat_clone: cp -c on macOS, reflinks on Linux
state=${SP2_STATE_DIR:-$HOME/sp2-state}
deploys=${SP2_DEPLOY_DIR:-$HOME/deploy}
dest="$deploys/sp2-$sha12"
[ -e "$lane/web/assets/rig.json" ] || { echo "harvest: $lane/web/assets has no rig.json" >&2; exit 2; }
[ -d "$dest/web" ] || { echo "harvest: $dest is not staged (deploy-felix.sh makes it)" >&2; exit 2; }
for l in "$deploys"/*; do
  if [ -L "$l" ] && [ "$(readlink "$l" | sed 's|.*/||')" = "sp2-$sha12" ]; then
    echo "harvest: ${l##*/} runs $dest now: not replacing its assets under it" >&2
    exit 2
  fi
done
# -H: a lane dir's products may be links to another checkout's (felix-run links the main checkout's): clone the files, never the link
rm -rf "$dest/web/assets" && plat_clone -H "$lane/web/assets" "$dest/web/" || exit 1
if [ -d "$lane/cad/out" ]; then
  rm -rf "$dest/cad/out" && plat_clone -H "$lane/cad/out" "$dest/cad/" || exit 1
fi
# the freshness judgement is source/assetsfresh.py's alone (the deploy asks the same). Exit 1 there is a stale product (exit 4 here: rebuild);
# any other failure is the judge crashing, which is not a reason to rebuild for an hour (exit 1)
rc=0
fresh=$(cd "$dest" || { echo "no staged checkout: $dest"; exit 2; }; uv run --frozen python -m source.assetsfresh --repair 2>&1) || rc=$?  # a failed cd is a crash (2), not a stale verdict
case $rc in
  0) ;;
  1)
    echo "harvest: stale for $sha12 (deploy with --build-assets):" >&2
    printf '%s\n' "${fresh:-source.assetsfresh exited 1 without output}" >&2
    exit 4 ;;
  *)
    echo "harvest: the freshness check failed for $sha12 (exit $rc, not a stale product):" >&2
    printf '%s\n' "$fresh" >&2
    exit 1 ;;
esac
mkdir -p "$state"
jq -nc --arg utc "$(date -u +%Y-%m-%dT%H:%M:%SZ)" --arg sha "$sha12" --arg from "$(cd "$lane" && pwd -P)" \
  '{utc: $utc, sha: $sha, phase: "harvested", assets: "harvested", from: $from}' >> "$state/deploy.log"
echo "harvest: $lane -> $dest (fresh)"
