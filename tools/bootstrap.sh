#!/bin/sh
# npm run bootstrap (#166): a fresh clone to a runnable test suite in one command. Prints each step.
#   1. uv sync --frozen        the locked Python environment (uv.lock)
#   2. npm ci                  the locked node modules (package-lock.json); then the push gate is checked to be on
#   3. built products          this checkout's are fresh: nothing to do. Else tools/assets-pull.sh local takes a set this Mac already
#                              holds that the judge accepts (seconds, no ssh, no queue). Else tools/products-fetch.sh takes the newest
#                              published copy (the public release `products`, sha256-checked, judged here); then the judge again. Still not fresh:
#                              tools/assets-pull.sh felix takes felix main's copy when it is fresh for this checkout (reachable, not
#                              stale, the lane free here); then the judge again.
#   4. still stale or absent   builds them here (npm run assets, in this Mac's queue). A stage this machine already made from the same
#                              inputs is copied, not made again (source/kept.py: build, motion space, balance caps, clearance, ball lag,
#                              delivery); made from scratch the chain takes tens of minutes.
# A copy that could not be judged (the judge crashed, a transfer failed) is an error, not a stale copy: the bootstrap stops there and builds
# nothing (#827).
# Exit 0: the suite is runnable on fresh products. 1: a step failed (the judge's reasons are printed).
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

stop() { echo "bootstrap: $1; nothing more is fetched or built" >&2; exit 1; }
judge_reasons() { printf '%s\n' "$said" | sed 's/^/bootstrap:   /' >&2; }
fresh() {  # 0 fresh, 1 stale (the reasons kept in $said); any other status is the judge crashing (source/assetsfresh.py): stop
  said=$(uv run python -m source.assetsfresh 2>&1 >/dev/null); rc=$?
  case $rc in 0 | 1) return "$rc" ;; esac
  judge_reasons
  stop "the freshness judge gave no verdict (status $rc)"
}
not_judged() { [ "$1" -ne 73 ] || stop "$2's copy was not judged (see above)"; }  # assets-pull.sh's 73

if fresh; then
  echo "bootstrap: built products are fresh here: nothing to fetch"
else
  echo "bootstrap: built products are not fresh here: looking on this Mac (tools/assets-pull.sh local)"
  sh tools/assets-pull.sh local; not_judged $? "this Mac"
  if ! fresh; then
    echo "bootstrap: none here: trying the newest published copy (tools/products-fetch.sh)"
    sh tools/products-fetch.sh || true
  fi
  if fresh; then
    echo "bootstrap: built products taken, fresh for this checkout"
  else
    echo "bootstrap: built products are not fresh here: trying felix's copy (tools/assets-pull.sh felix)"
    sh tools/assets-pull.sh felix; not_judged $? felix
    if fresh; then
      echo "bootstrap: built products fetched from felix and fresh for this checkout"
    else
      echo "bootstrap: felix's copy is not usable here either: building the products (stages made before on this machine are copied)"
      sh tools/lane.sh -m 3.5 4 npm run assets || { echo "bootstrap: npm run assets failed" >&2; exit 1; }
      if ! fresh; then
        echo "bootstrap: the products are still not fresh after the build:" >&2
        judge_reasons
        exit 1
      fi
    fi
  fi
fi
echo "bootstrap: ready. The push gate (pre-push hook) is on: commit, \`jobdesk lint\`, git push. Tests run after: npm run test:changed"
