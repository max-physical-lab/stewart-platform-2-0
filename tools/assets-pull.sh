#!/bin/sh
# sh tools/assets-pull.sh [--dry] <felix|oscar>: makes this checkout's built assets (web/assets, cad/out; gitignored products) fresh by taking
# the other Mac's main-checkout copies, when the local ones are stale or missing and the other Mac's are fresh for THIS checkout's code.
# Judged in two steps, cheapest first. The local state and the peer's copy are judged by the leaf judge (source.assetsfresh: the motion space,
# the build's input hashes, the delivery; it reads four small files, so a stale copy costs seconds). Only a copy the leaf judge accepts is
# fetched whole (cad/out too) and judged by the pair check (host.tools.assetspair: rig.json and stewart.xml close together). The whole copy
# is unpacked into a staging dir under design/out/ and renamed into place (the same volume), so a stale or half-fetched copy never replaces
# what is here, and a fresh local copy is never overwritten (judged again just before the swap). --dry judges the copy and swaps nothing.
# tools/run.sh runs this before it places a job, because a job on either Mac ships or reads these products.
# Output: one verdict line on stdout when there is something to say (none when the local assets are fresh already); the judges' refusals
# on stderr. Exit: 0 fresh here now, or absent here with no fresh copy there (nothing to protect); 1 stale here and the other Mac's copy not
# fresh for this checkout; 69 stale here and the other Mac not answering ssh in 4 s. SP2_ASSETS_JUDGE overrides both judges' command (tests).
#   sh tools/assets-pull.sh felix          # the usual call (tools/run.sh)
#   sh tools/assets-pull.sh --dry oscar
set -u
here=$(cd "$(dirname "$0")" && pwd)
dry=
[ "${1:-}" != --dry ] || { dry=1; shift; }
case ${1:-} in felix | oscar) peer=$1 ;; *) echo "usage: sh tools/assets-pull.sh [--dry] <felix|oscar>" >&2; exit 2 ;; esac
top=$(git rev-parse --show-toplevel 2>/dev/null) || { echo "assets-pull: not a git checkout" >&2; exit 2; }
tool=assets-pull
SP2_REMOTE=$peer  # tools/felix-lib.sh's target: the other Mac (its host table and ssh_)
. "$here/felix-lib.sh"
ssh_timeout=4

judge() {  # judge <dir> <leaf|pair>: 0 fresh, 1 stale (refusals on stderr), 2 the judge crashed (traceback on stderr); run from this checkout
  if [ -n "${SP2_ASSETS_JUDGE:-}" ]; then j=$SP2_ASSETS_JUDGE
  elif [ "$2" = leaf ]; then j="uv run python -m source.assetsfresh"
  else j="uv run python -m host.tools.assetspair"; fi
  (cd "$top" && $j "$1" >/dev/null)
}

# local state: absent (no web/assets), fresh (done), or stale (a judge that crashed cannot say the assets are fresh)
if [ -d "$top/web/assets" ]; then
  judge "$top/web/assets" leaf && exit 0
  state=stale; word="stale here"
else
  state=absent; word="none here"
fi

# fail <exit status> <text>: the verdict line and the exit. Absent here is neutral: nothing is protected by refusing, so exit 0.
fail() {
  echo "assets: $word; $2"
  [ "$state" = absent ] && exit 0
  exit "$1"
}

stage=$(mkdir -p "$top/design/out" && mktemp -d "$top/design/out/.assets-pull.XXXXXX") || fail 1 "no staging dir under design/out"
trap 'rm -rf "$stage"' EXIT

ssh_ "$target" true </dev/null >/dev/null 2>&1 || fail 69 "$peer not answering ssh (kept as it is)"
# step 1: the four files the leaf judge reads (a missing one is left out: the judge then refuses the copy)
ssh_ "$target" "cd ~/$repo && [ -d web/assets ] && tar -cf - \$(for f in web/assets/stewart.xml web/assets/motion_space.json web/assets/provenance.json web/assets/delivery.json; do [ -e \"\$f\" ] && echo \"\$f\"; done)" \
  </dev/null >"$stage/pull.tar" 2>/dev/null || fail 1 "$peer has no built assets to copy"
tar -C "$stage" -xf "$stage/pull.tar" && rm -f "$stage/pull.tar" || fail 1 "$peer's copy did not unpack"
judge "$stage/web/assets" leaf || fail 1 "$peer's copy is not fresh for this checkout (refusals above)"
# step 2: the whole copy (web/assets, and cad/out when felix has one), then the pair check
ssh_ "$target" "cd ~/$repo && [ -d web/assets ] && tar -cf - web/assets \$( [ -d cad/out ] && echo cad/out )" </dev/null >"$stage/pull.tar" 2>/dev/null \
  || fail 1 "$peer has no built assets to copy"
tar -C "$stage" -xf "$stage/pull.tar" && rm -f "$stage/pull.tar" || fail 1 "$peer's copy did not unpack"
judge "$stage/web/assets" pair || fail 1 "$peer's copy is not fresh for this checkout (pair check, refusals above)"

if [ -n "$dry" ]; then echo "assets: $word; $peer's copy is fresh for this checkout (a run would pull it)"; exit 0; fi
# judged again just before the swap: a fresh local copy (another run's pull, a build) is kept
if [ "$state" = stale ] && judge "$top/web/assets" leaf; then echo "assets: fresh here (another run pulled or built them first)"; exit 0; fi
for d in web/assets cad/out; do  # renames on one volume; the replaced copy goes to the staging dir and is deleted with it
  [ -e "$stage/$d" ] || continue
  mkdir -p "$top/$(dirname "$d")"
  [ ! -e "$top/$d" ] || mv "$top/$d" "$stage/old-$(echo "$d" | tr / -)"
  mv "$stage/$d" "$top/$d"
done
echo "assets: pulled $peer's web/assets and cad/out (fresh for this checkout)"
