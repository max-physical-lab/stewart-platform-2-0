#!/bin/bash
# sh tools/run.sh [--dry] [-m GB] [-i path …] [-o path …] <n> <command …>: a heavy job on the machine jobdesk picks. The same arguments as
# `sh tools/lane.sh [-m GB] <n> <command …>`, which runs the job when it stays here. Where it goes is decided once, by `jobdesk place`
# (the host table `jobdesk node list`, each machine's measured CPU and memory; felix first, this laptop last: 2026-12-02). What stays
# here is only what stewart knows and jobdesk does not:
#   - the built products (web/assets, cad/out; tools/assets-pull.sh): for a node, none or stale here -> taken from a set on this Mac, else
#     from the other Mac, then shipped. For a Mac: stale here and fresh on the other Mac -> pulled, then placed; stale
#     everywhere -> runs here; fresh there but a lane job of this checkout holds the swap (exit 75) -> felix/oscar, never here on the stale
#     products; the copy not judged (exit 73, lock held 74) -> refused with that exit status. Absent products are neutral.
#   - the pins (tools/lane-pin.sh): SP2_LOCAL=1, a job inside a lane job (SP2_LANE_HELD), and on felix a timing or serving command or pytest
#     that may run timing tests. From oscar those last go to felix (forced).
#   - what can be shipped: the pushed commit (a dirty tree on oscar goes as a snapshot commit, refs/sp2/snap/<pid>); a dirty tree from
#     felix, a HEAD on no remote (except oscar -> felix) or a missing -i file stays here and says why.
# SP2_PLACE=local|felix|oscar|<a jobdesk node> forces a machine (jobdesk sets it for the jobs it sends: the other one refused, exit 69).
# Remote runs differ from local ones: the job runs on the HEAD commit in /tmp/sp2-run-* there (not the files here), from the same relative
# directory; the caller's environment is NOT forwarded (`env FOO=1 cmd`); -i <path> ships a gitignored input of this checkout (law JSON
# (generated in design/out/rl/); web/assets and cad/out go anyway), -o <path> (from the repo root, as for felix-run) comes back under
# design/out/<machine>/<short ref>/ (never in place). A run that fails before the job started there runs here, with a line saying why
# (refused, exit 75, when the products are stale here; a forced one exit 69). --dry prints "place: <here|felix|oscar|node> — why" and runs
# nothing (an assets pull is judged, not done).
#   sh tools/run.sh 2 npm run space
#   sh tools/run.sh -m 2 -o design/out/x 4 uv run python -m space limits
[ -n "${BASH_VERSION:-}" ] || exec bash "$0" "$@"
set -u
here=$(cd "$(dirname "$0")" && pwd)
tool=run
. "$here/plat.sh"
. "$here/felix-lib.sh"  # felix, oscar, q
. "$here/lane-pin.sh"
usage() { echo "usage: sh tools/run.sh [--dry] [-m GB] [-i path …] [-o path …] <processes ≥ 1> <command …>  (a && b: sh -c 'a && b')" >&2; exit 2; }

dry= gb=${SP2_LANE_GB:-} ins=() outs=() note=
[ "${1:-}" != --dry ] || { dry=1; shift; }
while :; do
  case ${1:-} in
    -m) [ $# -ge 2 ] || usage; gb=$2; shift 2 ;;
    -i) [ $# -ge 2 ] || usage; ins+=("$2"); shift 2 ;;
    -o) [ $# -ge 2 ] || usage; outs+=("$2"); shift 2 ;;
    *) break ;;
  esac
