#!/bin/sh
# sh tools/assets-pull.sh [--dry] [--repairable] <local|felix|oscar>: makes this checkout's built assets (web/assets, cad/out; gitignored products) fresh by taking
# the other Mac's main-checkout copy or, when that is behind, one of its newest deployed builds (~/deploy/sp2-<sha12>), when the local ones are
# stale or missing and that copy is fresh for THIS checkout's code (a fresh worktree gets fresh products this way, not by an hour's rebuild: #451).
# Judged in two steps, cheapest first. The local state and the peer's copy are judged by the leaf judge (source.assetsfresh: the motion space,
# the build's input hashes, the delivery; it reads four small files, so a stale copy costs seconds). Only a copy the leaf judge accepts is
# fetched whole (cad/out too) and judged by the pair check (host.tools.assetspair: rig JSON and stewart XML close together). The whole copy
# is unpacked into a staging dir under design/out/ and renamed into place (the same volume).
# What is taken from the other Mac is downloaded once per Mac and kept by the contents of the source (~/.cache/sp2-assets-pulled/<hash of every file>,
# SP2_ASSETS_PULL_CACHE): every checkout that wants the same copy waits for the one download and copies it, gzipped on the wire (12-13: five pulls of
# one copy ran at once for 15 min; alone it is 138 MB and 60 s, gzipped 60 MB). The judges still run every time, on this checkout's code. Before the swap the local copy is judged again
# (a build or another run may have made it fresh meanwhile: kept), and no swap happens while a job of the lane on this Mac runs in this
# checkout (it may read the products across the two renames). A move that fails puts back what this run moved and exits 71 (a move that
# reports failure after it placed its copy takes that copy back out first); a rollback move that fails keeps the staging dir, which then
# holds the copies (named in the message).
# `local` looks on this Mac only, with no ssh: the kept sets of products (source/publish.py, ~/.cache/sp2-products/sets), this clone's
# other checkouts, and deployed builds. A source the judge gives no verdict on is said at once with
# its traceback and passed over (it may be being built); when no source got a verdict at all, the judge is what is broken: exit 73, never
# "stale" (#827). What each judge refused is printed when no source is taken.
# A local copy that is fresh is left alone with no lock taken. A stale one is pulled under the lock (design/out/.assets-pull.lock, one per
# checkout): a second pull waits up to SP2_ASSETS_PULL_WAIT_S seconds (default 600), then judges what the first one left (the judging runs
# again under the lock). A search that found nothing is remembered for 10 minutes (design/out/.assets-pull.none-<peer>): while this checkout
# and the sources' leaf files are what they were, the next pull says so without judging them again.
# When felix has no cad/out, the local cad/out is taken out with the swap (it was never judged for this checkout), so the tree equals felix's.
# It is kept at design/out/cad-out.replaced; an older kept copy there is moved aside to design/out/cad-out.replaced.<UTC stamp> (never
# deleted), and the verdict names both paths.
# --dry runs the same judgments and prints the verdict a real run would give; it swaps nothing. tools/run.sh runs this before it places a
# job, because a job on either Mac ships or reads these products.
# --repairable (deploy/build-assets.sh, #915) also takes, and also leaves alone here, a copy `source.assetsfresh --repair` has a remedy for
# (a stale delivery table or ball lag, the collision stamp): that repair takes minutes where a build takes an hour. Read "fresh" below so.
# Output: one verdict line on stdout when there is something to say (none when the local assets are fresh already); the judges' refusals
# and the lock's errors on stderr.
# Exit:
#   0   fresh here now; or absent here with no fresh copy there (nothing to protect); or the pull landed (a local cad/out that could not be kept
#       after the swap is named in a WARNING and kept in the staging dir: the exit says what landed)
#   1   stale here and the other Mac's copy is not fresh for this checkout (or it has no built assets)
#   71  the other Mac's copy is fresh, but a move into place failed: undone (the local copies are as they were), or, when a rollback move
#       failed too, kept in the staging dir the message names (tools/run.sh places the job on the other Mac, or refuses it)
#   2   usage
#   69  stale here and the other Mac not answering ssh in 4 s (kept as it is)
#   73  the other Mac's copy was NOT judged, for a reason before or outside the judging: the lock could not be taken for a reason other than
#       busy (lockf's message is printed, no wait); the lock marker could not be created in $TMPDIR; SP2_ASSETS_PULL_WAIT_S is not a
#       non-negative integer (checked first, so a bad value is refused even when the local copy is fresh); design/out or the staging dir could
#       not be made; the copy did not transfer or unpack; the judge gave no verdict on it (it crashed, or uv is not on PATH: the judge runs with
#       uv run). tools/run.sh refuses the job with this status, here and on a dry run
#   74  the lock is still held by another pull after the wait: nothing is judged or taken, and the other Mac's copy is not judged either
#       (tools/run.sh refuses the job with this status, here and on a dry run)
#   75  busy: the other Mac's copy is fresh for this checkout, but a lane job of this checkout runs here, so nothing is taken (tools/run.sh
#       refuses the job, or places it on the other Mac)
# SP2_ASSETS_JUDGE overrides both judges' command (tests); SP2_ASSETS_PULL_WAIT_S overrides the lock wait (tests).
#   sh tools/assets-pull.sh felix          # the usual call (tools/run.sh)
#   sh tools/assets-pull.sh --dry oscar
set -u
here=$(cd "$(dirname "$0")" && pwd)
dry= repairable= fetching=
# --fetch <peer> <src> <leaf|whole> <dir> <listing>: this script as the download lock's child (fetch, below), not for callers
[ "${1:-}" != --fetch ] || { fetching=1; shift; f_src=$2 f_part=$3 f_dir=$4 f_list=$5; }
[ "${1:-}" != --dry ] || { dry=1; shift; }
[ "${1:-}" != --repairable ] || { repairable=--repairable; shift; }
case ${1:-} in local | felix | oscar) peer=$1 ;; *) echo "usage: sh tools/assets-pull.sh [--dry] [--repairable] <local|felix|oscar>" >&2; exit 2 ;; esac
# the lock's wait, checked first: a bad value is refused whatever the local state (an empty value is the default)
wait_s=${SP2_ASSETS_PULL_WAIT_S:-600}
case $wait_s in *[!0-9]*) echo "assets: SP2_ASSETS_PULL_WAIT_S must be a non-negative integer (seconds), not '$wait_s'; $peer's copy was not judged" >&2; exit 73 ;; esac
set -- ${dry:+--dry} $repairable "$peer"  # the arguments as the lock's child is run with them
top=$(git rev-parse --show-toplevel 2>/dev/null) || { echo "assets-pull: not a git checkout" >&2; exit 2; }
top=$(cd "$top" && pwd -P)  # the real path: lsof reports cwds that way
tool=assets-pull
[ "$peer" = local ] || SP2_REMOTE=$peer  # tools/felix-lib.sh's target: the other Mac (its host table and ssh_)
. "$here/felix-lib.sh"
th= z=z  # tar follows links: a checkout whose web/assets is a link to another's is copied, never linked. Gzip only for the wire
if [ "$peer" = local ]; then
  ssh_() { sh -c "$2"; }  # the same commands, here
  target=local th=h z=
