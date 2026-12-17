#!/bin/sh
# deploy/nightly.sh (#736): every test file, every night. The default and slow tiers are `jobdesk test` over batches of $CHUNK files
# (declared in .jobdesk.toml; anywhere). Each batch is waited for before the next is sent, so this run never has more than $CHUNK of its
# tasks queued (the test-audit cap: 30 at a time). The timing tests are judged alone on this Mac: one `jobdesk submit --alone` per
# timing-marked file, in the same batches, running the command the repo declares as [task.timing] (tools/rtf.sh: exclusive, waits for a
# quiet machine, records the load; --alone keeps jobdesk from running anything beside it).
#
#   --install        copy this script to $WORK, render the launchd job from deploy/launchd/ and load it (run once, then after changes)
#   --submit         (launchd runs it at 03:00 local; no argument = the same) bring $WORK/tree to origin/main, then submit both steps
#   --dry-run, -n    print the commands instead of running them
#
# launchd only submits. The runs and their verdicts are in jobdesk's ledger, where the daily report reads them.
set -u

LABEL=com.stewart2.nightly
HOME_DIR=${HOME:?}
HERE=$(cd "$(dirname "$0")" && pwd)
REPO=${SP2_NIGHTLY_REPO:-$HOME_DIR/project/max-physical-lab/stewart-platform-2-0}
WORK=${SP2_NIGHTLY_WORK:-$HOME_DIR/.local/state/nightly}
CHUNK=${SP2_NIGHTLY_CHUNK:-30}
TREE=$WORK/tree
SCRIPT="$WORK/nightly.sh"
PLIST="$HOME_DIR/Library/LaunchAgents/$LABEL.plist"

case $CHUNK in
'' | *[!0-9]* | 0)
	echo "nightly: SP2_NIGHTLY_CHUNK must be a positive integer, got '$CHUNK'" >&2
	exit 64
	;;
esac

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
files=$(git ls-files -- 'tests/test_*.py' 'tests/*.mjs' | sort) || files=
[ -n "$files" ] || { echo "nightly: origin/main names no test file" >&2; exit 1; }
# the marker tools/lane-pin.sh reads: a file that names pytest.mark.timing holds one (or its module is marked)
timing=$(git grep -l 'pytest\.mark\.timing' -- 'tests/test_*.py' | sort) || timing=
# the timing command is declared once, in .jobdesk.toml; this reads that declaration (--no-project: no venv sync for a one-line read)
# shellcheck disable=SC2016
timing_cmd=$(uv run --no-project python -I -c 'import tomllib; print(tomllib.load(open(".jobdesk.toml", "rb"))["task"]["timing"]["cmd"])') || {
	echo "nightly: .jobdesk.toml declares no [task.timing] cmd" >&2
	exit 1
}

rc=0

# default and slow tiers: a declared `jobdesk test` per batch; it waits for the batch's verdicts before the next batch is sent
# shellcheck disable=SC2086
set -- $files
while [ $# -gt 0 ]; do
	batch=
	n=0
	while [ $# -gt 0 ] && [ "$n" -lt "$CHUNK" ]; do
		batch="${batch:+$batch }$1"
		shift
		n=$((n + 1))
	done
	if [ -n "$dry" ]; then
		echo "jobdesk test --why \"nightly full run, default and slow tiers (#736)\" $batch"
	else
		# shellcheck disable=SC2086
		jobdesk test --why "nightly full run, default and slow tiers (#736)" $batch ||
			echo "nightly: a batch of the default and slow tiers finished with failures (the ledger has the verdicts)" >&2
	fi
done

# timing tiers: one run per file, alone on this Mac (--alone), so nothing else of the queue shares the clock; batched like the above
# shellcheck disable=SC2086
set -- $timing
while [ $# -gt 0 ]; do
	ids=
	n=0
	while [ $# -gt 0 ] && [ "$n" -lt "$CHUNK" ]; do
		f=$1
		shift
		n=$((n + 1))
		why="nightly timing lane, alone (#736): $f"
		if [ -n "$dry" ]; then
			echo "jobdesk submit --alone --why \"$why\" -- $timing_cmd $f"
			continue
		fi
		# shellcheck disable=SC2086
		id=$(jobdesk submit --alone --why "$why" -- $timing_cmd "$f" | tail -1)
		case $id in
		'' | *[!0-9]*)
			echo "nightly: not submitted: $f" >&2
			rc=1
			;;
		*) ids="${ids:+$ids }$id" ;;
		esac
	done
	if [ -z "$dry" ] && [ -n "$ids" ]; then
		# shellcheck disable=SC2086
		jobdesk wait $ids || echo "nightly: a timing batch finished with failures (the ledger has the verdicts)" >&2
	fi
done
exit $rc
