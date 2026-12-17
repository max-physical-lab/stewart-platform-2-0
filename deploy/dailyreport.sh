#!/bin/sh
# deploy/dailyreport.sh: the daily report with no agent online.
#
#   --install            copy this script to $WORK, render the launchd job from deploy/launchd/ and load it (run once, then after changes)
#   --submit [auto|manual]  (launchd runs `--submit auto` at 07:10 local; no argument = manual) only hands the run to jobdesk:
#                        `jobdesk submit -- sh <the copy in WORK> --run <trigger>`. jobdesk executes it.
#   --run auto|manual    the run itself (jobdesk runs this):
#     code     origin/main in a clone that shares this checkout's objects (the report needs git history; the working tree may be dirty)
#     inputs   felix's card/, links/ (the last two days) and dailyreport/ (history), read over ssh; oscar's agentbench index; oscar's own saved days
#     report   tools/dailyreport.py --save --state <scratch> --trigger <trigger>: the day's JSON and text files (every metric a number or "not measured")
#     output   the day's JSON and text files copied to felix's ~/sp2-state/dailyreport/ and kept on oscar in $WORK/saved/
#
# Exit codes (only a crash is non-zero): 0 saved; 1 the report crashed (its text names the error, the day is still written); 2 the copy to felix failed
# (the files are kept in $WORK/saved/). A missing input is never an exit code: its metric says "not measured: <why>" in the report.
# Days are local calendar days; the report records ran_at and the span it covers.
set -u

LABEL=com.stewart2.dailyreport
HOME_DIR=${HOME:?}
HERE=$(cd "$(dirname "$0")" && pwd)
REPO=${SP2_DAILYREPORT_REPO:-$HOME_DIR/project/max-physical-lab/stewart-platform-2-0}
WORK=${SP2_DAILYREPORT_WORK:-$HOME_DIR/.local/state/dailyreport}
FELIX=${SP2_DAILYREPORT_FELIX:-felix}
AGENTBENCH=${SP2_DAILYREPORT_AGENTBENCH:-$HOME_DIR/sp2-state/agentbench/index.jsonl}
CODE_OVERRIDE=${SP2_DAILYREPORT_CODE:-} # a checkout to run instead of origin/main (testing an unlanded change)
SCRIPT="$WORK/dailyreport.sh"
PLIST="$HOME_DIR/Library/LaunchAgents/$LABEL.plist"

# The script the scheduled job runs is always the copy in $WORK, so the job does not depend on which checkout is in place.
keep_copy() {
	mkdir -p "$WORK"
	cmp -s "$0" "$SCRIPT" || cp "$0" "$SCRIPT"
}

case "${1:-}" in
--install)
	keep_copy
	mkdir -p "$HOME_DIR/Library/LaunchAgents" "$WORK"
	sed "s|@HOME@|$HOME_DIR|g; s|@WORK@|$WORK|g" "$HERE/launchd/$LABEL.plist.in" >"$PLIST"
	launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null
	launchctl bootstrap "gui/$(id -u)" "$PLIST" && echo "installed $PLIST (runs $SCRIPT --submit auto at 07:10 local)"
	exit $?
	;;
--submit)
	keep_copy
	exec jobdesk submit --why "daily report (${2:-manual})" -- /bin/sh "$SCRIPT" --run "${2:-manual}"
	;;
--run)
	trigger=${2:-manual}
	;;
"")
	keep_copy
	exec jobdesk submit --why "daily report (manual)" -- /bin/sh "$SCRIPT" --run manual
	;;
*)
	echo "usage: dailyreport.sh [--install | --submit [auto|manual] | --run auto|manual]" >&2
	exit 64
	;;
esac

mkdir -p "$WORK"
if ! mkdir "$WORK/lock" 2>/dev/null; then
	echo "dailyreport: another run holds $WORK/lock; this one exits" >&2
	exit 0
fi
trap 'rmdir "$WORK/lock" 2>/dev/null' EXIT

# Credentials: launchd does not read ~/.zshenv; the report's GitHub sweep needs GH_TOKEN. The token is loaded here, never on a command line.
if [ -f "$HOME_DIR/.secrets/gh-token.env" ]; then
	set -a
	. "$HOME_DIR/.secrets/gh-token.env"
	set +a