fi
ssh_timeout=4
. "$here/plat.sh"
lockf_cmd=$(plat_lockf_cmd "$here")  # the lockf command word for this platform (the lock below)

# the two parts of a source's copy, as the peer's shell expands them. leaf: the files the leaf judge reads from the copy (its motion space, the
# provenance and delivery terms (servo, stewart, rig) and the motion space's signature inputs (rig, catalog, joint limits, the collision key), the
# collision stamp (collision.npz and the model glb it is the stamp of, #467), and the ball lag the delivery judge reads (#293)); a missing one is
# left out: the judge then refuses the copy. whole: web/assets, and cad/out when the source has one
LEAF='$(for f in stewart.xml motion_space.json provenance.json delivery.json ball_lag.json rig.json catalog.json joint_limits.json servo.json collision.npz model.glb model_display.glb; do [ -e "web/assets/$f" ] && echo "web/assets/$f"; done)'
WHOLE='web/assets $( [ -d cad/out ] && echo cad/out )'
# download <src> <leaf|whole> <dir>: that part of the peer's copy unpacked into <dir>. Status 0; 3 when <src> has no built assets or none of the
# part is there (checked on its side, so a transfer that dies midway is not mistaken for that), or <src> is gone (a run's temporary worktree, removed
# after it was listed); 4 did not unpack; otherwise the ssh or tar status
download() {
  case $2 in leaf) _part=$LEAF ;; *) _part=$WHOLE ;; esac
  ssh_ "$target" "cd $1 2>/dev/null || exit 3; [ -d web/assets ] || exit 3; set -- $_part; [ \$# -gt 0 ] || exit 3; tar -c${z}${th}f - \"\$@\" || { rc=\$?; [ -d web/assets ] || exit 3; exit \$rc; }" </dev/null >"$3/pull.tar" || return  # (ssh's own words reach the job's output: two 255s in one evening could not be told apart)
  tar -C "$3" -xf "$3/pull.tar" && rm -f "$3/pull.tar" || return 4
}
if [ -n "$fetching" ]; then  # one download on this Mac, at <dir> whole or not at all; a waiter finds it there
  [ ! -d "$f_dir" ] || exit 0
  in=$(mktemp -d "$f_dir.in.XXXXXX") || exit 1
  trap 'rm -rf "$in"' EXIT
  download "$f_src" "$f_part" "$in" || exit
  # what arrived is what was listed: a source rebuilt meanwhile is not kept under the old contents' name (status 5)
  if (cd "$in" && find web cad -type f -exec cksum {} + 2>/dev/null) | grep -qvxF -f "$f_list"; then exit 5; fi
  mv "$in" "$f_dir"
  exit
