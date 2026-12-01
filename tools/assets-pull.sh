#!/bin/sh
# sh tools/assets-pull.sh [--dry] <felix|oscar>: makes this checkout's built assets (web/assets, cad/out; gitignored products) fresh by taking
# the other Mac's main-checkout copies, when the local ones are stale or missing and the other Mac's are fresh for THIS checkout's code.
# Judged in two steps, cheapest first. The local state and the peer's copy are judged by the leaf judge (source.assetsfresh: the motion space,
# the build's input hashes, the delivery; it reads four small files, so a stale copy costs seconds). Only a copy the leaf judge accepts is
# fetched whole (cad/out too) and judged by the pair check (host.tools.assetspair: rig.json and stewart.xml close together). The whole copy
# is unpacked into a staging dir under design/out/ and renamed into place (the same volume). Before the swap the local copy is judged again
# (a build or another run may have made it fresh meanwhile: kept), and no swap happens while a job of the lane on this Mac runs in this
# checkout (it may read the products across the two renames). A move that fails puts back what this run moved and exits 1.
# --dry judges the copy and swaps nothing. tools/run.sh runs this before it places a job, because a job on either Mac ships or reads these
# products.
# Output: one verdict line on stdout when there is something to say (none when the local assets are fresh already); the judges' refusals
# on stderr. Exit: 0 fresh here now, or absent here with no fresh copy there (nothing to protect); 1 stale here and the other Mac's copy not
# fresh for this checkout, or a lane job of this checkout running, or a move failed; 69 stale here and the other Mac not answering ssh in 4 s.
# SP2_ASSETS_JUDGE overrides both judges' command (tests).
#   sh tools/assets-pull.sh felix          # the usual call (tools/run.sh)
#   sh tools/assets-pull.sh --dry oscar
set -u
here=$(cd "$(dirname "$0")" && pwd)
dry=
[ "${1:-}" != --dry ] || { dry=1; shift; }
case ${1:-} in felix | oscar) peer=$1 ;; *) echo "usage: sh tools/assets-pull.sh [--dry] <felix|oscar>" >&2; exit 2 ;; esac
top=$(git rev-parse --show-toplevel 2>/dev/null) || { echo "assets-pull: not a git checkout" >&2; exit 2; }
top=$(cd "$top" && pwd -P)  # the real path: lsof reports cwds that way
tool=assets-pull
SP2_REMOTE=$peer  # tools/felix-lib.sh's target: the other Mac (its host table and ssh_)
. "$here/felix-lib.sh"
ssh_timeout=4
. "$here/plat.sh"  # lane-mem.sh's facts (plat_procsnap, plat_pstart, ...), as tools/lane.sh sources them
dir=${SP2_LANE_DIR:-/tmp/sp2-lane-gb}
. "$here/lane-mem.sh"  # live_jobs: this Mac's lane's running jobs (dead and recycled pids dropped)

judge() {  # judge <dir> <leaf|pair>: 0 fresh, 1 stale (refusals on stderr), 2 the judge crashed (traceback on stderr); run from this checkout
  if [ -n "${SP2_ASSETS_JUDGE:-}" ]; then j=$SP2_ASSETS_JUDGE
  elif [ "$2" = leaf ]; then j="uv run python -m source.assetsfresh"
  else j="uv run python -m host.tools.assetspair"; fi
  (cd "$top" && $j "$1" >/dev/null)
}

busy_here() {  # 0 when a job the lane runs on this Mac has a process (its lane.sh and every descendant) working in this checkout
  _roots=$(live_jobs | awk '{ print $1 }')
  [ -n "$_roots" ] || return 1
  _pids=$(plat_procsnap | awk -v roots="$_roots" '
    { kid[$2] = kid[$2] " " $1 }
    END { n = split(roots, q, " "); for (i = 1; i <= n; i++) { print q[i]; m = split(kid[q[i]], c, " "); for (j = 1; j <= m; j++) q[++n] = c[j] } }' | paste -sd, -)
  [ -n "$_pids" ] || return 1
  lsof -a -d cwd -Fn -p "$_pids" 2>/dev/null | sed -n 's/^n//p' | awk -v t="$top" '$0 == t || index($0, t "/") == 1 { f = 1 } END { exit !f }'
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

# judged again just before the swap: a copy that became fresh meanwhile (a build, another run's pull) is kept, whatever its state was
if [ -d "$top/web/assets" ] && judge "$top/web/assets" leaf; then echo "assets: fresh here (another run pulled or built them first)"; exit 0; fi
# two renames are not atomic together, and a job of this checkout may read both: none runs now, or nothing is taken
if busy_here; then fail 1 "a lane job of this checkout is running: nothing taken"; fi
if [ -n "$dry" ]; then echo "assets: $word; $peer's copy is fresh for this checkout (a run would pull it)"; exit 0; fi

# unswap <dirs>: puts back what this run moved into place, in order; the replaced copies return from the staging dir
unswap() {
  for _u in $1; do
    _name=$(echo "$_u" | tr / -)
    mv "$top/$_u" "$stage/new-$_name" || echo "assets: could not take $top/$_u back out; the copy this run placed is in $stage" >&2
    [ ! -e "$stage/old-$_name" ] || mv "$stage/old-$_name" "$top/$_u" || echo "assets: could not put $top/$_u back; its old copy is in $stage" >&2
  done
}
# swap: each directory's replaced copy moves into the staging dir (deleted with it on exit); a move that fails undoes this run's moves
swap() {
  _moved=
  for d in web/assets cad/out; do
    [ -e "$stage/$d" ] || continue
    _old="$stage/old-$(echo "$d" | tr / -)"
    if ! { mkdir -p "$top/${d%/*}" && { [ ! -e "$top/$d" ] || mv "$top/$d" "$_old"; } && mv "$stage/$d" "$top/$d"; }; then
      [ -e "$_old" ] && [ ! -e "$top/$d" ] && mv "$_old" "$top/$d"  # the replaced copy was moved out and the new one did not come in: back it is
      _failed=$d  # unswap's loop is its own; the message names the directory that did not move
      unswap "$_moved"
      echo "assets: $word; could not move $_failed into place ($top/$_failed): the local copies are as they were"
      exit 1
    fi
    _moved="$_moved $d"
  done
}
swap
echo "assets: pulled $peer's web/assets and cad/out (fresh for this checkout)"
