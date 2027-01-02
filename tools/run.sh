#!/bin/bash
# SP2_PLACE=<machine> sh tools/run.sh [-m GB] [-o path …] <n> <command …>: how jobdesk sends one of this repo's jobs to another machine (its
# `jobdesk run`; nothing calls this by hand). jobdesk alone chooses the machine and queues; what is here is only what stewart knows and
# jobdesk does not:
#   - the built products (web/assets, cad/out; tools/assets-pull.sh): stale here -> taken from the Mac the job goes to, or, for a node (it
#     holds none of its own), from a set on this Mac, else the other Mac's, then shipped. None fresh anywhere: the job judges them there.
#   - what can be sent: the HEAD commit (a dirty tree on oscar goes as a snapshot commit, refs/sp2/snap/<pid>); a dirty tree from felix or a
#     HEAD on no remote (except oscar -> felix) is refused.
# The job runs in /tmp/sp2-run-* there (tools/felix-run.sh), from the same relative directory; the caller's environment is NOT forwarded; of
# the gitignored files only web/assets and cad/out go; -o <path> (from the repo root) comes back under design/out/<machine>/<short ref>/.
# Exit 69: nothing started there (jobdesk queues it again). 64: no other machine named.
[ -n "${BASH_VERSION:-}" ] || exec bash "$0" "$@"
set -u
here=$(cd "$(dirname "$0")" && pwd)
tool=run
. "$here/plat.sh"
. "$here/felix-lib.sh"  # q
usage() { echo "usage: SP2_PLACE=<machine> sh tools/run.sh [-m GB] [-o path …] <processes ≥ 1> <command …>  (jobdesk's; by hand: jobdesk run -- <command>)" >&2; exit "${1:-2}"; }

gb=${SP2_LANE_GB:-} outs=()
while :; do
  case ${1:-} in
    -m) [ $# -ge 2 ] || usage; gb=$2; shift 2 ;;
    -o) [ $# -ge 2 ] || usage; outs+=("$2"); shift 2 ;;
    *) break ;;
  esac
done
case ${1:-} in '' | *[!0-9]* | 0*) usage ;; esac
case $gb in '' | *[!0-9.]* | .*) [ -z "$gb" ] || usage ;; esac
p=$1; shift
[ $# -gt 0 ] || usage
CMD=("$@")

me=$(plat_machine) place=${SP2_PLACE:-}
case $place in
  '' | local | "$me") usage 64 ;;
  felix | oscar) ;;
  *) "${SP2_JOBDESK:-$HOME/.local/bin/jobdesk}" node ssh "$place" >/dev/null || { echo "run: SP2_PLACE is felix, oscar or a jobdesk node (jobdesk node list), not '$place'" >&2; exit 2; } ;;
esac

# A command that reads no built product says so in .jobdesk.toml (`assets = false`: jobdesk sends SP2_ASSETS=0) and no copy is pulled for it
# (a lint placed on felix waited 15 min on a copy it never read, 12-13). Never a refusal: what reads a product judges it there.
if [ "${SP2_ASSETS:-}" != 0 ]; then
  case $place in
    felix | oscar) note=$(sh "$here/assets-pull.sh" "$place") || : ;;
    *) note=$(sh "$here/assets-pull.sh" local) || :
      case $note in
        '' | *pulled* | *'fresh here'*) ;;
        *) other=felix; [ "$me" != felix ] || other=oscar
          note=$(sh "$here/assets-pull.sh" "$other") || : ;;
      esac ;;
  esac
  [ -z "$note" ] || echo "run: $note" >&2
fi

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
cannot() { echo "run: SP2_PLACE=$place: $1" >&2; exit 69; }
head=$(git rev-parse HEAD 2>/dev/null) || cannot "not a git checkout"
if [ -n "$(git status --porcelain 2>/dev/null)" ]; then
  [ "$me" = oscar ] || cannot "uncommitted changes (the other Mac gets the commit, not the files: commit and push)"
  head=$(snapshot) || cannot "could not snapshot the working tree"
  ref=$head
  printf 'run: DIRTY TREE — testing snapshot %s of the working tree (%s paths differ from HEAD %s); a pass proves the files here, not any pushed commit: commit, push, rerun before reporting a gate\n' \
    "${head:0:8}" "$(git status --porcelain | wc -l | tr -d ' ')" "$(git rev-parse --short HEAD)" >&2
fi
if [ "$me" != oscar ]; then  # (oscar -> felix: felix fetches the sha from oscar's repo itself)
  [ -n "$(git for-each-ref --count=1 --contains "$head" refs/remotes 2>/dev/null)" ] || cannot "HEAD ${head:0:8} is on no remote (git push)"
fi

echo "run: $place — SP2_PLACE=$place" >&2
rel=$(git rev-parse --show-prefix)
cmd=; for a in "${CMD[@]}"; do cmd="${cmd:+$cmd }$(q "$a")"; done
[ -z "$rel" ] || cmd="cd $(q "$rel") && $cmd"
args=(); [ -z "$gb" ] || args+=(-m "$gb")
started=$(mktemp -u "${TMPDIR:-/tmp}/sp2-run-started.XXXXXX")
SP2_REMOTE=$place SP2_RUN_STARTED=$started sh "$here/felix-run.sh" ${args[@]+"${args[@]}"} "$p" "$ref" "$cmd" ${outs[@]+"${outs[@]}"} &
rp=$!
trap 'kill $rp 2>/dev/null' INT TERM  # felix-run cleans up the other Mac; wait for it
wait $rp; rc=$?
while kill -0 $rp 2>/dev/null; do wait $rp; rc=$?; done
trap - INT TERM
if [ ! -e "$started" ] && [ $rc -ne 0 ] && { [ $rc -lt 128 ] || [ $rc -eq 255 ]; }; then
  echo "run: $place could not start it (SP2_PLACE=$place: not running it here)" >&2
  exit 69
fi
rm -f "$started"
exit $rc
