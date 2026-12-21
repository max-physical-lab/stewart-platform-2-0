#!/bin/sh
# sh tools/ship.sh: put this branch's commits on GitHub's merge queue (CLAUDE.md rule 8).
#
# The author side of the old `jobdesk land`: regenerate derived files and format, commit
# whatever that rewrites as its own commit, run the push gate locally (`jobdesk lint`, the
# early feedback the PR-head lint run used to give — on local compute, since GitHub-hosted
# runs are the org's budgeted resource), push the branch, open (or reuse) its pull request
# and enable auto-merge with the rebase method. The queue then judges the rebased stack
# with the required `lint` check; a red entry is removed from the queue, back here to fix
# and ship again. Nothing waits or polls GitHub: the merge is GitHub's to report.
#
# Prints the PR URL and exits 0 once queued. Exit 1: refused locally (a red local lint
# included), the message names the fix. Exit 75: GitHub or machinery failed (fetch, push,
# gh, jobdesk, commit), send it again.
set -u
cd "$(dirname "$0")/.." || exit 75

refuse() { echo "ship: $1" >&2; [ $# -lt 2 ] || echo "ship: fix: $2" >&2; exit 1; }
machinery() { echo "ship: $1" >&2; [ $# -lt 2 ] || echo "ship: $2" >&2; exit 75; }

branch=$(git symbolic-ref --short -q HEAD) || refuse "detached HEAD: no branch to push" "git switch <your-branch>"
[ "$branch" != main ] || refuse "on main: main only advances through the merge queue, never by a direct push" "git switch -c <name> origin/main"
command -v gh >/dev/null 2>&1 || machinery "gh (GitHub CLI) not found" "install it and run gh auth login, then ship again"
command -v jobdesk >/dev/null 2>&1 || machinery "jobdesk not found" "the local lint gate needs jobdesk; fix PATH, then ship again"

dirty=$(git status --porcelain)
[ -z "$dirty" ] || { printf 'ship: uncommitted changes ship cannot take:\n%s\n' "$dirty" >&2; refuse "commit them first (ship sends committed work only)"; }

git fetch origin --quiet || machinery "git fetch origin failed" "check the network and the origin remote, then ship again"
n=$(git rev-list --count origin/main..HEAD)
[ "$n" -gt 0 ] || refuse "no commits ahead of origin/main on $branch" "commit your work in this worktree first"
m=$(git rev-list --merges --count origin/main..HEAD)
[ "$m" -eq 0 ] || refuse "$m merge commit(s) on $branch: the queue rebases, merge commits have no place in it" "git pull --rebase origin main, then ship again"

# regen + format, the derived-file rewrite land used to do after its rebase (here, before the queue)
if ! out=$(sh tools/regen.sh 2>&1); then printf '%s\n' "$out" >&2; refuse "tools/regen.sh failed" "fix the generator, then ship again"; fi
if ! out=$(uv run ruff format -q . 2>&1); then printf '%s\n' "$out" >&2; machinery "ruff format failed" "check uv (uv run ruff --version), then ship again"; fi
if [ -n "$(git status --porcelain)" ]; then
  git add -A || machinery "git add failed"
  out=$(git commit -q -m "regen: derived files before merge queue" 2>&1) || { printf '%s\n' "$out" >&2; machinery "could not commit the regen+format output" "fix the commit error above, then ship again"; }
fi

# local push gate, before anything leaves this machine: a red lint refuses here (exit 1, nothing pushed),
# so the queue never spends a GitHub-hosted run on a tree the local gate already rejects
jobdesk lint; rc=$?
case $rc in
  0) ;;
  1) refuse "jobdesk lint failed (rc 1): the push gate is red on this tree" "fix the lint failures above, commit, then ship again (nothing was pushed)" ;;
  2) refuse "jobdesk lint could not judge this tree (rc 2)" "see the lint output above (usually: git fetch origin), then ship again (nothing was pushed)" ;;
  *) machinery "jobdesk lint ended rc=$rc" "check jobdesk (jobdesk board), then ship again" ;;
esac

if ! out=$(git push -u origin "$branch" 2>&1); then
  printf '%s\n' "$out" >&2
  machinery "git push failed" "if the branch diverged: git pull --rebase origin main, then ship again"
fi

state=$(gh pr view --json state --jq .state 2>/dev/null || true)
case $state in
  OPEN) url=$(gh pr view --json url --jq .url 2>/dev/null) || machinery "gh pr view failed" "check gh auth (gh auth status), then ship again" ;;
  MERGED | CLOSED) refuse "the pull request for $branch is $state" "start from a fresh branch off origin/main, or reopen the PR on GitHub" ;;
  *) out=$(gh pr create --fill 2>&1) || { printf '%s\n' "$out" >&2; machinery "gh pr create failed" "check gh auth (gh auth status), then ship again"; }
     url=$(gh pr view --json url --jq .url 2>/dev/null) || machinery "gh pr view failed" "check gh auth (gh auth status), then ship again" ;;
esac

if ! out=$(gh pr merge --auto --rebase 2>&1); then
  printf '%s\n' "$out" >&2
  machinery "could not enable auto-merge into the merge queue" "the queue needs allow_auto_merge and a merge-queue ruleset on main; ask the coordinator, then ship again"
fi

printf '%s\n' "$url"
exit 0
