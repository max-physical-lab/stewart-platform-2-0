#!/bin/bash
# sh tools/run.sh [--dry] [-m GB] [-i path …] [-o path …] <n> <command …>: a heavy job on the Mac that has room, felix first. Heavy work
# lives on felix (user, 2026-10-29: oscar is the laptop in use); oscar takes a job when felix is full (user, 2026-12-02: 「改盡量felix，滿了才oscar」).
# The same arguments as `sh tools/lane.sh [-m GB] <n> <command …>`, which runs the job when it stays here. Placement reads what the lanes
# themselves say (`lane.sh --room` on each Mac: the admission's scan, the oldest waiter's need, available − unreal − n/2 against the floor;
# tools/lane-mem.sh room_report). Felix is the first choice, so from oscar:
#   1. felix fits now                          -> felix (tools/felix-run.sh: the pushed commit in a worktree, under felix's own lane)
#   2. else oscar fits now                     -> here, exactly lane.sh (no output of its own)
#   3. neither: queued on felix, unless felix's shortfall exceeds oscar's by more than SP2_PLACE_MARGIN_GB (2): then queued here
# From felix the same order holds with the two Macs swapped: here first (fits -> lane.sh, no ssh), then the other Mac, then the queue here
# unless the other Mac's shortfall is smaller by more than the margin. A job that can never run on a Mac (fit 2: not even with its lane empty)
# goes to the other one; a job that can never run on either is refused by the lane here, with the numbers (exit 76).
# Assets first: a job on a Mac ships or reads that Mac's built products (web/assets, cad/out; gitignored). Before anything is placed, this
# checkout's are judged (tools/assets-pull.sh): stale ones are replaced by the other Mac's copy when it is fresh for this checkout's code;
# when no fresh copy exists the job runs here (a remote run would refuse the stale assets), with the reason on the line. When the fresh copy
# cannot be taken because a lane job of this checkout runs here (assets-pull exit 75), the job goes to the other Mac, never here on the
# stale products; when the other Mac cannot take it either (not shippable, not answering ssh, can never run it, or its start fails before the
# job began), the job is refused with the reason (exit 75, on stderr in a real run and a dry one alike). When the checkout's assets lock stays
# held by another pull for the whole wait (assets-pull exit 74), the job is refused the same way (exit 74): the other Mac's copy was not
# judged, and the job never runs on the stale products here. Exit 73 (the copy was not judged: a lock that could not be taken, a bad
# SP2_ASSETS_PULL_WAIT_S, a transfer that failed) is refused the same way. Absent assets (never built here) are
# neutral. A run where the other Mac is not answering ssh keeps its local assets as they are.
# Pinned here, never moved (tools/lane-pin.sh): SP2_LOCAL=1 (an RTF measurement), a job inside a lane job (SP2_LANE_HELD), a Mac that is neither
# oscar nor felix, and on felix a timing or serving command or pytest that may run timing tests. On oscar those last go to felix (forced: queued
# there when it is full, never run on oscar). SP2_PLACE=local|felix|oscar forces a Mac (the other one refused: exit 69 where it would have fallen back).
# Not shippable (a dirty tree from felix: the other Mac has the commit, not the files; HEAD on no remote, except oscar -> felix, which fetches it
# from oscar by sha; a missing -i file): the job stays here and says why. A dirty tree on oscar goes as a snapshot commit (refs/sp2/snap/<pid>).
# The other Mac not answering ssh in 4 s: asked once, and the job runs here (it queues when it does not fit), except when a lane job of this
# checkout runs here (then refused, exit 75). A run that fails before the job started there runs here, with a line saying why, and is refused
# (exit 75) in that same busy case; a forced one is refused (exit 69).
# Remote runs differ from local ones: the job runs on the HEAD commit in /tmp/sp2-run-* there (not the files here), from the same relative
# directory; the caller's environment is NOT forwarded (`env FOO=1 cmd`); -i <path> ships a gitignored input of this checkout (law JSON (generated in design/out/rl/);
# web/assets and cad/out go anyway), -o <path> (from the repo root, as for felix-run) comes back under design/out/<machine>/<short ref>/ (never
# in place). --dry prints "place: <here|felix|oscar> — why" and runs nothing (an assets pull is judged, not done: a stale copy is fetched to
# see whether it is fresh).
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
room() {  # room <label> <outcome of lane.sh --room>: fit score gb into $<label>_fit, _score, _gb (empty when the line is not one)
  local _ f s g
  read -r _ f s _ g _ <<<"$2"
  case $f in 0 | 1 | 2 | 3) eval "$1_fit=$f $1_score=$s $1_gb=$g" ;; *) eval "$1_fit= $1_score= $1_gb=" ;; esac  # 3: the Mac's process list is unreadable (score 99)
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
remote_room() {  # lane.sh --room on the other Mac, from THIS checkout's lane files (shipped over ssh: no checkout of this version needed there)
  local script
  script="d=\$(mktemp -d /tmp/sp2-room.XXXXXX) && tar -C \"\$d\" -xf - && SP2_LANE_MAIN=1 sh \"\$d/tools/lane.sh\" --room ${gb:+-m $gb} $p; r=\$?; rm -rf \"\$d\"; exit \$r"
  COPYFILE_DISABLE=1 tar --no-xattrs -C "$here/.." -cf - $(sed -e 's/#.*//' -e '/^ *$/d' -e 's|^|tools/|' "$here/lane-files") 2>/dev/null |
    ssh -o BatchMode=yes -o ConnectTimeout=4 "$rhost" "sh -c $(q "$script")" 2>/dev/null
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
peerword() {  # peerword <fit>: why the other Mac cannot take the job now, for a refusal (the fit of its room line; empty: no answer)
  case $1 in
    2) echo "can never run it" ;;
    3) echo "has an unreadable process list" ;;
    "") echo "is not answering" ;;
    *) echo "is full" ;;
  esac
}
shortof() {  # shortof <fit> <score>: the phrase for a Mac that is not free now
  case $1 in
    2) echo "can never run it ($2 GB short even empty)" ;;
    3) echo "process list unreadable (ps failed), so it is ranked last" ;;
    *) echo "full ($2 GB short)" ;;
  esac
}

