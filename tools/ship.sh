#!/bin/sh
# sh tools/ship.sh: put this branch's commits on GitHub's merge queue (CLAUDE.md rule 8).
#
# The author side of the old `jobdesk land`: rebase onto origin/main, regenerate derived
# files and format, commit whatever that rewrites as its own commit, run the push gate
# locally (`jobdesk lint`, the early feedback the PR-head lint run used to give — on local
# compute, since GitHub-hosted runs are the org's budgeted resource; left out when a cloud
# machine ran it green on these very commits: source/cloudgreen.py), push the branch, open
# (or reuse) its pull request and enable auto-merge with the rebase method. The queue then
# judges the rebased stack with the required `lint` check; a red entry is removed from the
# queue, back here to fix and ship again. Nothing waits or polls GitHub: the merge is
# GitHub's to report. The rebase comes first so the local gate judges the same tree (and
# the same BASE ranges) the queue will: a local pass predicts the queue verdict, and a
# rebase conflict surfaces here, where it is cheap, instead of after a GitHub-hosted run.
#
# Then it runs the tests the branch reaches (source.affected --depth 2) and all page tests through `jobdesk test`,
# but for those that ran green before (source/cloudgreen.py):
# the queue checks lint only, so this is where a branch's red test is stopped before main. A reached file
# whose every test is a timing test goes through `jobdesk timing` (`jobdesk test` runs none of them: rc 5).
#
# Prints the PR URL and exits 0 once queued. Exit 1: refused locally (a red local lint or
# a red reached test included), the message names the fix. Exit 75: GitHub or machinery failed (fetch, push,
# gh, jobdesk, commit), send it again.
set -u
cd "${SHIP_ROOT:-$(dirname "$0")/..}" || exit 75
from_main=${SHIP_FROM_MAIN:-}
[ -z "$from_main" ] || rm -f "$0"  # main's copy, written to a temp file by the hand-over below
# not inherited by what ship runs: a test that runs ship.sh (tests/test_ship.py) would cd here and delete its own copy
unset SHIP_FROM_MAIN SHIP_ROOT

refuse() { echo "ship: $1" >&2; [ $# -lt 2 ] || echo "ship: fix: $2" >&2; exit 1; }
machinery() { echo "ship: $1" >&2; [ $# -lt 2 ] || echo "ship: $2" >&2; exit 75; }

branch=$(git symbolic-ref --short -q HEAD) || refuse "detached HEAD: no branch to push" "git switch <your-branch>"
[ "$branch" != main ] || refuse "on main: main only advances through the merge queue, never by a direct push" "git switch -c <name> origin/main"
command -v gh >/dev/null 2>&1 || machinery "gh (GitHub CLI) not found" "install it and run gh auth login, then ship again"
command -v jobdesk >/dev/null 2>&1 || machinery "jobdesk not found" "the local lint gate needs jobdesk; fix PATH, then ship again"

dirty=$(git status --porcelain)
[ -z "$dirty" ] || { printf 'ship: uncommitted changes ship cannot take:\n%s\n' "$dirty" >&2; refuse "commit them first (ship sends committed work only)"; }
[ -d node_modules ] || refuse "no node_modules in this checkout: the page tests cannot run" "npm run bootstrap, then ship again"

# The refs ship reads and no other: main, and this branch's cloud verdicts (source/cloudgreen.py). A fetch of all of origin fails when another
# worktree's fetch holds the lock of any one of its thousands of result branches.
git fetch origin --quiet "+refs/heads/main:refs/remotes/origin/main" "+refs/heads/cloud/green-$branch-*:refs/remotes/origin/cloud/green-$branch-*" ||
  machinery "git fetch origin failed" "check the network and the origin remote, then ship again"
# The queue judges with origin/main's rules, so ship must too: a branch cut before a ship.sh change still holds
# the old script, which would gate the branch on rules the queue no longer uses (#1784: a pre-ratchet copy passed
# locally, the queue then refused the module sizes). Hand over to main's copy, once.
if [ -z "$from_main" ] && ! git diff --quiet origin/main HEAD -- tools/ship.sh; then
  main_ship=$(mktemp "${TMPDIR:-/tmp}/ship.XXXXXX") || machinery "mktemp failed" "ship again"
  git show origin/main:tools/ship.sh >"$main_ship" || machinery "git show origin/main:tools/ship.sh failed" "ship again"
  echo "ship: this branch's tools/ship.sh is not origin/main's: shipping with main's" >&2
  SHIP_FROM_MAIN=1 SHIP_ROOT=$(pwd) exec sh "$main_ship"
fi
n=$(git rev-list --count origin/main..HEAD)
[ "$n" -gt 0 ] || refuse "no commits ahead of origin/main on $branch" "commit your work in this worktree first"
m=$(git rev-list --merges --count origin/main..HEAD)
[ "$m" -eq 0 ] || refuse "$m merge commit(s) on $branch: the queue rebases, merge commits have no place in it" "git pull --rebase origin main, then ship again"

# rebase onto origin/main before regen/lint, so the local gate judges the rebased tree the queue
# will judge (with BASE = its base_sha, not the merge-base). A conflict aborts the rebase, leaves
# the branch and tree exactly as they were, names the conflicting files and refuses (exit 1,
# nothing pushed) — resolving it is local work, not a bounced queue entry.
if ! out=$(git rebase origin/main 2>&1); then
  printf '%s\n' "$out" >&2
  conflicts=$(git diff --name-only --diff-filter=U)
  git rebase --abort 2>/dev/null || true
  [ -z "$conflicts" ] || printf 'ship: conflicting files (rebase aborted, branch restored, nothing pushed):\n%s\n' "$conflicts" >&2
  refuse "rebasing $branch onto origin/main conflicted" "resolve it by hand (git rebase origin/main, fix each conflict, git rebase --continue), commit, then ship again"
fi

# regen + format, the derived-file rewrite land used to do after its rebase (here, before the queue); then the
# local push gate, before anything leaves this machine: a red lint refuses here (exit 1, nothing pushed),
# so the queue never spends a GitHub-hosted run on a tree the local gate already rejects
# (a gate that ran green on these very commits in the cloud counts: the queue judges the rebased tree again).
# Green on this very tree, it has checked the derived files and the format too, and neither is made again here:
# in a new worktree that took 49 s of a ship (12-25), macOS checks each library of a new .venv when it is first loaded.
if uv run python -m source.cloudgreen lint "$branch" --tree; then rc=0; else
  if ! out=$(sh tools/regen.sh 2>&1); then printf '%s\n' "$out" >&2; refuse "tools/regen.sh failed" "fix the generator, then ship again"; fi
  if ! out=$(uv run ruff format -q . 2>&1); then printf '%s\n' "$out" >&2; machinery "ruff format failed" "check uv (uv run ruff --version), then ship again"; fi
  if [ -n "$(git status --porcelain)" ]; then
    git add -A || machinery "git add failed"
    out=$(git commit -q -m "regen: derived files before merge queue" 2>&1) || { printf '%s\n' "$out" >&2; machinery "could not commit the regen+format output" "fix the commit error above, then ship again"; }
  fi
  if uv run python -m source.cloudgreen lint "$branch"; then rc=0; else jobdesk lint; rc=$?; fi
fi
case $rc in
  0) ;;
  1) refuse "jobdesk lint failed (rc 1): the push gate is red on this tree" "fix the lint failures above, commit, then ship again (nothing was pushed)" ;;
  2) refuse "jobdesk lint could not judge this tree (rc 2)" "see the lint output above (usually: git fetch origin), then ship again (nothing was pushed)" ;;
  *) machinery "jobdesk lint ended rc=$rc" "check jobdesk (jobdesk board), then ship again" ;;
