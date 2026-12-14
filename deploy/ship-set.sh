#!/bin/sh
# deploy/ship-set.sh <kept set dir>: a set of built products this Mac kept (source/publish.py keep_set, <cache>/sets/<name>) into felix's product cache
# under the same name, so felix's prepare takes it in seconds (tools/assets-pull.sh local, assets.repair_cmd in deploy/ops.json) and builds nothing
# (#836: the build runs on a Mac with room, felix only takes and switches). The set goes whole or not at all: unpacked in a staging dir beside the sets, renamed
# into place with its `.whole` marker already in it; a set felix holds whole is left alone. This Mac being felix, nothing is shipped.
# The archive is made in full first: in `tar | ssh` a file tar could not read would still arrive as a whole set (#1089).
# Exit: 0 shipped, held already, or this Mac is the target | 1 the set is not whole / not archived / not transferred | 64 usage | 69 felix does not answer ssh.
set -u
here=$(cd "$(dirname "$0")/../tools" && pwd)  # (tools/felix-lib.sh's own name for tools/)
entry=${1:-}
[ -d "$entry" ] || { echo "usage: sh deploy/ship-set.sh <kept set dir>" >&2; exit 64; }
entry=$(cd "$entry" && pwd)
name=$(basename "$entry")
tool=ship-set
. "$here/felix-lib.sh"
say() { echo "ship-set: $*" >&2; }
[ -f "$entry/.whole" ] || { say "$entry has no .whole marker: not a finished set"; exit 1; }
host=${target#*@}
if ifconfig 2>/dev/null | grep -qF "inet $host "; then say "this Mac is $target_name: nothing to ship"; exit 0; fi
# one remote prologue for both calls: the felix side's store (its own SP2_PRODUCT_CACHE or ~/.cache/sp2-products), $store/sets
where='store=${SP2_PRODUCT_CACHE:-$HOME/.cache/sp2-products}/sets'
ssh_ "$target" "$where; [ -f \"\$store/$name/.whole\" ]" </dev/null >/dev/null 2>&1; rc=$?
[ "$rc" -ne 0 ] || { say "$target_name holds the set $name already"; exit 0; }
[ "$rc" -ne 255 ] || { say "$target_name does not answer ssh"; exit 69; }
archive=$(mktemp "${TMPDIR:-/tmp}/sp2-ship-set.XXXXXX") || { say "no temp file for the archive"; exit 1; }
trap 'rm -f "$archive"' EXIT
tar -C "$entry" -cf "$archive" . || { say "could not archive all of $entry: nothing shipped"; exit 1; }
ssh_ "$target" "set -e; $where; mkdir -p \"\$store\"; in=\$(mktemp -d \"\$store/.in.XXXXXX\"); trap 'rm -rf \"\$in\"' EXIT
  tar -C \"\$in\" -xf -; [ -f \"\$in/.whole\" ]
  [ -f \"\$store/$name/.whole\" ] || { rm -rf \"\$store/$name\"; mv \"\$in\" \"\$store/$name\"; touch \"\$store/$name\"; }" <"$archive" || { say "the transfer to $target_name failed (nothing is placed unless it finished)"; exit 1; }
say "shipped the set $name to $target_name"
