#!/bin/bash
# The caller's side of the S3 artifact store (the bucket and its layout: tools/cloud-infra.sh). Sourced by
# tools/cloud-ship.sh and tools/cloud-seed.sh; `bash tools/cloud-s3.sh put <sha256> <file>` is one upload
# (the parallel worker). Oscar's uplink is ~150-270 kB/s, so the rule is: the caller sends INTENT over ssh
# (a commit, a command, a manifest of ~10 KB) and a build product goes up at most once, ever, straight to
# S3 (`aws s3 cp`: multipart, retried), never down a job's ssh pipe. Every consumer is in the same region.
#   objects/<sha256>           one file's content, zstd-compressed (halves the bytes oscar sends), keyed by the
#                              sha256 of the UNcompressed bytes (checked before upload and again when fetched)
#   manifests/<asset hash>.json  {"v":1,"ah":…,"files":{"web/assets/x":{"sha":…,"size":…},…}}, one entry a line;
#                              written after every object it names is there, so "the manifest exists" = "complete"
# Env: SP2_S3_PAR (uploads in parallel, default 6), SP2_S3_MAX_BW (e.g. 100KB/s: the aws CLI's own cap per
# upload, forces 1 at a time; for testing a slow link), SP2_S3_SENT (a file: "<sha> <bytes>" appended per upload),
# SP2_S3_RETRY (seconds of back-off per retry step, default 1; 0 in tests).
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
. "$here/cloud.env"
. "$here/cloud-state.sh"
export AWS_PAGER="" AWS_DEFAULT_REGION=$CLOUD_REGION
S3=s3://$CLOUD_BUCKET

s3_aws() {
  if [ -n "${SP2_S3_MAX_BW:-}" ]; then
    printf '[default]\nregion = %s\ns3 =\n  max_bandwidth = %s\n' "$CLOUD_REGION" "$SP2_S3_MAX_BW" > "$CLOUD_STATE/aws-bw.config"
    AWS_CONFIG_FILE=$CLOUD_STATE/aws-bw.config aws "$@"
  else
    aws "$@"
  fi
}

# cloud_manifest <top> <out>: sets $names (the build-product dirs that exist in <top>) and $ah (the sha256 of
# the manifest, 16 hex; "none" when there are no build products), and writes the manifest "<sha256>  <path>" a
# line to <out>. 0.6 s for 150 MB: a mtime key re-shipped everything for every `cp -R` of the assets.
cloud_manifest() {
  names=$(cd "$1" && ls -d web/assets cad/out 2>/dev/null | tr '\n' ' ') ah=none
  : > "$2"
  [ -z "$names" ] && return 0
  (cd "$1" && find $names -type f -print0 | LC_ALL=C sort -z | xargs -0 sh -c ". '$here/plat.sh'; plat_sha256 \"\$@\"" sh) > "$2" || return 1
  ah=$(plat_sha256 < "$2" | cut -c1-16)
}

# s3_put <sha256> <file>: one object. Retried; the file is hashed again first (it may have changed since the
# manifest: a wrong content under a sha key would poison the store for everybody).
s3_put() {
  local sha=$1 f=$2 z t
  [ "$(plat_sha256 "$f" | cut -d' ' -f1)" = "$sha" ] || { echo "cloud-s3: $f changed since its manifest was made" >&2; return 1; }
  z=$(mktemp "${TMPDIR:-/tmp}/sp2-s3.XXXXXX")
  zstd -q -3 -f -o "$z" "$f" || { rm -f "$z"; return 1; }
  for t in 1 2 3 4 5; do
    if s3_aws s3 cp --only-show-errors "$z" "$S3/objects/$sha"; then
      [ -z "${SP2_S3_SENT:-}" ] || echo "$sha $(plat_size "$z")" >> "$SP2_S3_SENT"
      rm -f "$z"; return 0
    fi
    sleep "$((t * ${SP2_S3_RETRY:-1}))"
  done
  rm -f "$z"; echo "cloud-s3: $f: upload failed 5 times" >&2; return 1
}