esac

# the tests this branch reaches, on local compute (test:changed's selection, one jobdesk task per file): the
# queue's required check is lint only, so a red test the branch causes would otherwise land on main
if ! tests=$(uv run python -m source.affected origin/main..HEAD --depth 2); then
  machinery "source.affected could not list the tests this branch reaches" "run it by hand (uv run python -m source.affected origin/main..HEAD), then ship again"
fi
cu=0
uv run python -m source.affected --c-units origin/main..HEAD || cu=$?
[ "$cu" -le 1 ] || machinery "source.affected --c-units failed (exit $cu)" "fix the selector error above, then ship again"
timed='' plain=''
for t in $tests tests/*.test.mjs; do
  [ "$t" != 'tests/*.test.mjs' ] || continue  # (no page test here)
  if grep -qsE '^pytestmark = pytest\.mark\.timing' "$t"; then timed="$timed $t"; else plain="$plain $t"; fi
done
# What ran green on this code, in a cloud session or in this branch's last ship, does not run again (source/cloudgreen.py): the Macs run what is
# left, a file or, as <file>::<test>, one that only a Mac can run.
reached=$plain
if [ -n "$plain" ]; then
  # shellcheck disable=SC2086 # one path per word
  plain=$(uv run python -m source.cloudgreen left "$branch" $plain) ||
    machinery "source.cloudgreen could not read what ran green before" "run it by hand (uv run python -m source.cloudgreen left $branch <files>), then ship again"
fi
# A file that failed is run once more, alone: on a loaded node a timing test can miss its deadline once (12-22: two
# such in one afternoon, each costing a whole gate). Twice red refuses; once red is named, for the record and a fix.
log=$(mktemp "${TMPDIR:-/tmp}/ship-test.XXXXXX") || machinery "mktemp failed" "ship again"
# shellcheck disable=SC2086 # one path per line, no spaces: each is its own argument
{ if [ -n "$plain" ]; then jobdesk test --why "ship gate: tests reached by $branch" $plain; fi; echo $? >"$log.rc"; } 2>&1 | tee "$log"
rc=$(cat "$log.rc")
# One "red|empty|unnamed <what>" line per failure. A task of several files names each on a `--- <file>:` line; a task of
# one file does not, so pytest's own summary names it. A red task that names no file must refuse: skipped here, it would
# ship red behind another file's green rerun. rc 5 = the file ran nothing in the default tiers: its tests are marked
# timing one by one, which the pytestmark scan above cannot see, so the timing task runs it. A task that was sent
# and never ended is "unended": what it ran is unknown.
reds=$(awk '
  /^task [0-9]+: / { sent[$2 + 0] = 1 }
  /^task [0-9]+ rc=/ { delete sent[$2 + 0] }
  /^--- did not run: / { for (i = 5; i <= NF; i++) { sub(/::.*/, "", $i); print "red", $i }; named = 1; next }
  /^--- tests\/[^ ]*: / { f = $2; sub(/:(:.*)?$/, "", f); print (/: FAILED rc=5 / ? "empty" : "red"), f; named = 1; next }
  /^(FAILED|ERROR) tests\// { f = $2; sub(/::.*/, "", f); print "red", f; named = 1; next }
  /^task [0-9]+ rc=/ { if ($3 != "rc=0" && !named) print "unnamed", $2; named = 0 }
  END { for (t in sent) print "unended", t }
