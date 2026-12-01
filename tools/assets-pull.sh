#!/bin/sh
# sh tools/assets-pull.sh [--dry] <felix|oscar>: makes this checkout's built assets (web/assets, cad/out; gitignored products) fresh by taking
# the other Mac's main-checkout copies, when the local ones are stale or missing and the other Mac's are fresh for THIS checkout's code.
# Judged in two steps, cheapest first. The local state and the peer's copy are judged by the leaf judge (source.assetsfresh: the motion space,
# the build's input hashes, the delivery; it reads four small files, so a stale copy costs seconds). Only a copy the leaf judge accepts is
# fetched whole (cad/out too) and judged by the pair check (host.tools.assetspair: rig.json and stewart.xml close together). The whole copy
# is unpacked into a staging dir under design/out/ and renamed into place (the same volume). Before the swap the local copy is judged again
# (a build or another run may have made it fresh meanwhile: kept), and no swap happens while a job of the lane on this Mac runs in this
# checkout (it may read the products across the two renames). A move that fails puts back what this run moved and exits 1 (a move that
# reports failure after it placed its copy takes that copy back out first); a rollback move that fails keeps the staging dir, which then
# holds the copies (named in the message).
# A local copy that is fresh is left alone with no lock taken. A stale one is pulled under the lock (design/out/.assets-pull.lock, one per
# checkout): a second pull waits up to SP2_ASSETS_PULL_WAIT_S seconds (default 600), then judges what the first one left (the judging runs
# again under the lock).
# When felix has no cad/out, the local cad/out is taken out with the swap (it was never judged for this checkout), so the tree equals felix's.
# It is kept at design/out/cad-out.replaced (an older one there is replaced), and the verdict names that path.
# --dry runs the same judgments and prints the verdict a real run would give; it swaps nothing. tools/run.sh runs this before it places a
# job, because a job on either Mac ships or reads these products.
# Output: one verdict line on stdout when there is something to say (none when the local assets are fresh already); the judges' refusals
# on stderr.
# Exit:
#   0   fresh here now; or absent here with no fresh copy there (nothing to protect)
#   1   stale here and the other Mac's copy is not fresh for this checkout (or it has no built assets, or its copy did not transfer or unpack),
#       or a move failed, or the lock could not be taken (lockf failed for a reason other than busy: its message is printed, no wait)
#   2   usage
#   69  stale here and the other Mac not answering ssh in 4 s (kept as it is)
#   74  the lock is still held by another pull after the wait: nothing is judged or taken, and the other Mac's copy is not judged either
#       (tools/run.sh refuses the job with this status, here and on a dry run)
#   75  busy: the other Mac's copy is fresh for this checkout, but a lane job of this checkout runs here, so nothing is taken (tools/run.sh
#       refuses the job, or places it on the other Mac)
# SP2_ASSETS_JUDGE overrides both judges' command (tests); SP2_ASSETS_PULL_WAIT_S overrides the lock wait (tests).
#   sh tools/assets-pull.sh felix          # the usual call (tools/run.sh)
#   sh tools/assets-pull.sh --dry oscar
set -u
here=$(cd "$(dirname "$0")" && pwd)
dry=
[ "${1:-}" != --dry ] || { dry=1; shift; }
case ${1:-} in felix | oscar) peer=$1 ;; *) echo "usage: sh tools/assets-pull.sh [--dry] <felix|oscar>" >&2; exit 2 ;; esac
set -- ${dry:+--dry} "$peer"  # the arguments as the lock's child is run with them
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

