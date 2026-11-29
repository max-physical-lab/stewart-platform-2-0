#!/usr/bin/env bash
# tools/merge-train.sh: the merge train, repeatable (the rehearsal's procedure, design/out/merge-rehearsal/REPORT.md).
#
#   tools/merge-train.sh [--into BRANCH] [--base REF] [--from ID] [--continue] [--keep-going] [--dry-run]
#                        [--push-to BRANCH] [--go-main]
#
# Reads tools/merge-train.list (step-id, name, origin branch) in order. Starts a fresh BRANCH at BASE (default origin/main,
# --into default merge-train), merges each origin branch with rerere on (`git -c rerere.enabled=true`), and after each merge
# runs `npm run lint` (ruff, tsc, basedpyright, closure-guard) and `tests/test_repo_rules.py`. It stops at the first failure
# (a merge conflict it cannot close, a failing lint, a failing rule) and names the step and the files. Each step is one row of
# design/out/merge-train/<stamp>/table.md (printed at the end, and on a stop).
#
#   --from ID      resume at step ID on BRANCH (no reset). The steps before it are not merged again.
#   --continue     the step in progress (a conflict you resolved): commit the merge, check it, then go on (with --from ID).
#   --keep-going   record a failing step and go on (the table then shows every step); a conflict still stops (it needs a person).
#   --dry-run      print the plan and the list, touch nothing.
#   --push-to B    after every step passes, push BRANCH to origin/B (force-with-lease: B is ours to rewrite). Never main here.
#   --push-to main is the merge: it needs --go-main, a typed confirmation, and a fast-forward (never forced).

set -u

ROOT=$(git rev-parse --show-toplevel) || exit 2
cd "$ROOT" || exit 2
LIST=tools/merge-train.list
INTO=merge-train
BASE=origin/main
FROM=""
PUSH=""
CONTINUE=0
KEEP=0
DRY=0
GO_MAIN=0

while [ $# -gt 0 ]; do
  case "$1" in
    --into) INTO=$2; shift 2 ;;
    --base) BASE=$2; shift 2 ;;
    --from) FROM=$2; shift 2 ;;
    --push-to) PUSH=$2; shift 2 ;;
    --continue) CONTINUE=1; shift ;;
    --keep-going) KEEP=1; shift ;;
    --dry-run) DRY=1; shift ;;
    --go-main) GO_MAIN=1; shift ;;
    -h|--help) sed -n '2,20p' "$0"; exit 0 ;;
    *) echo "merge-train: unknown argument $1 (see --help)" >&2; exit 2 ;;
  esac
done

# the ordered steps: "id name ref" (comments and blank lines skipped)
STEPS=()
while read -r id name ref _; do
  case "$id" in ''|\#*) continue ;; esac
  STEPS+=("$id $name $ref")
done < "$LIST"
[ "${#STEPS[@]}" -gt 0 ] || { echo "merge-train: no steps in $LIST" >&2; exit 2; }

if [ "$DRY" = 1 ]; then
  echo "merge-train plan: into $INTO from $BASE"
  for s in "${STEPS[@]}"; do set -- $s; echo "  step $1 ($2): origin/$3"; done
  [ -n "$FROM" ] && echo "  resume at step $FROM"
  [ -n "$PUSH" ] && echo "  then push $INTO to origin/$PUSH"
  exit 0
fi

# guards: a push to main needs the go; a dirty tree is never merged over
if [ "$PUSH" = main ] && [ "$GO_MAIN" != 1 ]; then
  echo "merge-train: --push-to main needs --go-main (the merge is the coordinator's go, never automatic)" >&2
  exit 2
fi
if [ -n "$(git status --porcelain --untracked-files=no)" ] && [ "$CONTINUE" != 1 ]; then
  echo "merge-train: the working tree has changes: commit or stash them first" >&2
  exit 2
fi

STAMP=$(date +%Y%m%d-%H%M%S)
OUT="design/out/merge-train/$STAMP"
mkdir -p "$OUT"
TABLE="$OUT/table.md"
echo "| step | name | origin branch | head | conflicts (files) | lint | repo rules | result |" > "$TABLE"
echo "|---|---|---|---|---|---|---|---|" >> "$TABLE"

git fetch -q origin || { echo "merge-train: git fetch origin failed" >&2; exit 2; }

if [ -z "$FROM" ] && [ "$CONTINUE" != 1 ]; then
  git switch -q -C "$INTO" "$BASE" || exit 2