' "$log" | sort -u)
errs=$(grep '^E  ' "$log" 2>/dev/null | head -5 || true)  # (the first run's error lines: what the rerun's green must answer for)
rm -f "$log" "$log.rc"
failed=$(printf '%s\n' "$reds" | sed -n 's/^red //p')
empty=$(printf '%s\n' "$reds" | sed -n 's/^empty //p')
unnamed=$(printf '%s\n' "$reds" | sed -n 's/^unnamed //p' | tr '\n' ' ')
[ -z "$unnamed" ] || refuse "failed task(s) that name no test file: $unnamed" "read each with jobdesk wait --full <task>, fix it, commit, then ship again (nothing was pushed)"
if [ -n "$empty" ]; then
  timed="$timed $empty"
  [ -n "$failed" ] || rc=0
fi
if [ "$rc" -ne 0 ] && [ -n "$failed" ]; then
  # shellcheck disable=SC2086
  jobdesk test --why "ship gate: one rerun of what failed on $branch" $failed; rc=$?
  [ "$rc" -ne 0 ] || {
    printf 'ship: red once, green on its rerun:\n%s\n' "$failed" >&2
    [ -z "$errs" ] || printf '%s\n' "$errs" >&2
  }
fi
# The green files are kept whatever refuses this ship (a red file, a timing test, the push): the branch's next ship runs again
# only what the change since can reach. A run that broke off, or failed without a name, vouches for nothing.
if { [ "$rc" -eq 0 ] || [ -n "$failed" ]; } && ! printf '%s\n' "$reds" | grep -q '^unended '; then
  red=$empty; [ "$rc" -eq 0 ] || red="$red $failed"
  green=$(for t in $reached; do printf '%s\n' $red | grep -qxF "$t" || echo "$t"; done)
  # shellcheck disable=SC2086
  uv run python -m source.cloudgreen note "$branch" $green || echo "ship: the green files could not be kept: the next ship runs them again" >&2
fi
# shellcheck disable=SC2086
[ "$rc" -ne 0 ] || [ -z "$timed" ] || { jobdesk timing $timed; rc=$?; }
[ "$rc" -ne 0 ] || [ "$cu" -ne 0 ] || { jobdesk fw-test; rc=$?; }
[ "$rc" -eq 0 ] || refuse "a test this branch reaches is red (rc $rc)" "fix the red test(s) above, commit, then ship again (nothing was pushed); a test already red on origin/main is fixed first, on its own branch"

# --force-with-lease: the rebase above rewrites commits this branch may already have pushed
# (a re-ship); the lease refuses if the remote branch is not what this repository last saw or pushed.
if ! out=$(git push --force-with-lease -u origin "$branch" 2>&1); then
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

# The queue closes only what the PR body names (closingIssuesReferences), never a commit's `Fixes #N`, and --fill
# lists commit titles only: every closing keyword in the commits goes into the body, once (#1785).
keys=$(git log --format=%B origin/main..HEAD | grep -oiE '(fix(e[sd])?|close[sd]?|resolve[sd]?) #[0-9]+' | sort -uf)
if [ -n "$keys" ]; then
  body=$(gh pr view --json body --jq .body 2>/dev/null) || machinery "gh pr view failed" "check gh auth (gh auth status), then ship again"
  missing=$(printf '%s\n' "$keys" | while IFS= read -r k; do printf '%s' "$body" | grep -qiF "$k" || printf '%s\n' "$k"; done)
  [ -z "$missing" ] || gh pr edit --body "$(printf '%s\n\n%s\n' "$body" "$missing")" >/dev/null ||
    machinery "gh pr edit failed: the PR would merge without closing its issues" "check gh auth (gh auth status), then ship again"
fi

if ! out=$(gh pr merge --auto --rebase 2>&1); then
  printf '%s\n' "$out" >&2
  machinery "could not enable auto-merge into the merge queue" "the queue needs allow_auto_merge and a merge-queue ruleset on main; ask the coordinator, then ship again"
fi

printf '%s\n' "$url"
exit 0