busy_here() {  # 0 when a job the lane runs on this Mac has a process (its lane.sh and every descendant) working in this checkout. Fails closed:
  # a process table that cannot be read counts as busy, whichever of the two reads fails: this one (ps fails: its empty output, since the
  # pipe's status is awk's), and live_jobs' (its own status 2), as does a scan whose lsof or cwd read comes back empty: the swap waits
  # rather than running under a job
  _snap=$(plat_procsnap)
  [ -n "$_snap" ] || return 0
  _jobs=$(live_jobs) || return 0
  [ -n "$_jobs" ] || return 1
  _roots=$(printf '%s\n' "$_jobs" | awk '{ printf "%s ", $1 }')
  _pids=$(printf '%s\n' "$_snap" | awk -v roots="$_roots" '
    { kid[$2] = kid[$2] " " $1 }
    END { n = split(roots, q, " "); for (i = 1; i <= n; i++) { print q[i]; m = split(kid[q[i]], c, " "); for (j = 1; j <= m; j++) q[++n] = c[j] } }' | paste -sd, -)
  [ -n "$_pids" ] || return 0
  _cwds=$(lsof -a -d cwd -Fn -p "$_pids" 2>/dev/null | sed -n 's/^n//p')
  [ -n "$_cwds" ] || return 0
  _hit=$(printf '%s\n' "$_cwds" | awk -v t="$top" '$0 == t || index($0, t "/") == 1 { f = 1 } END { print f ? "busy" : "free" }')
  [ "$_hit" = free ] && return 1
  return 0
}

# local state: absent (no web/assets), fresh (done, no lock), or stale (a judge that crashed cannot say the assets are fresh). The lock's child
# (SP2_ASSETS_PULL_LOCKED) is started only for a copy judged stale: a fresh one now was made fresh meanwhile, and that is said.
if [ -d "$top/web/assets" ]; then
  if judge "$top/web/assets" leaf; then
    [ -z "${SP2_ASSETS_PULL_LOCKED:-}" ] || echo "assets: fresh here (another run pulled or built them first)"
    exit 0
  fi
  state=stale; word="stale here"
else
  state=absent; word="none here"
fi

# the lock: taken only now, for a pull that has to fetch and swap. lockf -t 0 first; when another pull holds it, say so and wait up to 10 min.
# The child that runs under the lock is this script again (SP2_ASSETS_PULL_LOCKED set): it judges the local copy once more, under the lock.
# lockf's own status 75 (lock busy) and the pull's 75 (busy) are the same number, so the marker, which the child touches once it holds the
# lock, says which one it was.
if [ -z "${SP2_ASSETS_PULL_LOCKED:-}" ]; then
  mkdir -p "$top/design/out" || { echo "assets-pull: cannot create $top/design/out" >&2; exit 1; }
  lk="$top/design/out/.assets-pull.lock"
  mark=$(mktemp -u "${TMPDIR:-/tmp}/sp2-assets-pull.XXXXXX")
  wait_s=${SP2_ASSETS_PULL_WAIT_S:-600}
  rm -f "$mark"
  SP2_ASSETS_PULL_LOCKED=1 lockf -k -s -t 0 "$lk" sh -c ': >"$1"; shift; exec "$@"' sh "$mark" sh "$0" "$@"; rc=$?
  if [ ! -e "$mark" ]; then
    # lockf's status 75 is busy (-s keeps lockf quiet about busy only; its other messages print); any other failure is a lock error: no wait
    [ "$rc" -eq 75 ] || { echo "assets: cannot take the lock $lk (lockf status $rc)" >&2; exit 1; }
    echo "assets: another pull of this checkout is running: waiting (up to $wait_s s)" >&2
    SP2_ASSETS_PULL_LOCKED=1 lockf -k -s -t "$wait_s" "$lk" sh -c ': >"$1"; shift; exec "$@"' sh "$mark" sh "$0" "$@"; rc=$?
    if [ ! -e "$mark" ]; then
      [ "$rc" -eq 75 ] || { echo "assets: cannot take the lock $lk (lockf status $rc)" >&2; exit 1; }
      echo "assets: no lock on $lk after $wait_s s: another pull still holds it; the other Mac's copy was not judged" >&2
      exit 74
    fi
  fi
  rm -f "$mark"
  exit $rc
fi

# fail <exit status> <text>: the verdict line and the exit. Absent here is neutral: nothing is protected by refusing, so exit 0.
fail() {
  echo "assets: $word; $2"
  [ "$state" = absent ] && exit 0
  exit "$1"
}

stage=$(mkdir -p "$top/design/out" && mktemp -d "$top/design/out/.assets-pull.XXXXXX") || fail 1 "no staging dir under design/out"
keep=  # set when a rollback move failed: the staging dir then holds copies and is kept
trap '[ -n "$keep" ] || rm -rf "$stage"' EXIT

ssh_ "$target" true </dev/null >/dev/null 2>&1 || fail 69 "$peer not answering ssh (kept as it is)"

# peer_tar <paths>: the peer's tar of <paths> (in its checkout) into the staging dir's pull.tar. Status 0; 3 when the peer has no built assets
# or none of <paths> is there (checked on its side, so a transfer that dies midway is not mistaken for that); otherwise the ssh or tar status
peer_tar() {
  ssh_ "$target" "cd ~/$repo && { [ -d web/assets ] || exit 3; set -- $1; [ \$# -gt 0 ] || exit 3; tar -cf - \"\$@\"; }" </dev/null >"$stage/pull.tar" 2>/dev/null
}
# fetch <paths>: the peer's copy unpacked into the staging dir; fail (exit) when it cannot be had
fetch() {
  peer_tar "$1"; _rc=$?
  case $_rc in
    0) ;;
    3) fail 1 "$peer has no built assets to copy" ;;
    *) fail 1 "$peer's copy did not transfer (ssh or tar status $_rc)" ;;
  esac
  tar -C "$stage" -xf "$stage/pull.tar" && rm -f "$stage/pull.tar" || fail 1 "$peer's copy did not unpack"
}
# step 1: the four files the leaf judge reads (a missing one is left out: the judge then refuses the copy)
fetch '$(for f in web/assets/stewart.xml web/assets/motion_space.json web/assets/provenance.json web/assets/delivery.json; do [ -e "$f" ] && echo "$f"; done)'
judge "$stage/web/assets" leaf || fail 1 "$peer's copy is not fresh for this checkout (refusals above)"
# step 2: the whole copy (web/assets, and cad/out when felix has one), then the pair check
fetch 'web/assets $( [ -d cad/out ] && echo cad/out )'
judge "$stage/web/assets" pair || fail 1 "$peer's copy is not fresh for this checkout (pair check, refusals above)"

