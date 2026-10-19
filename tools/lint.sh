#!/bin/sh
# npm run lint: the merge gate (CLAUDE.md rule 8). Static checks only: none of them imports the sim
# stack, so they run outside the lane (basedpyright peaks ~1.6 GB for ~20 s; the memory gate stops it
# if the machine is short).
#
#   ruff check .            zero hits (pyproject.toml [tool.ruff]: E9, F, B; no `ruff format`)
#   tsc -p tsconfig.json    zero errors (checkJs on web/, @types/three 0.160 for the CDN's three)
#   basedpyright            no error beyond .basedpyright/baseline.json (a fixed hit drops out of the
#                           baseline when `uv run basedpyright --writebaseline` rewrites it)
#
# All three run, each is timed, the exit status is 1 if any failed. A new Python hit is fixed, not baselined:
# only a hit the checker gets wrong goes in as `# pyright: ignore[rule]` / `# noqa: Bxxx` with its reason.
set -u
cd "$(dirname "$0")/.." || exit 2

failed=
step() { # step <name> <command …>
  name=$1; shift
  t0=$(date +%s)
  if "$@"; then r=ok; else r=FAILED; failed="$failed $name"; fi
  echo "lint: $name $r ($(($(date +%s) - t0)) s)" >&2
}

step ruff uv run ruff check . --output-format concise
step tsc npx --no-install tsc -p tsconfig.json
if [ -f .basedpyright/baseline.json ]; then
  step basedpyright uv run basedpyright
else
  echo "lint: basedpyright skipped: no .basedpyright/baseline.json yet (the final sweep of the lint audit writes it)" >&2
fi

[ -z "$failed" ] || { echo "lint: failed:$failed" >&2; exit 1; }
