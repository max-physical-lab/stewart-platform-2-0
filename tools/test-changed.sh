#!/bin/sh
# npm run test:changed [-- <base | a..b> [paths…] [--depth n]]: rule 8's merge gate.
# Every node test (tools/node-test.sh: node --test with hwc's resolver, ~4 s, beside the rest) and the pytest files
# within --depth (default 1: the changed test files and the ones that import or
# name a changed file) of what changed since <base> (default: where HEAD left
# origin/main, uncommitted changes and untracked files included; a..b: what b
# brought), chosen by source/affected.py. pytest runs its default tier (-m 'not
# slow', pyproject.toml): one process for up to 3 files, else -n 2, in the lane
# (tools/lane.sh) when one of them loads a machine model (source/affected.py
# --heavy), beside it otherwise. Passing, the build products (web/assets,
# cad/out) are recorded as tested: the next run selects the tests of any
# rebuilt since.
#
# A cloud run that did not happen (budget spent, a ship or transport failure, AWS not answering) fails the gate with the cause and the command to
# retry; it never moves the pytest files onto this laptop. The one exception is no cloud key at all, for at most SP2_LOCAL_MAX_FILES (20) files.
#
# The cloud job is a gate: lane priority 0 on the box (before the batch's jobs when memory is short), memory per process from the peaks earlier
# runs measured (tools/cloud_mem.py; a gate's workers once died of memory beside a full batch), and its own peak is learned for the next run.
#
# --remote (opt-in: the flag, or SP2_CLOUD=1; the default is this machine's lane): the test files that are not marked
# `timing` (RTF or wall time, oscar only) run on the AWS box (tools/cloud-run.sh
# @work: HEAD + the working tree; the warm lane of tools/cloud-up.sh when it is up,
# else a box of its own for this call) at the same time as the timing ones and the
# node tests here. Needs the AWS credentials; nothing is stamped as tested unless
# both halves pass. A failing remote pytest keeps its whole log in design/out/gate/<UTC stamp>-remote.log (the path is printed).
#
#   npm run test:changed                      # this branch against origin/main
#   npm run test:changed -- --remote          # the non-timing files on the cloud box
#   npm run test:changed -- HEAD^             # the last commit (a merge: what it brought)
#   npm run test:changed -- HEAD web/assets/rig.json --depth 2
set -u
cd "$(git rev-parse --show-toplevel)" || exit
. tools/plat.sh  # (it also normalizes the opt-in switches: SP2_CLOUD=0 is off)
remote=0
auto=1
for a in "$@"; do shift; case $a in --remote) remote=1 ;; --local) auto=0; SP2_LOCAL=1; export SP2_LOCAL ;; *) set -- "$@" "$a" ;; esac; done
# The cloud is opt-in (user, 2026-10-23): only --remote, or SP2_CLOUD=1 when it is available (key, budget; tools/lane-remote.sh --available:
# 0 yes, 2 no key, 3 the budget is spent), sends the non-timing files there (a box is booted when none is up); otherwise they run here, in
# the lane. --local or SP2_LOCAL=1 keeps them here even then. A spent budget is NOT a reason to run them on this laptop (below).
av=0
if [ $remote -eq 0 ] && [ $auto -eq 1 ] && [ -n "${SP2_CLOUD:-}" ] && [ -z "${SP2_LOCAL:-}" ]; then bash tools/lane-remote.sh --available; av=$?; [ $av -ne 0 ] && [ $av -ne 3 ] || remote=1; fi
# 00 §13 X2: a CAD input newer than the built assets (or no build at all) fails the gate here, with the one fix; it never defers the plant tests
uv run python -m source.assetsfresh || exit 1
files=$(uv run python -m source.affected --why "$@") || exit
if [ $av -eq 2 ] && [ -n "$files" ] && [ "$(printf '%s\n' $files | grep -c .)" -gt "${SP2_LOCAL_MAX_FILES:-20}" ]; then  # no cloud key: a few files run here, a pile does not
  echo "test:changed: there is no cloud key here and $(printf '%s\n' $files | grep -c .) pytest files are selected (more than ${SP2_LOCAL_MAX_FILES:-20}); not running them on this laptop. Run them here on purpose: SP2_LOCAL=1 npm run test:changed" >&2
  exit 1