CMD=("$@")
me=$(plat_machine) place=${SP2_PLACE:-auto} forced=0
case $me in oscar) peer=felix rhost=$felix ;; felix) peer=oscar rhost=$oscar ;; *) peer= ;; esac
case $place in local) go_local "SP2_PLACE=local" ;; auto) ;; felix | oscar) forced=1 ;; *) echo "run: SP2_PLACE is auto, local, felix or oscar" >&2; exit 2 ;; esac
if [ -n "${SP2_LOCAL:-}${SP2_LANE_HELD:-}" ] || [ -z "$peer" ]; then go_local "pinned here (SP2_LOCAL / inside a lane job / an unknown Mac)"; fi
why= pin=
if timing_cmd; then pin="timing or serving command"; elif may_pin; then pin=$why; fi
if [ -n "$pin" ]; then
  if [ "$me" = oscar ] && [ "$place" != oscar ]; then place=felix forced=1  # heavy work lives on felix: oscar never runs a timing or serving command (only SP2_PLACE=oscar keeps one here)
  else go_local "pinned here ($pin)"; fi
fi
if [ $forced = 1 ] && [ "$place" = "$me" ]; then go_local "SP2_PLACE=$me"; fi
# the assets first (header): a stale copy here is replaced by the other Mac's when that is fresh for this checkout; the verdict line
# (note) is said in the placement's reason. Status 0: fresh here, or absent with nothing fresh there; 75: the other Mac's copy is fresh but
# a lane job of this checkout runs here (busy_peer); 71: fresh there, the move here failed (busy_peer); 1 / 69: stale here, nothing to take.
av=$(sh "$here/assets-pull.sh" ${dry:+--dry} "$peer"); ap=$?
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
  room r "$(remote_room)"
  case $r_fit in
    0 | 1) ;;
    *) refuse "$why_busy, and $peer $(peerword "$r_fit")" ;;
  esac
  if [ "$r_fit" = 1 ]; then go_remote "$peer fits now (its copy is fresh; $busy_peer)"; fi
  go_remote "$peer $(shortof "$r_fit" "$r_score"); queued there (its copy is fresh; $busy_peer)"
fi

here_line=$(SP2_LANE_MAIN=1 sh "$here/lane.sh" --room ${gb:+-m "$gb"} "$p" 2>/dev/null)
room l "$here_line"
[ -n "$l_fit" ] || go_local "no room reading here"  # (lane.sh says what is wrong itself)
[ "$me" = felix ] && [ "$l_fit" = 1 ] && go_local "fits now (felix first: this is felix)"  # (oscar asks felix first, below)
gb=$l_gb
st=$(shortof "$l_fit" "$l_score")
shippable || go_local "$([ "$l_fit" = 1 ] && echo "fits now" || echo "$st"), and $peer cannot take it: $why_not" "$peer not asked: $why_not"
room r "$(remote_room)"
[ -n "$r_fit" ] || go_local "$([ "$l_fit" = 1 ] && echo "fits now" || echo "$st"), $peer not answering" "$peer did not answer in 4 s (asleep?): not asked again"
# the order: felix first (a is the Mac to try first, b the other one; "here" is this Mac, $peer the other)
if [ "$me" = oscar ]; then a=$peer b=here fa=$r_fit fb=$l_fit sa=$r_score sb=$l_score
else a=here b=$peer fa=$l_fit fb=$r_fit sa=$l_score sb=$r_score; fi
if [ "$fa" = 1 ]; then go_to "$a" "$a fits now (felix first)"; fi
if [ "$fb" = 1 ]; then go_to "$b" "$b fits now; $a $(shortof "$fa" "$sa")"; fi
if [ "$fa" = 2 ] && [ "$fb" = 2 ]; then go_local "never fits on either Mac: here $l_score GB short even empty, $peer $r_score" "refused by the lane"; fi
if [ "$fa" = 2 ]; then go_to "$b" "$a can never run it ($sa GB short even empty); queued on $b"; fi
if [ "$fb" = 2 ]; then go_to "$a" "$b can never run it ($sb GB short even empty); queued on $a"; fi
if awk -v x="$sa" -v y="$sb" -v m="${SP2_PLACE_MARGIN_GB:-2}" 'BEGIN { exit !(x > y + m) }'; then
  go_to "$b" "both full: $a $sa GB short, $b $sb; $a's shortfall exceeds $b's by more than SP2_PLACE_MARGIN_GB: queued on $b"
fi
go_to "$a" "both full: $a $sa GB short, $b $sb: queued on $a"