done
case ${1:-} in '' | *[!0-9]* | 0*) usage ;; esac
case $gb in '' | *[!0-9.]* | .*) [ -z "$gb" ] || usage ;; esac
p=$1; shift
[ $# -gt 0 ] || usage
all="$*"

go_local() {  # go_local <why> [<stderr line>]: the lane here (a line when it says something the caller should know); a dry run says why and stops
  [ -z "$dry" ] || { echo "place: here — $1${note:+; $note}"; exit 0; }
  [ -z "$note" ] || echo "run: $note" >&2
  [ $# -lt 2 ] || echo "run: $2" >&2
  exec sh "$here/lane.sh" ${gb:+-m "$gb"} "$p" "${CMD[@]}"
}
go_to() {  # go_to <here|$peer> <why>: the job on the named Mac (the lane here, or felix-run on the other one)
  if [ "$1" = here ]; then go_local "$2"; fi
  go_remote "$2"
}
snapshot() {  # the working tree (tracked and untracked, not ignored) as a commit on HEAD, kept under refs/sp2/snap/$$ (the exit trap deletes it)
  local idx tree sha
  idx=$(mktemp -u "${TMPDIR:-/tmp}/sp2-snap.XXXXXX")
  tree=$(GIT_INDEX_FILE=$idx git read-tree HEAD && GIT_INDEX_FILE=$idx git add -A && GIT_INDEX_FILE=$idx git write-tree)
  rm -f "$idx"
  [ -n "$tree" ] || return 1
  sha=$(git commit-tree "$tree" -p HEAD -m "sp2 run snapshot of the working tree") || return 1
  git update-ref "refs/sp2/snap/$$" "$sha" && printf '%s\n' "$sha"
}
trap 'git update-ref -d "refs/sp2/snap/$$" 2>/dev/null' EXIT
ref=HEAD
shippable() {  # 0, or 1 with $why_not: the other Mac can run what is committed here (from oscar, a dirty tree as a snapshot commit: $ref)
  local top head f
  top=$(git rev-parse --show-toplevel 2>/dev/null) || { why_not="not a git checkout"; return 1; }
  head=$(git rev-parse HEAD)
  if [ -n "$(git status --porcelain 2>/dev/null)" ]; then
    [ "$me" = oscar ] || { why_not="uncommitted changes (the other Mac gets the commit, not the files: commit and push)"; return 1; }
    head=$(snapshot) || { why_not="could not snapshot the working tree"; return 1; }
    ref=$head
    printf 'run: DIRTY TREE — testing snapshot %s of the working tree (%s paths differ from HEAD %s); a pass proves the files here, not any pushed commit: commit, push, rerun before reporting a gate\n' \
      "${head:0:8}" "$(git status --porcelain | wc -l | tr -d ' ')" "$(git rev-parse --short HEAD)" >&2
  fi
  if [ "$me" != oscar ]; then  # (oscar -> felix: felix fetches the sha from oscar's repo itself)
    [ -n "$(git for-each-ref --count=1 --contains "$head" refs/remotes 2>/dev/null)" ] || { why_not="HEAD ${head:0:8} is on no remote (git push)"; return 1; }
  fi
  for f in ${ins[@]+"${ins[@]}"}; do [ -e "$top/$f" ] || { why_not="-i $f does not exist here"; return 1; }; done
  return 0
}
refuse() {  # refuse <why> [status]: the job runs on neither Mac; the reason on stderr (dry or not), exit status (default 75: busy, this checkout's
  # products are stale here; 74: the checkout's assets lock stayed held by another pull; 73: the other Mac's copy was not judged at all)
  echo "run: refused (exit ${2:-75}): $1" >&2
  exit "${2:-75}"
}
go_remote() {  # go_remote <why>: felix-run on the other Mac; if nothing was started there, the job runs here (refused when busy_peer is set)
  local rel cmd a started rp rc args=()
  [ -z "$dry" ] || { echo "place: $peer — $1${note:+; $note}"; exit 0; }
  [ -z "$note" ] || echo "run: $note" >&2
  echo "run: $peer — $1" >&2
  rel=$(git rev-parse --show-prefix)
  cmd=; for a in "${CMD[@]}"; do cmd="${cmd:+$cmd }$(q "$a")"; done
  [ -z "$rel" ] || cmd="cd $(q "$rel") && $cmd"
  [ -z "$gb" ] || args+=(-m "$gb")
  for a in ${ins[@]+"${ins[@]}"}; do args+=(-i "$a"); done
  started=$(mktemp -u "${TMPDIR:-/tmp}/sp2-run-started.XXXXXX")
  SP2_REMOTE=$peer SP2_RUN_STARTED=$started sh "$here/felix-run.sh" ${args[@]+"${args[@]}"} "$p" "$ref" "$cmd" ${outs[@]+"${outs[@]}"} &
  rp=$!
  trap 'kill $rp 2>/dev/null' INT TERM  # felix-run cleans up the other Mac; wait for it
  wait $rp; rc=$?
  while kill -0 $rp 2>/dev/null; do wait $rp; rc=$?; done
  trap - INT TERM
  if [ ! -e "$started" ] && [ $rc -ne 0 ] && { [ $rc -lt 128 ] || [ $rc -eq 255 ]; }; then
    [ "$forced" = 0 ] || { echo "run: $peer could not start it (SP2_PLACE=$peer: not running it here)" >&2; exit 69; }
    [ -z "$busy_peer" ] || refuse "$peer could not start it (exit $rc, before the job began), and $busy_peer, so the job is not run on the stale products"
    echo "run: $peer could not start it (exit $rc, before the job began); running here" >&2
    go_local "fell back"
  fi
  rm -f "$started"
  exit $rc
}
CMD=("$@")
me=$(plat_machine) place=${SP2_PLACE:-auto} forced=0
case $me in oscar) peer=felix ;; felix) peer=oscar ;; *) peer= ;; esac
case $place in
  local) go_local "SP2_PLACE=local" ;;
  auto | felix | oscar) [ "$place" = auto ] || forced=1 ;;
  *) "${SP2_JOBDESK:-$HOME/.local/bin/jobdesk}" node ssh "$place" >/dev/null || { echo "run: SP2_PLACE is auto, local, felix, oscar or a jobdesk node (jobdesk node list), not '$place'" >&2; exit 2; }
     peer=$place forced=1 ;;  # a node: where jobdesk placed it; tools/felix-run.sh sends it there
