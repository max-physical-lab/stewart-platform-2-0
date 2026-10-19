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
#   npm run test:changed                      # this branch against origin/main
#   npm run test:changed -- HEAD^             # the last commit (a merge: what it brought)
#   npm run test:changed -- HEAD web/assets/rig.json --depth 2
set -u
cd "$(git rev-parse --show-toplevel)" || exit
files=$(uv run python -m source.affected --why "$@") || exit
log=$(mktemp)
node --test --test-concurrency=2 tests/*.test.mjs >"$log" 2>&1 &
node=$!
n=$(printf '%s\n' $files | grep -c .)
t0=$(date +%s)
py=0 w=1 lane=
[ "$n" -le 3 ] || w=2
# A file whose process loads a machine model (GBs) goes through the lane; the others (~100 MB) beside it.
uv run python -m source.affected --heavy $files && lane="sh tools/lane.sh $w"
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
echo "test:changed: $n pytest files in $(($(date +%s) - t0)) s (exit $py), node --test (exit $nd)" >&2
[ $py -eq 0 ] && [ $nd -eq 0 ] || exit 1
uv run python -m source.affected --stamp
