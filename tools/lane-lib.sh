# Sourced (`. tools/lane-lib.sh`, not run) by tools/lane.sh, tools/felix-lib.sh and tools/lanewatch.sh: the marks a lane job is found
# by, defined once here. No jq and no other tool: lanewatch runs as a launchd job.

# run_marker: the path every run worktree on felix starts with (felix-run.sh names it $run). A job's command lines hold it, so
# lanewatch's tree, felix-gc's sweep and felix-run's cleanup find the job by that text.
run_marker=/tmp/sp2-run-

# lane_mark: the $0 of the shell every lane job runs under (tools/lane.sh), so it is in that process's command line. Not a file.
lane_mark=${SP2_LANE_DIR:-/tmp/sp2-lane-gb}/job