fi
rfiles= rlog= rpid= rpy=0
if [ $remote -eq 1 ]; then
  timing=; [ -z "$files" ] || timing=$(grep -l 'mark\.timing' $files 2>/dev/null || :)
  for f in $files; do case " $timing " in *" $f "*) ;; *) rfiles="$rfiles $f" ;; esac; done
  files=$timing
  if [ -n "$rfiles" ]; then
    rn=$(printf '%s\n' $rfiles | grep -c .); rw=$rn; [ "$rw" -le 16 ] || rw=16
    rlog=$(mktemp)
    if [ $av -eq 3 ]; then  # the budget is spent: the timing files and node tests still run here, the rest is refused, not moved onto this laptop
      echo "test:changed: the cloud budget is spent (raise it: sh tools/cloud-budget.sh set <$>) (CLOUD_CAP); the $rn non-timing pytest files are NOT run on this laptop. Run them here on purpose: SP2_LOCAL=1 npm run test:changed" >&2
      rpy=1
    else
      # -v: each test's worker and order in the kept log (an order-dependent failure under worksteal is then a list to
      # replay in one process, not a guess: tests/test_host_catch_live.py failed once that way, 2026-10-20, never again)
      bash tools/cloud-run.sh --up --allow-tests --lane-prio 0 -w "$rw" @work \
        "uv run pytest -v -m 'not slow and not timing' -n \$SP2_WORKERS --dist worksteal$rfiles" >"$rlog" 2>&1 &
      rpid=$!
      # X8: queued on the box past 10 min while felix has room: the gate goes to felix (tools/gate_reroute.py; its reason is printed)
      uv run --no-project python tools/gate_reroute.py "$rlog" "$rpid" "$rw" ${gb:+-m $gb} $rfiles >/dev/null &
    fi
  fi