# s3_have: the shas in S3, one a line (to stdout; 1 when AWS did not answer)
s3_have() {
  local out
  out=$(s3_aws s3api list-objects-v2 --bucket "$CLOUD_BUCKET" --prefix objects/ --query 'Contents[].Key' --output text) || return 1
  printf '%s\n' "$out" | tr '\t' '\n' | sed 's|^objects/||' | grep -E '^[0-9a-f]{64}$' | sort -u || :
}

# s3_manifest_json <ah> <manifest>: the manifest as JSON (to stdout), one file a line; the box and
# tools/cloud-pull.sh read it with sed, so the line shape is part of the format
s3_manifest_json() {
  local line sha p first=1
  printf '{"v":1,"ah":"%s","files":{\n' "$1"
  while IFS= read -r line; do
    sha=${line%% *} p=${line#*  }
    [ $first = 1 ] || printf ',\n'
    first=0
    printf '"%s":{"sha":"%s","size":%s}' "$p" "$sha" "$(plat_size "$top/$p")"
  done < "$2"
  printf '\n}}\n'
}

# s3_publish <ah> <top> <manifest>: afterwards manifests/<ah>.json and every object it names are in S3; only
# what S3 lacks goes up. 1 when it could not be done (the caller falls back to the tar over ssh).
# Needs $tool, $tmp. Says what this machine sent.
s3_publish() {
  local ah=$1 top=$2 man=$3 par=${SP2_S3_PAR:-6} have sent=$tmp/s3.sent n bytes
  command -v aws >/dev/null 2>&1 && command -v zstd >/dev/null 2>&1 || { echo "$tool: S3 path needs aws and zstd on this machine" >&2; return 1; }
  if s3_aws s3api head-object --bucket "$CLOUD_BUCKET" --key "manifests/$ah.json" >/dev/null 2>&1; then
    echo "$tool: build products $ah: already in S3 (sent 0 bytes)" >&2; return 0
  fi
  if grep -q '["\\]' "$man"; then echo "$tool: a build-product path has a quote or backslash" >&2; return 1; fi
  have=$(s3_have) || { echo "$tool: could not list s3://$CLOUD_BUCKET" >&2; return 1; }
  printf '%s\n' "$have" > "$tmp/s3.have"
  awk 'NR == FNR { h[$1] = 1; next } !($1 in h) && !s[$1]++ { print $1; print substr($0, 67) }' "$tmp/s3.have" "$man" > "$tmp/s3.todo"
  : > "$sent"
  n=$(( $(wc -l < "$tmp/s3.todo") / 2 ))
  if [ "$n" -gt 0 ]; then
    [ -z "${SP2_S3_MAX_BW:-}" ] || par=1
    echo "$tool: build products $ah: $n of $(wc -l < "$man" | tr -d ' ') files are new to S3 (uploading, $par at a time)" >&2
    tr '\n' '\0' < "$tmp/s3.todo" | (cd "$top" && SP2_S3_SENT=$sent xargs -0 -n 2 -P "$par" bash "$here/cloud-s3.sh" put) || return 1
  fi
  s3_manifest_json "$ah" "$man" > "$tmp/s3.json"
  s3_aws s3 cp --only-show-errors "$tmp/s3.json" "$S3/manifests/$ah.json" || return 1
  bytes=$(awk '{ s += $2 } END { print s + 0 }' "$sent")
  echo "$tool: build products $ah: in S3 now ($n new objects, sent $bytes bytes + manifest $(plat_size "$tmp/s3.json"))" >&2
}

if [ "${BASH_SOURCE[0]}" = "$0" ]; then  # run directly: the parallel worker (and nothing else)
  case ${1:-} in put) shift; s3_put "$@" ;; *) echo "usage: cloud-s3.sh put <sha256> <file>" >&2; exit 2 ;; esac
fi
