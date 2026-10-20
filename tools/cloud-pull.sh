#!/bin/bash
# bash tools/cloud-pull.sh <main | job id | asset hash> [--to <checkout>] [--bg] [--since <epoch> --alt <dir>]
# Materialize a published set of build products (tools/cloud-publish.sh) into a checkout's web/assets and cad/out
# from the S3 artifact store: the downlink, in the background if you like, resumable (a file that is already right is
# skipped, a partial one is a .pull.tmp that the next run replaces). Oscar never uploads for this; it pulls only what
# a human looks at.
#   main        the set the last main-ref build published (pointers/main.json)
#   <job id>    the set that job published (its status.json says)
#   <16 hex>    a set by its asset hash (manifests/<hash>.json)
#   --to        the checkout (default: this one, the git top level)
#   --bg        detach (nohup); log in $CLOUD_STATE/pull-<name>.log
#   --since N   a file here that differs AND changed after epoch N (the caller's own edit since a ship) is not
#               overwritten: the set's copy goes to --alt <dir> (relative to --to) with a warning
# Extra files already in the checkout stay (nothing is deleted). Afterwards this machine knows the set is in S3, so a
# job shipped from the checkout uploads nothing for it. SP2_S3_PAR: downloads in parallel (default 6).
set -eu
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
tool=pull
. "$here/cloud-s3.sh"

fetch1() {  # fetch1 <sha> <dest>: one object, decompressed and verified, moved into place
  local sha=$1 dest=$2 t=$2.pull.tmp
  mkdir -p "$(dirname "$dest")"
  if s3_aws s3 cp --only-show-errors "$S3/objects/$sha" - | zstd -dc > "$t" && [ "$(plat_sha256 "$t" | cut -d' ' -f1)" = "$sha" ]; then
    mv "$t" "$dest"
  else
    rm -f "$t"; echo "$tool: $dest: could not fetch objects/$sha" >&2; return 1
  fi
}
if [ "${1:-}" = fetch1 ]; then shift; fetch1 "$@"; exit; fi

target= to= bg=0 since= alt=
while [ $# -gt 0 ]; do case $1 in
  --to) to=${2:?}; shift 2 ;;
  --bg) bg=1; shift ;;
  --since) since=${2:?}; shift 2 ;;
  --alt) alt=${2:?}; shift 2 ;;
  -*) echo "usage: cloud-pull.sh <main|job id|asset hash> [--to <checkout>] [--bg] [--since <epoch> --alt <dir>]" >&2; exit 2 ;;
  *) target=$1; shift ;;
esac; done
[ -n "$target" ] || { echo "usage: cloud-pull.sh <main|job id|asset hash> [flags]" >&2; exit 2; }
[ -n "$to" ] || to=$(git rev-parse --show-toplevel)
to=$(cd "$to" && pwd)
if [ $bg = 1 ]; then
  log=$CLOUD_STATE/pull-$(printf '%s' "$target" | tr -c 'A-Za-z0-9._-' _).log
  nohup bash "$0" "$target" --to "$to" ${since:+--since "$since"} ${alt:+--alt "$alt"} > "$log" 2>&1 < /dev/null &
  echo "$tool: pulling $target into $to in the background (log: $log)"
  exit 0
fi

tmp=$(mktemp -d "${TMPDIR:-/tmp}/sp2-pull.XXXXXX")
trap 'rm -rf "$tmp"' EXIT
case $target in
  main) key=pointers/main.json ;;
  [0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f]) key= ah=$target ;;
  *) key=jobs/$target/status.json ;;
esac
if [ -n "$key" ]; then
  s3_aws s3 cp --only-show-errors "$S3/$key" "$tmp/ref.json" || { echo "$tool: $key is not in S3" >&2; exit 1; }
  if [ "$target" = main ]; then ah=$(sed -n 's/.*"ah":"\([0-9a-f]*\)".*/\1/p' "$tmp/ref.json")
  else ah=$(sed -n 's/.*"assets":"\([0-9a-f]*\)".*/\1/p' "$tmp/ref.json"); fi
  [ -n "${ah:-}" ] || { echo "$tool: $target published no build products" >&2; exit 1; }
fi
s3_aws s3 cp --only-show-errors "$S3/manifests/$ah.json" "$tmp/manifest.json" || { echo "$tool: manifests/$ah.json is not in S3" >&2; exit 1; }
# "path":{"sha":"…","size":N} a line (tools/cloud-s3.sh s3_manifest_json) -> "<sha>\t<path>"
sed -n 's/^"\(.*\)":{"sha":"\([0-9a-f]*\)","size":[0-9]*},\{0,1\}$/\2\t\1/p' "$tmp/manifest.json" > "$tmp/files"
n=$(wc -l < "$tmp/files" | tr -d ' ')
[ "$n" -gt 0 ] || { echo "$tool: manifests/$ah.json has no files" >&2; exit 1; }

# what is already right here: hash the files of the set that exist
cd "$to"
echo init > "$tmp/have"  # (awk below reads an EMPTY first file as the second)
awk -F'\t' '{ print $2 }' "$tmp/files" | while IFS= read -r p; do [ ! -f "$p" ] || printf '%s\0' "$p"; done \
  | xargs -0 sh -c ". '$here/plat.sh'; [ \$# -eq 0 ] || plat_sha256 \"\$@\"" sh >> "$tmp/have" || :
: > "$tmp/todo"
awk -F'\t' 'NR == FNR { h[substr($0, 67)] = substr($0, 1, 64); next } h[$2] != $1 { print $1 "\t" $2 }' "$tmp/have" "$tmp/files" > "$tmp/want" || :
while IFS=$'\t' read -r sha p; do
  dest=$p
  if [ -n "$since" ] && [ -e "$p" ] && [ "$(mtime_of "$p")" -ge "$since" ]; then
    dest=$alt/$p
    echo "$tool: $p changed here since the ship: the set's copy is $dest" >&2
  fi
  printf '%s\0%s\0' "$sha" "$dest" >> "$tmp/todo"
done < "$tmp/want"
todo=$(wc -l < "$tmp/want" | tr -d ' ')
echo "$tool: $target = assets $ah: $n files, $((n - todo)) already here, $todo to fetch"
[ "$todo" -eq 0 ] || xargs -0 -n 2 -P "${SP2_S3_PAR:-6}" bash "$0" fetch1 < "$tmp/todo"
[ -s "$KNOWN" ] || echo "m:init" > "$KNOWN"
{ cut -f1 "$tmp/files"; echo "m:$ah"; } >> "$KNOWN"  # (this machine now knows the set is in S3)
echo "$tool: done ($todo files fetched into $to)"
