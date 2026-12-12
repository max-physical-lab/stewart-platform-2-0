#!/bin/sh
# npm run bootstrap (#166): a fresh clone to a runnable test suite in one command. Prints each step.
#   1. uv sync --frozen        the locked Python environment (uv.lock)
#   2. npm ci                  the locked node modules (package-lock.json); then the push gate is checked to be on
#   3. built products          this checkout's are fresh: nothing to do. Else tools/products-fetch.sh takes the newest published copy (the
#                              public release `products`, sha256-checked, judged here); then the judge again. Still not fresh:
#                              tools/assets-pull.sh felix takes felix main's copy when it is fresh for this checkout (reachable, not
#                              stale, the lane free here); then the judge again.
#   4. still stale or absent   prints the judge's reasons and the one command that builds them (sh tools/run.sh 4 npm run assets: the
#                              8 stages, ~101 min on felix; run it there, or here with npm run assets).
# Exit 0: the suite is runnable on fresh products. 1: a step failed, or the products still need building (the command is printed).
set -u
cd "$(dirname "$0")/.." || exit 2

echo "bootstrap: uv sync --frozen"
uv sync --frozen || { echo "bootstrap: uv sync failed" >&2; exit 1; }
echo "bootstrap: npm ci"
npm ci --no-audit --no-fund || { echo "bootstrap: npm ci failed" >&2; exit 1; }
# The push gate is a git setting of the clone: npm ci's `prepare` writes it but swallows a failure, and ignore-scripts skips it (#750).
gate=$(git rev-parse --git-path hooks/pre-push 2>/dev/null)
if [ -n "$gate" ] && ! { [ -x "$gate" ] && grep -q 'jobdesk passed lint' "$gate"; }; then
  echo "bootstrap: the push gate is off in this clone: git config core.hooksPath is '$(git config --get core.hooksPath)', it must be tools/hooks" >&2
  exit 1
fi

fresh() { uv run python -m source.assetsfresh >/dev/null 2>&1; }
judge_reasons() { uv run python -m source.assetsfresh 2>&1 >/dev/null | sed 's/^/bootstrap:   /' >&2; }

if fresh; then
  echo "bootstrap: built products are fresh here: nothing to fetch"
else
  echo "bootstrap: built products are not fresh here: trying the newest published copy (tools/products-fetch.sh)"
  sh tools/products-fetch.sh || true
  if fresh; then
    echo "bootstrap: built products fetched from the public release and fresh for this checkout"
  else
    echo "bootstrap: built products are not fresh here: trying felix's copy (tools/assets-pull.sh felix)"
    sh tools/assets-pull.sh felix || true
    if fresh; then
      echo "bootstrap: built products fetched from felix and fresh for this checkout"
    else
      echo "bootstrap: felix's copy is not usable here (the reasons below); the products must be built:" >&2
      judge_reasons
      echo "bootstrap: build them with: sh tools/run.sh 4 npm run assets (about 101 min on felix)" >&2
      exit 1
    fi
  fi
fi
echo "bootstrap: ready. The push gate (pre-push hook) is on: commit, \`jobdesk lint\`, git push. Tests run after: npm run test:changed"
