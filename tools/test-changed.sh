#!/bin/sh
# npm run test:changed [-- <base | a..b> [paths…] [--depth n]]: rule 8's push gate.
# Every node test (tools/node-test.sh: node --test with hwc's resolver, ~4 s, beside the rest) and the pytest files
# within --depth (default 2, source/affected.py DEPTH: the changed test files, the ones that import or
# name a changed file, and the ones that import those) of what changed since <base> (default: where HEAD left
# origin/main, uncommitted changes and untracked files included; a..b: what b
# brought), chosen by source/affected.py. pytest runs its default tier (-m 'not
# slow', pyproject.toml): one process for up to 3 files, else -n 2, in the lane
# (tools/lane.sh) when one of them loads a machine model (source/affected.py
# --heavy), beside it otherwise. Passing, the build products (web/assets,
# cad/out) are recorded as tested: the next run selects the tests of any
# rebuilt since. A change under firmware/g474 also runs its C unit tests (make -C firmware/g474 test), and a failure fails the gate.
#
#   npm run test:changed                      # this branch against origin/main
#   npm run test:changed -- HEAD^             # the last commit (a merge: what it brought)
#   npm run test:changed -- HEAD rig JSON (generated in web/assets/) --depth 1
set -u
cd "$(git rev-parse --show-toplevel)" || exit
. tools/plat.sh
for a in "$@"; do shift; case $a in --local) SP2_LOCAL=1; export SP2_LOCAL ;; *) set -- "$@" "$a" ;; esac; done
files=$(uv run python -m source.affected --why "$@") || exit
n=$(printf '%s\n' $files | grep -c .)
# Queued whole (`jobdesk run -- npm run test:changed`) the task has one core and the files run one after another in that one task
# (143 files: 45 min on a node with idle cores, #778). The queue's split is one task per file, and nothing can be submitted from
# inside a task, so the command is handed back. 8: under that a serial run is about 3 min (19 s a file, that run's mean).
if [ -n "${JOBDESK_TASK:-}" ] && [ "${SP2_WORKERS:-1}" -lt 2 ] && [ "$n" -gt 8 ]; then
  echo "test:changed: $n pytest files would run one after another on this task's one core. Submit one task per file, from your checkout:" >&2
  # What this script does beside the files goes in the same chain (.jobdesk.toml): the C unit tests when the change selects them
  # (or the selection cannot be read), the asset judge, and the tested stamp last, so it is written only when all passed.
  sel=0
  uv run python -m source.affected --c-units "$@" || sel=$?
  cu=
  [ "$sel" -eq 1 ] || cu=" && jobdesk fw-test"
  echo "  jobdesk test \$(uv run python -m source.affected $*) tests/*.test.mjs$cu && jobdesk assets-fresh && jobdesk tested" >&2
  exit 64
fi
# Stale assets (a CAD input newer than the build, a firmware change since delivery JSON) fail the gate, with the one fix, when a
# selected file loads a machine model. The selection still runs: the light tests are judged, and each model-loading test refuses
# on its own with the same judge's line (tests/built.py), so the run's failed files carry the model tests to the next run.
# --heavy: 0 a machine model is loaded, 1 none is, 2 the selection could not be read: the gate fails before any test runs.
hv=1
if [ -n "$files" ]; then uv run python -m source.affected --heavy $files; hv=$?; fi
stale=0
case $hv in
  0) uv run python -m source.assetsfresh || stale=1 ;;
  1) ;;
  *) echo "test:changed: source.affected --heavy failed (exit $hv): which files load a machine model is unknown: failed" >&2; exit 1 ;;