fi

DATE=$(date +%Y-%m-%d)
CLONE="$WORK/clone"
IN="$WORK/state"
SAVED="$WORK/saved"
NOTES="$WORK/notes.txt"
: >"$NOTES"
note() { echo "fetch: $*" >>"$NOTES"; }

# 1. code: a clone of this checkout's objects, moved to origin/main
if [ ! -d "$CLONE/.git" ]; then
	git clone -q --shared "$REPO" "$CLONE" 2>>"$WORK/git.log" || note "clone of $REPO failed (see $WORK/git.log)"
	origin=$(git -C "$REPO" remote get-url origin 2>/dev/null)
	[ -n "$origin" ] && git -C "$CLONE" remote set-url origin "$origin"
fi
if ! { git -C "$CLONE" fetch -q origin main && git -C "$CLONE" checkout -q -f --detach origin/main; } 2>>"$WORK/git.log"; then
	note "origin/main not fetched (see $WORK/git.log): the report runs on the clone's last fetched code"
fi
CODE=${CODE_OVERRIDE:-$CLONE}

# 2. inputs: felix's state, read only; oscar's agentbench index; oscar's own saved days (kept if felix's copy is missing)
rm -rf "$IN"
mkdir -p "$IN/agentbench" "$IN/dailyreport"
if ssh -o BatchMode=yes -o ConnectTimeout=20 "$FELIX" 'cd ~/sp2-state && { find card dailyreport -maxdepth 1 -type f -name "*.json"; find links -maxdepth 1 -type f -name "link-*.jsonl" -mtime -2; } | tar -cf - -T -' >"$WORK/inputs.tar" 2>>"$WORK/ssh.log" && tar -xf "$WORK/inputs.tar" -C "$IN" 2>>"$WORK/ssh.log"; then
	:
else
	note "felix's card/, links/, dailyreport/ not copied from $FELIX (see $WORK/ssh.log)"
fi
if [ -f "$AGENTBENCH" ]; then
	cp "$AGENTBENCH" "$IN/agentbench/index.jsonl"
else
	note "no agentbench index at $AGENTBENCH"
fi
if [ -d "$SAVED" ]; then
	for f in "$SAVED"/*.json; do
		[ -f "$f" ] && [ ! -f "$IN/dailyreport/$(basename "$f")" ] && cp "$f" "$IN/dailyreport/"
	done
fi

# 3. the report
cd "$CODE" 2>/dev/null || note "no checkout to run the report from (see $WORK/git.log)"
uv run --quiet python -I tools/dailyreport.py --save --state "$IN" --trigger "$trigger" >"$WORK/report.out" 2>"$WORK/report.err"
rc=$?
if [ "$rc" -ne 0 ] || [ ! -f "$IN/dailyreport/$DATE.txt" ]; then
	echo "dailyreport: the report crashed (rc $rc; see $WORK/report.err): no metric numbers for $DATE" >>"$NOTES"
	cp "$NOTES" "$IN/dailyreport/$DATE.txt"
	crashed=1
else
	cat "$NOTES" >>"$IN/dailyreport/$DATE.txt"
	crashed=0
fi

# 4. output: kept on oscar, then copied to felix
mkdir -p "$SAVED"
FILES="$DATE.txt $( [ -f "$IN/dailyreport/$DATE.json" ] && echo "$DATE.json" )"
for f in $FILES; do cp "$IN/dailyreport/$f" "$SAVED/$f"; done
if tar -cf - -C "$IN/dailyreport" $FILES |
	ssh -o BatchMode=yes -o ConnectTimeout=20 "$FELIX" 'mkdir -p ~/sp2-state/dailyreport && tar -xf - -C ~/sp2-state/dailyreport'; then
	echo "dailyreport: $DATE ($trigger) saved on $FELIX:~/sp2-state/dailyreport/ and in $SAVED/"
else
	echo "dailyreport: $DATE NOT copied to $FELIX (kept in $SAVED/)" >&2
	exit 2
fi
[ "$crashed" -eq 0 ] || exit 1
exit 0
