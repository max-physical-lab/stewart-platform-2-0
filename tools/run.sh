#!/bin/bash
# sh tools/run.sh [--dry] [-m GB] [-i path …] [-o path …] <n> <command …>: a heavy job on whichever Mac has room (user, 2026-10-25: four times in one
# day agents queued on one Mac while the other idled — felix 0/24 slots free with 6 waiting, oscar 24/24 free, and the reverse). The same arguments
# as `sh tools/lane.sh [-m GB] <n> <command …>`, which it runs when the job stays here. Placement, from what the lanes themselves read
# (`lane.sh --room`: the admission's scan, the oldest waiter's need, available − unreal − n/2 against the floor; tools/lane-mem.sh room_report):
#   1. it fits HERE now                    -> here, exactly lane.sh (no ssh, no other check, no output of its own)
#   2. it fits on the other Mac now        -> there (tools/felix-run.sh: the pushed commit in a worktree, under that Mac's own lane)
#   3. neither                             -> queued where fewer GB must still be freed (the room score: the larger of the slots and the memory
#                                             short); the other Mac only when it is better by SP2_PLACE_MARGIN_GB (2): a run there costs a
#                                             checkout, a uv sync and a copy-back. Not re-placed once queued (a job that left the queue would lose
#                                             its place to later arrivals).
#   "never fits here" (fit 2: not even with the lane empty, so waiting here cannot help) is not "full": it goes to the other Mac (queued there if
#   need be), and when it never fits there either (or the other Mac cannot take it) it runs here, where lane.sh refuses it (exit 76, with the numbers).
# Heavy work lives on felix (user, 2026-10-29: oscar is the laptop in use; nothing heavy may load it). From oscar the default placement is
# therefore felix, queued in felix's lane when it is full, never here (SP2_PLACE=local or SP2_HEAVY_HERE=1 opt out); a dirty tree is shipped as a
# snapshot commit (tracked + untracked, not ignored: refs/sp2/snap/<pid>, deleted after); felix not answering is exit 69, not a run here.
# Never moved: SP2_LOCAL=1 (an RTF / timing measurement), SP2_CLOUD=1, the AWS box, a Mac that is neither oscar nor felix, timing and serving
# commands, pytest that may run timing tests (tools/lane-pin.sh, the cloud's own list). Not shippable (a dirty tree: the other Mac has the commit,
# not the files; HEAD pushed to no remote, except oscar -> felix, which fetches it from oscar by sha; a missing -i path), the other Mac not
# answering ssh in 4 s (oscar sleeps: asked once, never retried), a run that fails before the job started there: the job runs here, with a line
# saying why. SP2_PLACE=local|felix|oscar forces a Mac (the other one: refused, exit 69, where it would have fallen back).
# Remote runs differ from local ones: the job runs on the HEAD commit in /tmp/sp2-run-* there (not the files here), from the same relative
# directory; the caller's environment is NOT forwarded (`env FOO=1 cmd`); -i <path> ships a gitignored input of this checkout (design/out/rl/law.json;
# web/assets and cad/out go anyway), -o <path> (from the repo root, as for felix-run) comes back under design/out/<machine>/<short ref>/ (never
# in place); a local run needs neither. --dry prints "place: <here|felix|oscar> — why" and runs nothing.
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

dry= gb=${SP2_LANE_GB:-} ins=() outs=()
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

go_local() {  # go_local <why>: the lane here (a line when it says something the caller should know)
  [ -z "$dry" ] || { echo "place: here — $1"; exit 0; }
  [ $# -lt 2 ] || echo "run: $2" >&2
  exec sh "$here/lane.sh" ${gb:+-m "$gb"} "$p" "${CMD[@]}"
}
room() {  # room <label> <outcome of lane.sh --room>: fit score gb into $<label>_fit, _score, _gb (empty when the line is not one)
  local _ f s g
  read -r _ f s _ g _ <<<"$2"
  case $f in 0 | 1 | 2) eval "$1_fit=$f $1_score=$s $1_gb=$g" ;; *) eval "$1_fit= $1_score= $1_gb=" ;; esac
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
  COPYFILE_DISABLE=1 tar --no-xattrs -C "$here/.." -cf - tools/lane.sh tools/lane-mem.sh tools/plat.sh 2>/dev/null |
    ssh -o BatchMode=yes -o ConnectTimeout=4 "$rhost" "sh -c $(q "$script")" 2>/dev/null
}
go_remote() {  # go_remote <why>: felix-run on the other Mac; if nothing was started there, the job runs here
  local rel cmd a started rp rc args=()
  [ -z "$dry" ] || { echo "place: $peer — $1"; exit 0; }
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
    echo "run: $peer could not start it (exit $rc, before the job began); running here" >&2
    go_local "fell back"
  fi
  rm -f "$started"
  exit $rc
}