esac
if [ -n "${SP2_LOCAL:-}${SP2_LANE_HELD:-}" ] || [ -z "$peer" ]; then go_local "pinned here (SP2_LOCAL / inside a lane job / an unknown Mac)"; fi
why= pin= failed=
if timing_cmd; then pin="timing or serving command"; elif may_pin; then pin=$why; fi
if [ -n "$pin" ]; then
  if [ "$me" = oscar ] && [ "$place" != oscar ]; then place=felix forced=1  # heavy work lives on felix: oscar never runs a timing or serving command (only SP2_PLACE=oscar keeps one here)
  else go_local "pinned here ($pin)"; fi
fi
if [ $forced = 1 ] && [ "$place" = "$me" ]; then go_local "SP2_PLACE=$me"; fi
# the assets first (header): a stale copy here is replaced by the other Mac's when that is fresh for this checkout; the verdict line
# (note) is said in the placement's reason. Status 0: fresh here, or absent with nothing fresh there; 75: the other Mac's copy is fresh but
# a lane job of this checkout runs here (busy_peer); 71: fresh there, the move here failed (busy_peer); 1 / 69: stale here, nothing to take.
# A command that reads no built product says so in .jobdesk.toml (`assets = false`: jobdesk sends SP2_ASSETS=0) and no copy is pulled for it
# (a lint placed on felix waited 15 min on a copy it never read, 12-13)
if [ "${SP2_ASSETS:-}" = 0 ]; then av= ap=0
else
  case $peer in
    felix | oscar) av=$(sh "$here/assets-pull.sh" ${dry:+--dry} "$peer"); ap=$? ;;
    *)  # a node holds no products of its own: felix-run ships this checkout's. A checkout with none or stale ones (a fresh worktree) takes them
      # first: a set on this Mac, else the other Mac's. Never a refusal: what reads a product judges it on the node as it would here
      av=$(sh "$here/assets-pull.sh" ${dry:+--dry} local) || :
      case $av in
        '' | *pulled* | *'would pull'* | *'fresh here'*) ;;  # silent: they were fresh already
        *) other=felix; [ "$me" != felix ] || other=oscar
           av=$(sh "$here/assets-pull.sh" ${dry:+--dry} "$other") || : ;;
      esac
      ap=0 ;;
  esac
fi
[ -z "$av" ] || note=$av
if [ $forced = 1 ]; then
  shippable || { echo "run: SP2_PLACE=$place: $why_not" >&2; exit 69; }
  go_remote "SP2_PLACE=$place"
fi
busy_peer=
case $ap in
  0) ;;
  75) busy_peer="a lane job of this checkout runs here" ;;
  71) busy_peer="it could not be moved into place here (see the assets line above)" ;;
  73) refuse "$peer's copy was not judged (the lock, its marker, SP2_ASSETS_PULL_WAIT_S, the copy's transfer, or a judge that gave no verdict (uv missing or crashed): see the assets line above), and the job is not run on this checkout's stale products" 73 ;;
  74) refuse "the checkout's assets lock is still held by another pull after its wait; $peer's copy was not judged, and the job is not run on this checkout's stale products" 74 ;;
  *) go_local "assets stale here, no fresh copy on $peer to take" ;;
esac
if [ -n "$busy_peer" ]; then  # the job goes to the other Mac or is refused: here it would run on the stale products while the swap waits for the job here
  why_busy="assets stale here, $peer's copy is fresh but $busy_peer"
  shippable || refuse "$why_busy, and $peer cannot take it: $why_not"
  go_remote "$peer takes it, queued there if full (its copy is fresh; $busy_peer)"
fi

# nothing above decided: jobdesk is the one placement (its table of machines, their tags and measured room); this script keeps only what
# stewart knows and jobdesk cannot (the products, the pins). `jobdesk place` prints a machine of its table, or "here".
total=$(awk -v p="$p" -v g="${gb:-1}" 'BEGIN { printf "%g", p * g }')
said=$(mktemp "${TMPDIR:-/tmp}/sp2-place.XXXXXX")
pick=$("${SP2_JOBDESK:-$HOME/.local/bin/jobdesk}" place -c "$p" -m "$total" 2>"$said") || pick=here failed=1
reason=$(sed 's/^jobdesk place: //' "$said"); rm -f "$said"
{ [ "$pick" != here ] && [ "$pick" != "$me" ]; } || go_local "${reason:-jobdesk placed it here}" ${failed:+"jobdesk place failed (${reason:-no reason given}); running here"}
peer=$pick
shippable || go_local "$reason, and $peer cannot take it: $why_not" "$peer not asked: $why_not"
go_remote "$reason"
