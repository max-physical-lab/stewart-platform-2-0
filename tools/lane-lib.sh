# Sourced (`. tools/lane-lib.sh`, not run) by tools/felix-lib.sh and tools/felix-venv.sh: the mark a run worktree is found by, defined
# once here.

# run_marker: the path every run worktree on felix starts with (felix-run.sh names it $run). A job's command lines hold it, so
# felix-gc's sweep and felix-run's cleanup find the job by that text.
# SP2_RUN_MARKER: a test sandbox's own root (tests/test_felix_job.py Sandbox), so its sweep and its runs never touch another's /tmp/sp2-run-* (#602).
run_marker=${SP2_RUN_MARKER:-/tmp/sp2-run-}