fi
log=$(mktemp)
sh tools/node-test.sh --test-concurrency=2 tests/*.test.mjs >"$log" 2>&1 &
node=$!
n=$(printf '%s\n' $files | grep -c .)
t0=$(date +%s)
py=0 w=1 lane=
[ "$n" -le 3 ] || w=2
# A file whose process loads a machine model (GBs) goes through the lane; the others (~100 MB) beside it.
# -m GB: the heaviest of the files' measured process-tree peaks (tools/test-gb.txt), else the lane's default.
gb=$(for f in $files; do awk -v f="$f" '$1 == f { print $2 }' tools/test-gb.txt; done | sort -rn | head -n 1)
# Every pytest goes through tools/run.sh: from oscar (the laptop in use) it runs on felix (heavy work lives there; a light file is a 0.5 GB job).
lane="sh tools/run.sh -m 0.5 $w"
uv run python -m source.affected --heavy $files && lane="sh tools/run.sh ${gb:+-m $gb} $w"
if [ "$n" -gt 3 ]; then
  $lane uv run pytest -q -n 2 --dist worksteal $files || py=$?
  # 76: the lane says two workers can never fit this machine (memory outside the lane); one worker is the same gate, slower
  if [ $py -eq 76 ] && [ -n "$lane" ]; then
    echo "test:changed: 2 workers never fit here, rerunning with 1" >&2
    py=0; sh tools/run.sh ${gb:+-m $gb} 1 uv run pytest -q $files || py=$?
  fi
elif [ "$n" -gt 0 ]; then
  $lane uv run pytest -q $files || py=$?
fi
[ $py -ne 5 ] || py=0  # 5: nothing collected (every selected test in the slow tier)
nd=0
wait $node || nd=$?
[ $nd -eq 0 ] && grep -E '^ℹ (tests|fail) ' "$log" || cat "$log"
rm -f "$log"
if [ -n "$rpid" ]; then
  wait $rpid || rpy=$?
  if [ -f "$rlog.rerouted" ]; then  # X8: the box's wait outlasted the threshold while felix had room: the files run there
    rm -f "$rlog.rerouted"; rpy=0
    fl=; [ "$rn" -le 3 ] || fl="-n 2 --dist worksteal"
    sh tools/run.sh ${gb:+-m $gb} "$rw" uv run pytest -v -m 'not slow and not timing' $fl $rfiles >"$rlog" 2>&1 || rpy=$?
  fi
  # the peak memory the box measured for these files (a `@@SP2 peak_gb` line ends the job's log) is what the next gate is charged
  ! grep -q '^@@SP2 peak_gb=' "$rlog" 2>/dev/null || uv run --no-project python tools/cloud_mem.py learn "pytest$rfiles" "$rlog" || :
  refused=0
  if [ $rpy -eq 69 ]; then  # tools/cloud-run.sh: no box for this call; its last `@@SP2 unavailable=<reason>` line says why
    reason=$(sed -n 's/^@@SP2 unavailable=//p' "$rlog" | tail -n 1)
    grep -v '^@@SP2' "$rlog" | tail -n 8 >&2  # the cause as the tools print it (cloud-ship's own last stderr line is in the failure line)
    # Only "there is no cloud on this machine" (no key) lets the non-timing files run here, and only a few of them. A spent budget, a
    # failed ship, a dropped link or AWS not answering is not that: 927 tests once ran on the laptop for 7 minutes after a failed upload.
    if [ "$reason" = nokey ] && [ "$rn" -le "${SP2_LOCAL_MAX_FILES:-20}" ]; then
      echo "test:changed: there is no cloud key here; the $rn non-timing files run here" >&2
      rm -f "$rlog"; rlog=$(mktemp); rpy=0
      rw=1; [ "$rn" -le 3 ] || rw=2
      rlane=; uv run python -m source.affected --heavy $rfiles && rlane="sh tools/lane.sh $rw"
      export SP2_LOCAL=1
      if [ "$rn" -gt 3 ]; then $rlane uv run pytest -v -m 'not slow and not timing' -n 2 --dist worksteal $rfiles >"$rlog" 2>&1 || rpy=$?
      else $rlane uv run pytest -q -m 'not slow and not timing' $rfiles >"$rlog" 2>&1 || rpy=$?; fi
    else
      refused=1; rpy=1
      echo "test:changed: the cloud run did not happen (${reason:-unknown}); the $rn non-timing pytest files are NOT run on this laptop." >&2
      echo "test:changed: retry the cloud: npm run test:changed -- --remote   (or run them here on purpose: SP2_LOCAL=1 npm run test:changed)" >&2
    fi
  fi
  [ $refused -eq 1 ] || bash -c '. tools/cloud-state.sh && gate_mem_learn "$1"' _ "$rlog" || :  # the gate's measured memory, for the next gates
  if [ $refused -eq 1 ]; then :
  elif [ $rpy -eq 0 ] || [ $rpy -eq 5 ]; then tail -n 3 "$rlog"
  else  # a failure: the whole pytest log (every E line) is kept; a terminal shows only its tail
    mkdir -p design/out/gate; keep=design/out/gate/$(date -u +%Y%m%dT%H%M%SZ)-remote.log
    cp "$rlog" "$keep"; cat "$rlog"
    echo "test:changed: the remote pytest log is kept in $keep" >&2
  fi
  rm -f "$rlog"
  [ $rpy -ne 5 ] || rpy=0
fi
echo "test:changed: $n pytest files in $(($(date +%s) - t0)) s (exit $py), node --test (exit $nd)${rfiles:+, $(printf '%s\n' $rfiles | grep -c .) non-timing on the cloud box (exit $rpy)}" >&2
[ $py -eq 0 ] && [ $nd -eq 0 ] && [ $rpy -eq 0 ] || exit 1
uv run python -m source.affected --stamp
