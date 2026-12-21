#!/bin/sh
# npm run bootstrap (#166): a fresh clone to a runnable test suite in one command. Prints each step.
#   1. uv sync --frozen        the locked Python environment (uv.lock)
#   2. npm ci                  the locked node modules (package-lock.json); then the push gate is checked to be on
#   3. built products          this checkout's are fresh: nothing to do. Else tools/assets-pull.sh local takes a set this Mac already
#                              holds that the judge accepts (seconds, no ssh, no queue). Else tools/products-fetch.sh takes the newest
#                              published copy (the public release `products`, sha256-checked, judged here); then the judge again. Still not fresh:
#                              tools/assets-pull.sh felix takes felix main's copy when it is fresh for this checkout (reachable, not
#                              stale, the lane free here); then the judge again.
#   4. still stale or absent   stops, naming any build already in the queue. Products are built by `jobdesk deploy-build <sha>`, which puts
#                              the set where step 3 finds it; bootstrap builds nothing (#891: a from-scratch build is hours on one core).
# A copy that could not be judged (the judge crashed, a transfer failed) is an error, not a stale copy: the bootstrap stops there and builds
# nothing (#827).
# Exit 0: the suite is runnable on fresh products. 1: a step failed, or no fresh set exists (the judge's reasons are printed).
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
      # Never built here (#891): a full build is hours on one core inside a job sized for seconds. It is deploy-build's job.
      echo "bootstrap: no fresh set of built products for this checkout; bootstrap does not build them" >&2
      judge_reasons
      building=$("${SP2_JOBDESK:-$HOME/.local/bin/jobdesk}" board 2>/dev/null | grep -E '\] (deploy-build |deploy-prepare .*--build-assets)' | head -3)
      [ -z "$building" ] || printf 'bootstrap: builds in the queue; if one is for this commit, `jobdesk wait <id>` and run this again:\n%s\n' "$building" >&2
      echo "bootstrap: to build them: push the commit, \`jobdesk deploy-build $(git rev-parse HEAD 2>/dev/null)\`, and run this again when it ends" >&2
      exit 1
    fi
  fi
fi
echo "bootstrap: ready. The push gate (pre-push hook) is on: commit, \`sh tools/ship.sh\` (merge queue). A manual main push still needs \`jobdesk lint\` first. Tests run after: npm run test:changed"