fi
git switch -q "$INTO" 2>/dev/null || { echo "merge-train: no branch $INTO (start without --from)" >&2; exit 2; }

started=0
[ -z "$FROM" ] && started=1
stop_step=""
for s in "${STEPS[@]}"; do
  set -- $s; id=$1; name=$2; ref=origin/$3
  [ "$started" = 1 ] || { [ "$id" = "$FROM" ] && started=1; }
  [ "$started" = 1 ] || continue

  conflicts=""; lint=""; rules=""; result=""
  if [ "$CONTINUE" = 1 ] && [ "$id" = "$FROM" ] && [ -f .git/MERGE_HEAD ] ; then
    # (git's own MERGE_HEAD: the merge in progress, resolved by hand)
    git -c rerere.enabled=true commit -q --no-edit || { echo "merge-train: could not commit the resolved merge of $name" >&2; break; }
  elif [ "$CONTINUE" = 1 ] && [ "$id" = "$FROM" ]; then
    :  # already committed: only the checks run
  else
    git -c rerere.enabled=true merge -q --no-edit "$ref" > "$OUT/$id.merge.log" 2>&1
    rc=$?
    unresolved=$(git diff --name-only --diff-filter=U)
    if [ -n "$unresolved" ]; then
      conflicts=$(echo "$unresolved" | tr '\n' ' ')
      echo "| $id | $name | $3 | - | $conflicts | - | - | CONFLICT: resolve, git add, then --continue --from $id |" >> "$TABLE"
      echo "merge-train: step $id ($name, origin/$3) conflicts in: $conflicts" >&2
      echo "merge-train: resolve them, git add, then: tools/merge-train.sh --into $INTO --continue --from $id" >&2
      stop_step=$id
      break
    fi
    [ "$rc" -eq 0 ] || { echo "merge-train: step $id merge failed (see $OUT/$id.merge.log)" >&2; stop_step=$id; break; }
  fi

  head=$(git rev-parse --short HEAD)
  conflicts_n=$(git log -1 --format=%P HEAD | wc -w)
  npm run lint > "$OUT/$id.lint.log" 2>&1 && lint=PASS || lint=FAIL
  uv run pytest -q -p no:cacheprovider --noconftest tests/test_repo_rules.py > "$OUT/$id.rules.log" 2>&1 && rules=PASS || rules=FAIL
  if [ "$lint" = PASS ] && [ "$rules" = PASS ]; then result=PASS; else result=FAIL; fi
  detail=$(grep -E " - error|closure-guard: [0-9]+ files|FAILED tests/" "$OUT/$id.lint.log" "$OUT/$id.rules.log" 2>/dev/null | head -3 | cut -c1-160 | tr '\n' ';')
  echo "| $id | $name | $3 | $head | $(git diff --name-only HEAD^1 HEAD 2>/dev/null | wc -l | tr -d ' ') changed | $lint | $rules | $result ${detail:+($detail)} |" >> "$TABLE"
  if [ "$result" = FAIL ]; then
    echo "merge-train: step $id ($name) FAILED: lint=$lint rules=$rules; see $OUT/$id.lint.log and $OUT/$id.rules.log" >&2
    stop_step=$id
    [ "$KEEP" = 1 ] || break
  fi
done

echo; cat "$TABLE"; echo
echo "merge-train: table at $TABLE"
if [ -n "$stop_step" ] && [ "$KEEP" != 1 ]; then
  echo "merge-train: stopped at step $stop_step" >&2
  exit 1
fi

if [ -n "$PUSH" ]; then
  if grep -q "| FAIL \|CONFLICT" "$TABLE"; then
    echo "merge-train: not pushing: some step failed" >&2
    exit 1
  fi
  if [ "$PUSH" = main ]; then
    echo "merge-train: about to push $(git rev-parse --short HEAD) to origin/main (fast-forward only)."
    read -r -p "type main to confirm the coordinator's go: " ans
    [ "$ans" = main ] || { echo "merge-train: not confirmed: nothing pushed" >&2; exit 1; }
    git push origin "HEAD:refs/heads/main" || exit 1
  else
    remote_sha=$(git ls-remote --heads origin "$PUSH" | cut -f1)
    if [ -n "$remote_sha" ]; then
      git push --force-with-lease="$PUSH:$remote_sha" origin "HEAD:refs/heads/$PUSH" || exit 1
    else
      git push origin "HEAD:refs/heads/$PUSH" || exit 1
    fi
  fi
  echo "merge-train: pushed $(git rev-parse --short HEAD) to origin/$PUSH"
fi
exit 0
