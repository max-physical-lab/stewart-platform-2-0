#!/bin/sh
# npm run test:changed [-- <base | a..b> [paths…] [--depth n]]: rule 8's merge gate.
# Every node test (node --test, ~4 s, beside the rest) and the pytest files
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
# --remote (the default; --local or SP2_LOCAL=1 opts out): the heavy lane (felix is retired): the test files that are not marked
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
remote=0
auto=1
for a in "$@"; do shift; case $a in --remote) remote=1 ;; --local) auto=0; SP2_LOCAL=1; export SP2_LOCAL ;; *) set -- "$@" "$a" ;; esac; done
# The cloud is available (key, day budget; tools/lane-remote.sh --available): the non-timing files go there (a box is booted when none is up); --local or SP2_LOCAL=1 keeps them here.
[ $remote -eq 1 ] || [ $auto -eq 0 ] || [ -n "${SP2_LOCAL:-}" ] || ! bash tools/lane-remote.sh --available || remote=1
files=$(uv run python -m source.affected --why "$@") || exit
rfiles= rlog= rpid= rpy=0
if [ $remote -eq 1 ]; then
  timing=; [ -z "$files" ] || timing=$(grep -l 'mark\.timing' $files 2>/dev/null || :)
  for f in $files; do case " $timing " in *" $f "*) ;; *) rfiles="$rfiles $f" ;; esac; done
  files=$timing
  if [ -n "$rfiles" ]; then
    rn=$(printf '%s\n' $rfiles | grep -c .); [ "$rn" -le 16 ] || rn=16
    rlog=$(mktemp)
    bash tools/cloud-run.sh --up --allow-tests -w "$rn" @work \
      "uv run pytest -q -m 'not slow and not timing' -n \$SP2_WORKERS --dist worksteal$rfiles" >"$rlog" 2>&1 &
    rpid=$!
  fi
fi
log=$(mktemp)
node --test --test-concurrency=2 tests/*.test.mjs >"$log" 2>&1 &
node=$!
n=$(printf '%s\n' $files | grep -c .)
t0=$(date +%s)
py=0 w=1 lane=
[ "$n" -le 3 ] || w=2
# A file whose process loads a machine model (GBs) goes through the lane; the others (~100 MB) beside it.
# -m GB: the heaviest of the files' measured process-tree peaks (tools/test-gb.txt), else the lane's default.
gb=$(for f in $files; do awk -v f="$f" '$1 == f { print $2 }' tools/test-gb.txt; done | sort -rn | head -n 1)
uv run python -m source.affected --heavy $files && lane="sh tools/lane.sh ${gb:+-m $gb} $w"
if [ "$n" -gt 3 ]; then
  $lane uv run pytest -q -n 2 --dist worksteal $files || py=$?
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
  if [ $rpy -eq 69 ]; then  # tools/cloud-run.sh's "no box": no key, AWS down, boot, door or ship failed. The gate does not fail on that
    tail -n 3 "$rlog" >&2
    echo "test:changed: the cloud box was not available; the non-timing files run here" >&2
    rm -f "$rlog"; rlog=$(mktemp); rpy=0
    rw=1; [ "$rn" -le 3 ] || rw=2
    rlane=; SP2_LOCAL=1 uv run python -m source.affected --heavy $rfiles && rlane="sh tools/lane.sh $rw"
    export SP2_LOCAL=1
    if [ "$rn" -gt 3 ]; then $rlane uv run pytest -q -m 'not slow and not timing' -n 2 --dist worksteal $rfiles >"$rlog" 2>&1 || rpy=$?
    else $rlane uv run pytest -q -m 'not slow and not timing' $rfiles >"$rlog" 2>&1 || rpy=$?; fi
  fi
  if [ $rpy -eq 0 ] || [ $rpy -eq 5 ]; then tail -n 3 "$rlog"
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
