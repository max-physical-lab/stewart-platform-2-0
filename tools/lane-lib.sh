# Sourced (`. tools/lane-lib.sh`, not run) by tools/lane.sh, tools/where.sh (piped to ssh with it: the other Mac has no checkout
# of this version), tools/felix-lib.sh and tools/lanewatch.sh: the lane facts more than one of them reads, defined once here.
# No jq and no other tool beyond lockf: lanewatch runs as a launchd job, and where.sh runs on a Mac that may have only this file.

# run_marker: the path every run worktree on felix starts with (felix-run.sh names it $run). A lane job's command line holds
# it, so lanewatch's tree, felix-gc's sweep and felix-run's cleanup find the job by that text.
run_marker=/tmp/sp2-run-

# lane_slot_free <lock>: exit 0 when no process holds the slot lock <lock>. lockf -k creates a missing file, -t 0 never waits.
# $lockf_cmd: the lockf command word; unset, it is plat_lockf_cmd for the directory of the sourcing script (needs plat.sh sourced first).
# Darwin: lockf. Linux: the tools/lockf.sh shim (there is no lockf(1) there, and a bare 'lockf' would read every slot as held).
lane_slot_free() { ${lockf_cmd:-$(plat_lockf_cmd "$(dirname "$0")")} -k -s -t 0 "$1" true; }
