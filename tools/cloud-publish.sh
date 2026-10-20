#!/bin/bash
# bash tools/cloud-publish.sh <checkout> [--as main] [--if-changed <asset hash>] [--sha <commit>] [--job <id>]
# Publish a checkout's build products (web/assets, cad/out) to the S3 artifact store (tools/cloud-s3.sh): the objects S3
# lacks, then manifests/<asset hash>.json. Prints the asset hash on stdout (nothing when the checkout has no build
# products, or with --if-changed when its hash is that one: the job read the products and wrote none). The box runs it
# at the end of a job that wrote build products (tools/cloud-job.sh), from ~/tools; tools/cloud-seed.sh runs it on
# the main checkout. A published set is what tools/cloud-pull.sh materializes.
#   --as main    also write pointers/main.json: "the manifest the last main-ref build published" (cloud-pull.sh main)
#   --sha        the commit the products were built from (recorded in the pointer)
# Messages go to stderr; SP2_S3_PAR (uploads in parallel, default 6) as in cloud-s3.sh.
set -eu
tool=publish
. "$(dirname "$0")/cloud-s3.sh"
top= as= ifc= sha= job=
while [ $# -gt 0 ]; do case $1 in
  --as) as=${2:?}; shift 2 ;;
  --if-changed) ifc=${2:?}; shift 2 ;;
  --sha) sha=${2-}; shift 2 ;;
  --job) job=${2-}; shift 2 ;;
  -*) echo "usage: cloud-publish.sh <checkout> [--as main] [--if-changed <ah>] [--sha <commit>] [--job <id>]" >&2; exit 2 ;;
  *) top=$(cd "$1" && pwd); shift ;;
esac; done
[ -n "$top" ] || { echo "usage: cloud-publish.sh <checkout> [flags]" >&2; exit 2; }
tmp=$(mktemp -d "${TMPDIR:-/tmp}/sp2-publish.XXXXXX")
trap 'rm -rf "$tmp"' EXIT
cloud_manifest "$top" "$tmp/manifest"
[ "$ah" != none ] || exit 0
[ "$ah" != "$ifc" ] || exit 0
s3_objects "$ah" "$top" "$tmp/manifest"
s3_manifest_put "$ah" "$top" "$tmp/manifest"
if [ -n "$as" ]; then
  printf '{"ah":"%s","sha":"%s","job":"%s","ts":%s}\n' "$ah" "$sha" "$job" "$(date +%s)" > "$tmp/pointer.json"
  s3_aws s3 cp --only-show-errors "$tmp/pointer.json" "$S3/pointers/$as.json"
  echo "$tool: pointers/$as.json -> $ah" >&2
fi
echo "$ah"
