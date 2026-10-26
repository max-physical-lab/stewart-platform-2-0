#!/bin/sh
# npm run lint [-- --all] [-- --stamp-day]: the merge gate (CLAUDE.md rule 8). Static checks only: none of them imports
# the sim stack, so they run outside the lane (basedpyright peaks ~1.6 GB; the memory gate stops it if
# the machine is short).
#
#   ruff check .            zero hits, whole repo, 0.1 s (pyproject.toml [tool.ruff]: E9, F, B; no `ruff format`)
#   tsc -p tsconfig.json    zero errors, all of web/ (and the hwc modules it imports), 2–4 s (checkJs, @types/three 0.160 for the CDN's three)
#   basedpyright            no error beyond .basedpyright/baseline.json. A whole-repo run is 20 s idle and
#                           36 s at load 7 (413 files, 1.6 GB), so the default checks the .py files changed
#                           since the fork from origin/main (committed, staged, unstaged, untracked); --all
#                           (npm run lint:all) checks everything: before a sweep, or after changing a
#                           signature other files call. A fixed hit leaves the baseline when
#                           `uv run basedpyright --writebaseline` rewrites it.
#                           It runs with `--group rl` (torch, stable-baselines3: rl/ imports them), so lint is green on a fresh
#                           checkout; the first run installs the group (~1 GB).
#
#   closure-guard           fails if the diff vs the merge-base with origin/main touches (edits, moves, deletes) a file of the
#                           stamped closure union (~155 files: tools/closure-guard.py). A stamp day passes --stamp-day
#                           (`sh tools/lint.sh --stamp-day`, `npm run lint -- --stamp-day`): npm run assets re-run, law re-stamped.
#
# Every step runs, each is timed, the exit status is 1 if any failed. A new Python hit is fixed, not
# baselined: only a hit the checker gets wrong goes in as `# pyright: ignore[rule]` / `# noqa: Bxxx`, with why.
set -u
cd "$(dirname "$0")/.." || exit 2

all= stamp=
for a in "$@"; do
  case $a in --all) all=1 ;; --stamp-day) stamp=--stamp-day ;; *) echo "usage: sh tools/lint.sh [--all] [--stamp-day]" >&2; exit 2 ;; esac
done

failed=
step() { # step <name> <command …>
  name=$1; shift
  t0=$(date +%s)
  if "$@"; then r=ok; else r=FAILED; failed="$failed $name"; fi
  echo "lint: $name $r ($(($(date +%s) - t0)) s)" >&2
}

step ruff uv run ruff check . --output-format concise
# tsc resolves the pages' "hwc/…" imports through .hwc-web (gitignored), a link to hwc's browser modules (`uv run hwc path web`)
ln -sfn "$(uv run hwc path web)" .hwc-web
step tsc npx --no-install tsc -p tsconfig.json
step baseline uv run python tools/baseline_guard.py  # empty by rule (tools/baseline_guard.py)
# shellcheck disable=SC2086 — $stamp is empty or one flag
step closure-guard uv run python tools/closure-guard.py $stamp  # the stamped closure union is touched only on a stamp day

if [ -n "$all" ]; then
  step basedpyright uv run --group rl basedpyright
else
  base=$(git merge-base HEAD origin/main 2>/dev/null || echo HEAD)
  changed=$( { git diff --name-only --diff-filter=ACMR "$base" -- '*.py'; git ls-files --others --exclude-standard -- '*.py'; } | sort -u)
  if [ -z "$changed" ]; then
    echo "lint: basedpyright skipped: no .py changed since $(echo "$base" | cut -c1-8) (npm run lint:all checks everything)" >&2
  else
    # shellcheck disable=SC2086 — paths in this repo have no spaces
    step basedpyright uv run --group rl basedpyright $changed
  fi
fi

[ -z "$failed" ] || { echo "lint: failed:$failed" >&2; exit 1; }