esac
log=$(mktemp)
sh tools/node-test.sh --test-concurrency=2 tests/*.test.mjs >"$log" 2>&1 &
node=$!
t0=$(date +%s)
py=0 w=1 lane=
[ "$n" -le 3 ] || w=2
# A file whose process loads a machine model (GBs) goes through the lane; the others (~100 MB) beside it.
# -m GB: the heaviest of the files' measured process-tree peaks (tools/test-gb.txt), else the lane's default.
gb=$(for f in $files; do awk -v f="$f" '$1 == f { print $2 }' tools/test-gb.txt; done | sort -rn | head -n 1)
# Every pytest goes through tools/run.sh: from oscar (the laptop in use) it runs on felix (heavy work lives there; a light file is a 0.5 GB job).
lane="sh tools/run.sh -m 0.5 $w"
[ "$hv" -eq 0 ] && lane="sh tools/run.sh ${gb:+-m $gb} $w"
# A selection of more than 3 files runs one pytest with -n workers (above): its whole process tree is measured, not a file's. The push
# selection's tree peaked at 6.94 GB RSS on felix with 2 workers (2026-12-02, #85: 6.94 GB against the 2.8 GB
# declared). Per worker: 6.94 / 2 = 3.47 GB, +15 % margin, rounded up to 4 GB. The lane admits what is declared (-m × workers), so the
# declaration is at least 4 GB a worker: the lane then holds the room the run really takes. Re-measure (jobdesk's `held` on the finished task) and change here.
SELECTION_GB=4
[ "$n" -le 3 ] || lane="sh tools/run.sh -m $(awk -v a="${gb:-0.5}" -v b="$SELECTION_GB" 'BEGIN { print (a > b ? a : b) }') $w"
if [ "$n" -gt 3 ]; then
  $lane sh -c 'sh tools/pytest-run.sh -q -n "${SP2_WORKERS:-2}" --dist worksteal "$@"' pytest $files || py=$?  # (the lane may grant fewer: inside a lane job)
  # 76: the lane says two workers can never fit this machine (memory outside the lane); one worker is the same gate, slower
  if [ $py -eq 76 ] && [ -n "$lane" ]; then
    echo "test:changed: 2 workers never fit here, rerunning with 1" >&2
    py=0; sh tools/run.sh ${gb:+-m $gb} 1 sh tools/pytest-run.sh -q $files || py=$?
  fi
elif [ "$n" -gt 0 ]; then
  $lane sh tools/pytest-run.sh -q $files || py=$?
fi
# 5: nothing ran. Passes only when that is the truth here too: collecting the same files exits 5 as well (every selected test in the
# slow tier). 0 means there were tests to run; 4 (a selected file or id not found) or 2 (a collection error) under xdist also
# reads "no tests ran", rc 5 (11-30: a file renamed mid-run took all 322 files' tests with it and the gate printed exit 0).
if [ $py -eq 5 ]; then
  uv run pytest -q --co $files >/dev/null 2>&1 && co=0 || co=$?
  if [ $co -eq 5 ]; then
    py=0
  else
    echo "test:changed: pytest ran nothing; collecting the $n files here exits $co (0: tests to run, 4: a path not found, 2: a collection error): failed" >&2
  fi
fi
nd=0
wait $node || nd=$?
[ $nd -eq 0 ] && grep -E '^ℹ (tests|fail) ' "$log" || cat "$log"
rm -f "$log"
echo "test:changed: $n pytest files in $(($(date +%s) - t0)) s (exit $py), node --test (exit $nd)" >&2
# The G474 core's C unit tests (firmware/g474, plain C, no pytest) when a file under it changed, or every test is named: the same gate
cu=0
uv run python -m source.affected --c-units "$@" || sel=$?
case ${sel:-0} in
  0) make -s -C firmware/g474 test || cu=$?
     echo "test:changed: G474 C unit tests (make -C firmware/g474 test) exit $cu" >&2 ;;
  1) ;;  # not selected: no firmware change, no whole-suite run
  *) echo "test:changed: source.affected --c-units failed (exit ${sel}): the C unit tests cannot be selected: failed" >&2
     cu=$sel ;;
esac
# CI's push gate keeps its place between runs (SP2_TESTS_STATE, tests.yml): the commit covered, the test files that failed in it,
# and the C unit result. Recorded on a red run too; no pytest report, no state (the next run covers this range again).
if [ -n "${SP2_TESTS_STATE:-}" ]; then
  rec=${SP2_JUNIT:?}; [ "$n" -gt 0 ] || rec=
  # pytest's verdict must be one its report explains (0 passed, 1 failed tests): 2-5 (interrupted, internal error, usage, none collected)
  # leave a report with no failing case, and recording it would skip this range
  if [ "$n" -gt 0 ] && [ "$py" -gt 1 ]; then echo "test:changed: pytest exit $py: the push gate's state is not recorded (the next run covers this range again)" >&2; exit 1; fi
  uv run python -m source.affected --record "$SP2_TESTS_STATE" "$rec" "$cu" || { echo "test:changed: the push gate's state is not recorded: failed" >&2; exit 1; }
fi
[ $stale -eq 0 ] || { echo "test:changed: the built assets are stale (above): the gate fails until they are rebuilt" >&2; exit 1; }
[ $py -eq 0 ] && [ $nd -eq 0 ] && [ $cu -eq 0 ] || exit 1
uv run python -m source.affected --stamp