# judged again just before the swap: a copy that became fresh meanwhile (a build, another run's pull) is kept, whatever its state was
if [ -d "$top/web/assets" ] && judge "$top/web/assets" leaf; then echo "assets: fresh here (another run pulled or built them first)"; exit 0; fi
# two renames are not atomic together, and a job of this checkout may read both: none runs now, or nothing is taken
if busy_here; then echo "assets: $word; $peer's copy is fresh for this checkout, but a lane job of this checkout is running: nothing taken"; exit 75; fi
if [ -n "$dry" ]; then echo "assets: $word; $peer's copy is fresh for this checkout (a run would pull it)"; exit 0; fi

# restore <dir>: the replaced copy of <dir> goes back to its place, only when that place is empty (a copy never nests in another). When it
# cannot go back, it stays in the staging dir, which is then kept, and the message says where each copy is
restore() {
  _name=$(echo "$1" | tr / -)
  [ -e "$stage/old-$_name" ] || return 0
  if [ -e "$top/$1" ]; then
    echo "assets: $top/$1 is in place; its replaced copy is in $stage/old-$_name and the copy placed by this run in $stage/new-$_name (if moved there)" >&2
    keep=1; return 1
  fi
  mv "$stage/old-$_name" "$top/$1" || {
    echo "assets: could not put $top/$1 back; its replaced copy is in $stage/old-$_name" >&2
    keep=1; return 1
  }
}
# undo: this run's moves, in reverse. Each copy it placed goes to the staging dir (new-*), then the replaced copy returns (restore); each local
# copy it took out returns (restore)
undo() {
  for _u in $_placed; do
    _name=$(echo "$_u" | tr / -)
    if ! mv "$top/$_u" "$stage/new-$_name"; then
      echo "assets: could not take $top/$_u back out: the copy this run placed is still there, its replaced copy is in $stage/old-$_name" >&2
      keep=1; continue
    fi
    restore "$_u"
  done
  for _u in $_taken; do restore "$_u"; done
}
# swap_failed <dir> <what>: the failed move's own replaced copy goes back, then undo; the verdict says what failed and whether the copies are kept
swap_failed() {
  restore "$1"
  undo
  if [ -n "$keep" ]; then
    echo "assets: $word; $2; a rollback move failed, so copies are kept in $stage (see the lines above)"
  else
    echo "assets: $word; $2: the local copies are as they were"
  fi
  exit 1
}
# swap: each directory's replaced copy moves into the staging dir (deleted with it on exit). A directory felix has none of is taken out
# (cad/out only: web/assets is always fetched). A move that fails undoes this run's moves.
swap() {
  _placed= _taken=
  for d in web/assets cad/out; do
    _old="$stage/old-$(echo "$d" | tr / -)"
    if [ -e "$stage/$d" ]; then
      if ! { mkdir -p "$top/${d%/*}" && { [ ! -e "$top/$d" ] || mv "$top/$d" "$_old"; } && mv "$stage/$d" "$top/$d"; }; then
        # a move that reports failure may have placed the copy already (its staged copy is gone and the placed one is there): that copy goes
        # back out to the staging dir first, so the replaced copy can return, and the rest is undone as for any other failed move
        [ -e "$stage/$d" ] || [ ! -e "$top/$d" ] || mv "$top/$d" "$stage/new-$(echo "$d" | tr / -)"
        swap_failed "$d" "could not move $d into place ($top/$d)"
      fi
      _placed="$_placed $d"
    elif [ -e "$top/$d" ]; then
      mv "$top/$d" "$_old" || swap_failed "$d" "could not take $top/$d out ($peer has no $d)"
      _taken="$_taken $d"
    fi
  done
}
swap
case " $_placed " in
  *" cad/out "*) _what="web/assets and cad/out" ;;
  *) _what=web/assets ;;
esac
# the local cad/out that felix does not have is kept at design/out/cad-out.replaced (an older one there is replaced): the staging dir is
# deleted on exit, so it cannot stay there
_kept=$top/design/out/cad-out.replaced
if [ -n "$_taken" ] && ! { rm -rf "$_kept" && mv "$stage/old-cad-out" "$_kept"; }; then
  keep=1
  echo "assets: pulled $peer's $_what (fresh for this checkout); the local cad/out could not be kept at $_kept: it is in $stage/old-cad-out (kept)"
  exit 1
fi
echo "assets: pulled $peer's $_what (fresh for this checkout)${_taken:+; cad/out taken out here ($peer has none), kept at $_kept}"
