#!/bin/sh
# deploy/nightly.sh (#736): every test file, every night, placed by jobdesk (a Mac or a cloud machine, as it picks). Two lanes, in order:
#   default and slow tiers: `jobdesk test` ([task.test] in .jobdesk.toml) over groups of a third of $WINDOW files. At most $WINDOW of this
#     run's jobs are queued or running at once (the test-audit cap: 30). A group is sent once its room is free, and a group makes at most
#     one job per file, so the window is never exceeded and the cloud and the Macs stay full.
#   timing tier: after the default lane has drained, `jobdesk timing` ([task.timing]: tools/rtf.sh) for each timing-marked file, one run
#     each. The timing command needs a Mac (needs = darwin in .jobdesk.toml), and it is not alone: rtf.sh runs a red one again on a
#     quiet machine and records the load and the host, so a timing verdict is read with that record.
#
#   --install        copy this script to $WORK, render the launchd job from deploy/launchd/ and load it (run once, then after changes)
#   --submit         (launchd runs it at 03:00 local; no argument = the same) bring $WORK/tree to origin/main, then run both lanes
#   --dry-run, -n    print the commands instead of running them
#
# launchd only submits and waits. The runs and their verdicts are in jobdesk's ledger, where the daily report reads them.
set -u

LABEL=com.stewart2.nightly
HOME_DIR=${HOME:?}
HERE=$(cd "$(dirname "$0")" && pwd)
REPO=${SP2_NIGHTLY_REPO:-$HOME_DIR/project/max-physical-lab/stewart-platform-2-0}
WORK=${SP2_NIGHTLY_WORK:-$HOME_DIR/.local/state/nightly}
WINDOW=${SP2_NIGHTLY_WINDOW:-30}
TREE=$WORK/tree
SCRIPT="$WORK/nightly.sh"
PLIST="$HOME_DIR/Library/LaunchAgents/$LABEL.plist"

case $WINDOW in
'' | *[!0-9]* | 0)
	echo "nightly: SP2_NIGHTLY_WINDOW must be a positive integer, got '$WINDOW'" >&2
	exit 64
	;;
esac
GROUP=$((WINDOW / 3))
[ "$GROUP" -ge 1 ] || GROUP=1

keep_copy() {
	mkdir -p "$WORK"
	cmp -s "$0" "$SCRIPT" || cp "$0" "$SCRIPT"
}

# $TREE: a detached worktree of the shared checkout's objects, moved to origin/main on every run (nothing else works in it)
sync_tree() {
	git -C "$REPO" fetch -q origin || return 1
	[ -e "$TREE/.git" ] || git -C "$REPO" worktree add -q --detach "$TREE" origin/main || return 1
	git -C "$TREE" checkout -q -f --detach origin/main
}

dry=
case "${1:-}" in
--install)
	keep_copy
	mkdir -p "$HOME_DIR/Library/LaunchAgents"
	sed "s|@HOME@|$HOME_DIR|g; s|@WORK@|$WORK|g" "$HERE/launchd/$LABEL.plist.in" >"$PLIST"
	launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null
	launchctl bootstrap "gui/$(id -u)" "$PLIST" && echo "installed $PLIST (runs $SCRIPT --submit at 03:00 local)"
	exit $?
	;;
-n | --dry-run) dry=1 ;;
--submit | "") keep_copy ;;
*) echo "usage: nightly.sh [--install | --submit | --dry-run]" >&2; exit 64 ;;
esac

sync_tree || { echo "nightly: cannot bring $TREE to origin/main" >&2; exit 1; }
cd "$TREE" || exit 1
# Match the Node discovery in tools/stages.py and the standalone browser checks in package.json.
files=$(git ls-files -- 'tests/test_*.py' 'tests/*.test.mjs' tests/browser/smoke.mjs tests/browser/themecheck.mjs | sort) || files=
[ -n "$files" ] || { echo "nightly: origin/main names no test file" >&2; exit 1; }
# the timing files: the ones tools/lane-pin.sh's marker finds, a line that marks a test or its module with pytest.mark.timing (not a string that names it)
timing=$(git grep -lE '^[[:space:]]*(@pytest\.mark\.timing|pytestmark.*timing)' -- 'tests/test_*.py' | sort) || timing=

WHY_TESTS="nightly full run, default and slow tiers (#736)"
WHY_TIMING="nightly timing tier (#736)"
rc=0

# send_tests FILE...: the default and slow tiers of these files, one `jobdesk test` call (jobdesk may share a short file's job with its neighbours)
send_tests() {
	if [ -n "$dry" ]; then echo "jobdesk test --no-wait --why \"$WHY_TESTS\" $*"; return 0; fi
	jobdesk test --no-wait --why "$WHY_TESTS" "$@"
}
# send_timing FILE: the timing tier of one file, one `jobdesk timing` job (the declared [task.timing]: a Mac, not alone)
send_timing() {
	if [ -n "$dry" ]; then echo "jobdesk timing --no-wait --why \"$WHY_TIMING\" $*"; return 0; fi
	jobdesk timing --no-wait --why "$WHY_TIMING" "$@"
}

# The jobs this run has queued and not yet waited for, oldest first (a string: sh has no arrays). depth is how many there are.
queue=
depth=0
push() {
	queue="${queue:+$queue }$1"
	depth=$((depth + 1))
}
# pop: waits for the oldest of them. A failed job is reported here; its verdict is in the ledger.
pop() {
	oldest=${queue%% *}
	queue=${queue#"$oldest"}
	queue=${queue# }
	depth=$((depth - 1))
	jobdesk wait "$oldest" || echo "nightly: job $oldest finished with failures (the ledger has the verdict)" >&2
}
# room_for N: waits until N more jobs fit under the window; a call of N files queues at most N jobs
room_for() {
	while [ "$depth" -gt $((WINDOW - $1)) ]; do pop; done
}

# lane SEND GROUP FILE...: sends the files GROUP at a time, each group as one SEND call, once room_for it; then waits for all of the lane's jobs
lane() {
	send=$1
	group=$2
	shift 2
	while [ $# -gt 0 ]; do
		n=0
		batch=
		while [ $# -gt 0 ] && [ "$n" -lt "$group" ]; do
			batch="${batch:+$batch }$1"
			shift
			n=$((n + 1))
		done
		if [ -n "$dry" ]; then
			# shellcheck disable=SC2086
			"$send" $batch
			continue
		fi
		room_for "$n"
		# shellcheck disable=SC2086
		out=$("$send" $batch) || { echo "nightly: not sent: $batch" >&2; rc=1; continue; }
		ids=$(printf '%s\n' "$out" | grep -E '^[0-9]+( [0-9]+)*$')
		[ -n "$ids" ] || { echo "nightly: no job id printed for: $batch" >&2; rc=1; continue; }
		for id in $ids; do push "$id"; done
	done
	while [ "$depth" -gt 0 ]; do pop; done
}

# shellcheck disable=SC2086
lane send_tests "$GROUP" $files
echo "nightly: $(date '+%F %T') default and slow tiers drained"
# shellcheck disable=SC2086
lane send_timing 1 $timing
echo "nightly: $(date '+%F %T') timing tier drained"
exit $rc