CMD=("$@")
me=$(plat_machine) place=${SP2_PLACE:-auto} forced=0
case $me in oscar) peer=felix rhost=$felix ;; felix) peer=oscar rhost=$oscar ;; *) peer= ;; esac
case $place in local) go_local "SP2_PLACE=local" ;; auto) ;; felix | oscar) forced=1 ;; *) echo "run: SP2_PLACE is auto, local, felix or oscar" >&2; exit 2 ;; esac
if [ -n "${SP2_LOCAL:-}${SP2_CLOUD:-}${SP2_ON_BOX:-}${SP2_LANE_CPU:-}${SP2_LANE_MEMGB:-}${SP2_LANE_HELD:-}" ] || [ -z "$peer" ]; then go_local "pinned here (SP2_LOCAL / SP2_CLOUD / the box / inside a lane job / an unknown Mac)"; fi
if [ "$me" = oscar ] && [ $forced = 0 ] && [ -z "${SP2_HEAVY_HERE:-}" ]; then place=felix forced=1 heavy=1; fi  # heavy work lives on felix (header): timing/serving jobs too
why=
if [ -z "${heavy:-}" ] && timing_cmd; then go_local "pinned here (timing or serving command)"; fi
if [ -z "${heavy:-}" ] && may_pin; then go_local "pinned here ($why)"; fi
if [ $forced = 1 ]; then
  [ "$place" != "$me" ] || go_local "SP2_PLACE=$me"
  shippable || { echo "run: SP2_PLACE=$place: $why_not" >&2; exit 69; }
  go_remote "SP2_PLACE=$place"
fi

here_line=$(SP2_LANE_MAIN=1 sh "$here/lane.sh" --room ${gb:+-m "$gb"} "$p" 2>/dev/null)
room l "$here_line"
[ -n "$l_fit" ] || go_local "no room reading here"  # (lane.sh says what is wrong itself)
[ "$l_fit" != 1 ] || go_local "fits now"
gb=$l_gb
if [ "$l_fit" = 2 ]; then st="can never run here, $l_score GB short even with the lane empty"; else st="full ($l_score GB short)"; fi  # (2: lane.sh refuses it, tools/lane-mem.sh never_gate)
shippable || go_local "$st, and the other Mac cannot take it: $why_not" "$peer not asked: $why_not"
room r "$(remote_room)"
[ -n "$r_fit" ] || go_local "$st, $peer not answering" "$peer did not answer in 4 s (asleep?); queueing here"
if [ "$r_fit" = 1 ]; then go_remote "here: $st; it fits there now"; fi
if [ "$l_fit" = 2 ]; then  # never here: there, queued if need be, unless it never fits there either (lane.sh here refuses it with the numbers)
  [ "$r_fit" != 2 ] || go_local "$st, and $peer $r_score GB short too: refused by the lane" "never fits on either Mac (here $l_score GB short, $peer $r_score)"
  go_remote "here: $st; there $r_score GB short: queued there"
fi
[ "$r_fit" != 2 ] || go_local "full ($l_score GB short), and $peer can never run it ($r_score GB short even empty)" "$peer can never run it ($r_score GB short even empty); queueing here"
if awk -v r="$r_score" -v l="$l_score" -v m="${SP2_PLACE_MARGIN_GB:-2}" 'BEGIN { exit !(r + m < l) }'; then
  go_remote "both full; there $r_score GB short, here $l_score: queued there"
fi
go_local "both full; here $l_score GB short, $peer $r_score" "both full (here $l_score GB short, $peer $r_score): queued here"