fi

judge() {  # judge <dir> <leaf|pair>: 0 fresh, 1 stale (refusals on stderr), any other status: no verdict (the judge crashed, its traceback on
  # stderr; or uv is not on PATH, said on stderr, 73); run from this checkout
  if [ -n "${SP2_ASSETS_JUDGE:-}" ]; then j="$SP2_ASSETS_JUDGE $repairable"
  else
    command -v uv >/dev/null 2>&1 || { echo "assets: uv is not on PATH, so the judge cannot run" >&2; return 73; }
    if [ "$2" = leaf ]; then j="uv run python -m source.assetsfresh $repairable"
    else j="uv run python -m host.tools.assetspair $repairable"; fi
  fi
  (cd "$top" && $j "$1" >/dev/null)
}

busy_here() {  # 0 when a job this Mac's jobdesk runs works in this checkout. Fails closed: only its "free" (exit 10) lets the swap go on
  "${SP2_JOBDESK:-$HOME/.local/bin/jobdesk}" busy "$top"
  [ $? -ne 10 ]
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

# the lock: taken only now, for a pull that has to fetch and swap. lockf -t 0 first; when another pull holds it, say so and wait up to the wait.
# The child that runs under the lock is this script again (SP2_ASSETS_PULL_LOCKED set): it judges the local copy once more, under the lock.
# lockf's own status 75 (lock busy) and the pull's 75 (busy) are the same number, so the marker, which the child touches once it holds the
# lock, says which one it was. The marker's name is made (and freed again) before the lock is taken: a missing or unwritable $TMPDIR is then
# reported as such, not as a lock error.
if [ -z "${SP2_ASSETS_PULL_LOCKED:-}" ]; then
  mkdir -p "$top/design/out" || { echo "assets: cannot create $top/design/out; $peer's copy was not judged" >&2; exit 73; }
  lk="$top/design/out/.assets-pull.lock"
  mark=$(mktemp "${TMPDIR:-/tmp}/sp2-assets-pull.XXXXXX" 2>/dev/null) && rm -f "$mark" ||
    { echo "assets: cannot create the lock marker in ${TMPDIR:-/tmp}; $peer's copy was not judged" >&2; exit 73; }
  SP2_ASSETS_PULL_LOCKED=1 $lockf_cmd -k -s -t 0 "$lk" sh -c ': >"$1"; shift; exec "$@"' sh "$mark" sh "$0" "$@"; rc=$?
  if [ ! -e "$mark" ]; then
    # lockf's status 75 is busy (-s keeps lockf quiet about busy only; its other messages print); any other failure is a lock error: not busy,
    # the peer's copy is not judged, no wait
    [ "$rc" -eq 75 ] || { echo "assets: cannot take the lock $lk (lockf status $rc); $peer's copy was not judged" >&2; exit 73; }
    echo "assets: another pull of this checkout is running: waiting (up to $wait_s s)" >&2
    SP2_ASSETS_PULL_LOCKED=1 $lockf_cmd -k -s -t "$wait_s" "$lk" sh -c ': >"$1"; shift; exec "$@"' sh "$mark" sh "$0" "$@"; rc=$?
    if [ ! -e "$mark" ]; then
      [ "$rc" -eq 75 ] || { echo "assets: cannot take the lock $lk (lockf status $rc); $peer's copy was not judged" >&2; exit 73; }
      echo "assets: no lock on $lk after $wait_s s: another pull still holds it; the other Mac's copy was not judged" >&2
      exit 74
    fi
  fi
  rm -f "$mark"
  exit $rc
fi

# unjudged <clause>: the other Mac's copy was not judged (a failure of the pull's own steps, not of the copy): the verdict on stderr and exit 73,
# whatever the local state is (absent too: the copy may be fresh, and tools/run.sh refuses the job rather than run it on local products)
unjudged() {
  echo "assets: $word; $1" >&2
  exit 73
}
# fail <exit status> <text>: the verdict line and the exit. Absent here is neutral: nothing is protected by refusing, so exit 0.
fail() {
  echo "assets: $word; $2"
  [ "$state" = absent ] && exit 0
  exit "$1"
}

stage=$(mkdir -p "$top/design/out" && mktemp -d "$top/design/out/.assets-pull.XXXXXX") || unjudged "no staging dir under design/out: $peer's copy was not judged"
keep=  # set when a rollback move failed, or a copy had to be kept after the swap: the staging dir then holds copies and is kept
trap '[ -n "$keep" ] || rm -rf "$stage"' EXIT

ssh_ "$target" true </dev/null >/dev/null 2>&1 || fail 69 "$peer not answering ssh (kept as it is)"

# The peer's sources, in order: its main checkout, then its deployed builds (~/deploy/sp2-<sha12>, newest first, three at most), then its
# three newest kept sets. A deploy is a build of its sha that deploy-felix.sh judged (the services run it), so it is fresh for any checkout
# whose build terms it matches, also when the main checkout's own copy was last built for an older deploy (#451: a fresh worktree cannot
# serve from a copy one term version behind). The judge below decides per source; the first fresh one is taken.
sets='ls -dt "${SP2_PRODUCT_CACHE:-$HOME/.cache/sp2-products}"/sets/*/.whole 2>/dev/null | while IFS= read -r m; do dirname "$m"; done'
deploys='ls -dt ~/deploy/sp2-* 2>/dev/null | head -3'
if [ "$peer" = local ]; then
  # this Mac: every kept set (newest first), the clone's other checkouts, the deployed builds
  srcs="$(sh -c "$sets") $(git -C "$top" worktree list --porcelain | sed -n 's/^worktree //p' | grep -vxF "$top") $(sh -c "$deploys")"
else
  srcs="~/$repo $(ssh_ "$target" "$deploys; $sets | head -3" </dev/null 2>/dev/null)"
fi

# A search that found nothing finds nothing again until this checkout or a source changes. Every job of a checkout pulls, one at a time under the
# lock: with no fresh copy anywhere each searched all sources again (18 s for this Mac's, 35 s for felix's), and the last of a sweep of 40 waited
# 20 min while the rented machines it was for sat idle (12-13).
list=$(echo $srcs)
seen=$({ git -C "$top" rev-parse HEAD; git -C "$top" diff HEAD; ssh_ "$target" "for d in $list; do echo \$d; cksum \$d/web/assets/*.json; done 2>/dev/null" </dev/null; } | git hash-object --stdin)
memo=$top/design/out/.assets-pull.none-$peer$repairable
if [ -n "$(find "$memo" -mmin -10 2>/dev/null)" ] && [ "$(sed -n 1p "$memo")" = "$seen" ]; then
  fail 1 "$(sed -n 2p "$memo") (searched already: neither this checkout nor a source has changed)"
fi

# fetch <src> <leaf|whole>: that part of the peer's copy in the staging dir, from this Mac's kept download of these contents (key) when there is one.
# Status 0; 1 when <src> has no built assets; exit 73 when it cannot be had (a transfer or an unpack failure, or a wait for another pull's download
# that ran out: not judged). No key (`local`, or a source that cannot be listed): downloaded straight into the staging dir
fetch() {
  _rc=5
  if [ -n "$key" ]; then
    _dir=$cache/$key/$2
    mkdir -p "$cache/$key" && touch "$cache/$key" || unjudged "no cache directory $cache/$key: $peer's copy was not judged"
    $lockf_cmd -k -s -t "$wait_s" "$_dir.lock" sh "$0" --fetch "$peer" "$1" "$2" "$_dir" "$stage/listing"; _rc=$?
    [ "$_rc" -ne 0 ] || cp -R "$_dir/." "$stage/" || unjudged "the kept copy of $peer's files did not copy: it was not judged"
    [ "$_rc" -ne 75 ] || unjudged "another pull was still downloading this copy after $wait_s s: it was not judged"
  fi
  [ "$_rc" -ne 5 ] || { download "$1" "$2" "$stage"; _rc=$?; }  # (5: not kept, or the source changed under its listing: as it is now)
  case $_rc in
    0) return 0 ;;
    3) return 1 ;;
    4) unjudged "$peer's copy did not unpack: it was not judged" ;;
    *) unjudged "$peer's copy did not transfer (ssh or tar status $_rc): it was not judged" ;;
  esac
}
# peer_verdict <dir> <leaf|pair>: the judge's verdict on the peer's copy: 0 fresh; 1 stale (refusals on stderr); any other status is no verdict
# (the judge crashed, or uv is missing): the copy was not judged (exit 73), not reported as stale
peer_verdict() {
  if [ "$peer" = local ]; then  # (many sources: what each one's judge refused is kept and printed when none is taken)
    judge "$1" "$2" 2>"$stage/said"; _j=$?
    case $_j in
      0) judged=1; return 0 ;;
      1) judged=1; sed "s|^|assets: $src: |" "$stage/said" >>"$stage/refusals"; return 1 ;;
    esac
    echo "assets: $src: the $2 judge gave no verdict (status $_j):" >&2  # a crash is not a stale copy (#827)
    cat "$stage/said" >&2
    crashed=1; return 1
  fi
  judge "$1" "$2"; _j=$?
  if [ "$_j" -eq 0 ] || [ "$_j" -eq 1 ]; then return "$_j"; fi
  unjudged "$peer's copy was not judged (the $2 judge gave no verdict, status $_j; its message is above)"
}
cache=${SP2_ASSETS_PULL_CACHE:-$HOME/.cache/sp2-assets-pulled}  # one for every checkout of this Mac
# the eight newest stay (a search with no fresh source fetches the leaf files of seven, 67 MB each), and any used within the hour (being copied)
[ "$peer" = local ] || ls -dt "$cache"/*/ 2>/dev/null | tail -n +9 | while IFS= read -r _old; do [ -z "$(find "$_old" -maxdepth 0 -mmin +60)" ] || rm -rf "$_old"; done
# take <src>: <src>'s copy staged in $stage and judged. Status 0: fresh; 1: it is not (why: the verdict's text for the source tried last)
take() {
  rm -rf "$stage/web" "$stage/cad" "$stage/pull.tar"
  key=
  if [ "$peer" != local ]; then  # the name of its contents: every file's checksum (under 1 s for 138 MB)
    ssh_ "$target" "cd $1 && [ -d web/assets ] && find -L web/assets cad/out -type f -exec cksum {} + 2>/dev/null | LC_ALL=C sort -k3" </dev/null >"$stage/listing" 2>/dev/null
    [ ! -s "$stage/listing" ] || key=$(git hash-object "$stage/listing")
  fi
  # step 1: the leaf files; step 2: the whole copy, then the pair check
  fetch "$1" leaf || { why="$peer has no built assets to copy"; return 1; }
  peer_verdict "$stage/web/assets" leaf || { why="$peer's copy is not fresh for this checkout (refusals above)"; return 1; }
  fetch "$1" whole || { why="$peer has no built assets to copy"; return 1; }
  peer_verdict "$stage/web/assets" pair || { why="$peer's copy is not fresh for this checkout (pair check, refusals above)"; return 1; }
}
why= found= judged= crashed=
for src in $srcs; do
  take "$src" && { found=1; break; }
done
if [ -z "$found" ]; then
  [ ! -f "$stage/refusals" ] || cat "$stage/refusals" >&2
  [ -z "$crashed" ] || [ -n "$judged" ] || unjudged "$peer's copies were not judged (the judge gave a verdict on none of them; its messages are above)"
  [ -n "$crashed$dry" ] || printf '%s\n%s\n' "$seen" "$why" >"$memo"
  fail 1 "$why"
fi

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
  exit 71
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
# The local cad/out that felix does not have is kept at design/out/cad-out.replaced. A kept copy already there is moved aside to
# cad-out.replaced.<UTC stamp> (never deleted; the verdict names it). The swap has landed by now, so a keep that fails does not fail the pull:
# the local cad/out stays in the staging dir (kept, not deleted on exit), a WARNING names it, and the exit is 0 (the status matches what landed).
_kept=$top/design/out/cad-out.replaced
_moved_older=
keep_cad_out() {  # the local cad/out (staged as old-cad-out) to $_kept; an older kept copy there moves aside first. Status 1 when a move fails
  if [ -e "$_kept" ]; then
    _stamp=$(date -u +%Y%m%dT%H%M%SZ)
    _older=$_kept.$_stamp
    _n=1
    while [ -e "$_older" ]; do _n=$((_n + 1)); _older=$_kept.$_stamp-$_n; done
    mv "$_kept" "$_older" || return 1
    _moved_older=$_older
  fi
  mv "$stage/old-cad-out" "$_kept"
}
if [ -n "$_taken" ] && ! keep_cad_out; then
  keep=1
  _where=$stage/old-cad-out
  [ -e "$_where" ] || _where=$_kept
  echo "assets: pulled $peer's $_what (fresh for this checkout); WARNING: the local cad/out could not be kept at $_kept: it is at $_where (kept; delete it when done)"
  exit 0
fi
_msg="assets: pulled $peer's $_what (fresh for this checkout)"
if [ -n "$_taken" ]; then
  _msg="$_msg; cad/out taken out here ($peer has none), kept at $_kept"
  [ -z "$_moved_older" ] || _msg="$_msg; an older kept copy was moved to $_moved_older"
fi
echo "$_msg"
