#!/usr/bin/env bash
# tools/merge-train.sh: the merge train, repeatable (the rehearsal's procedure, design/out/merge-rehearsal/REPORT.md).
#
#   tools/merge-train.sh [--into BRANCH] [--base REF] [--from ID] [--continue] [--keep-going] [--dry-run]
#                        [--push-to BRANCH] [--go-main]
#
# Reads tools/merge-train.list (step-id, name, origin branch) in order. The train runs in its own worktree,
# design/out/merge-train/wt/<BRANCH>, so this checkout (and this script) never move. The branch starts at BASE
# (default origin/main; --into default merge-train). Each origin branch is merged with rerere on
# (`git -c rerere.enabled=true`): a conflict rerere has seen before is resolved from the cache (rr-cache is shared by every
# worktree, so a resolution recorded once replays on the next run); any other conflict stops the train, names the files, and
# waits for a person. After each merge: `npm run lint` (ruff, tsc, basedpyright, closure-guard) and the repo rules
# (tests/test_repo_rules.py, tests/test_single_source.py, tests/test_entrypoints.py once it exists). A failure stops at the first one, unless --keep-going records it and goes on.
# Each run writes design/out/merge-train/<stamp>/table.md (one row per step; printed at the end).
#
#   --from ID      resume at step ID on BRANCH (its worktree must exist): the steps before it are not merged again.
#   --continue     the step in progress (a conflict you resolved by hand): commit the merge, check it, then go on.
#   --keep-going   record a failing step (lint, rules) and go on; a conflict still stops (it needs a person).
#   --dry-run      print the plan and the list, touch nothing.
#   --push-to B    after every step passes, push BRANCH to origin/B (force-with-lease: B is the train's own name).
#   --push-to main is the merge: it needs --go-main, a typed confirmation, and a fast-forward (never a force).

set -u

ROOT=$(git rev-parse --show-toplevel) || exit 2
LIST="$ROOT/tools/merge-train.list"
. "$ROOT/tools/merge-train-fixup.sh"  # apply_fixup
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
    -h|--help) sed -n '2,24p' "$0"; exit 0 ;;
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
  echo "merge-train plan: into $INTO from $BASE (worktree $ROOT/design/out/merge-train/wt/$INTO)"
  for s in "${STEPS[@]}"; do set -- $s; echo "  step $1 ($2): origin/$3"; done
  [ -n "$FROM" ] && echo "  resume at step $FROM"
  [ -n "$PUSH" ] && echo "  then push $INTO to origin/$PUSH"
  exit 0
fi

# guards: a push to main needs the go; the train never runs over a dirty tree
if [ "$PUSH" = main ] && [ "$GO_MAIN" != 1 ]; then
  echo "merge-train: --push-to main needs --go-main (the merge is the coordinator's go, never automatic)" >&2
  exit 2
fi

WT="$ROOT/design/out/merge-train/wt/$INTO"
STAMP=$(date +%Y%m%d-%H%M%S)
OUT="$ROOT/design/out/merge-train/$STAMP"
mkdir -p "$OUT"
TABLE="$OUT/table.md"
{ echo "| step | name | origin branch | head | files changed | conflicts | lint | repo rules | invariants ran | verbs (report) | result |"
  echo "|---|---|---|---|---|---|---|---|---|---|---|"; } > "$TABLE"
n=${#STEPS[@]}; set -- ${STEPS[$((n - 1))]}; LAST=$1  # the verb tests stop the train only at the final step (each merged prefix is self-consistent)

git -C "$ROOT" fetch -q origin || { echo "merge-train: git fetch origin failed" >&2; exit 2; }

if [ -z "$FROM" ] && [ "$CONTINUE" != 1 ]; then
  [ -n "$(git -C "$ROOT" status --porcelain --untracked-files=no)" ] && { echo "merge-train: this checkout has changes: commit or stash first" >&2; exit 2; }
  git -C "$ROOT" worktree remove --force "$WT" 2>/dev/null
  git -C "$ROOT" worktree prune
  git -C "$ROOT" worktree add -q -B "$INTO" "$WT" "$BASE" || { echo "merge-train: could not start $INTO at $BASE (is it checked out elsewhere?)" >&2; exit 2; }
else
  [ -d "$WT" ] || { echo "merge-train: no worktree for $INTO (start without --from)" >&2; exit 2; }
fi
# the ignored dependencies of this checkout, shared (npm's packages, uv's environment): the train's lint and tests use them
for d in node_modules .venv; do
  [ -e "$WT/$d" ] || { [ -e "$ROOT/$d" ] && ln -s "$ROOT/$d" "$WT/$d"; }
done
cd "$WT" || exit 2

nfail=0
stop_step=""
started=0
[ -z "$FROM" ] && started=1
for s in "${STEPS[@]}"; do
  set -- $s; id=$1; name=$2; ref=origin/$3
  [ "$started" = 1 ] || { [ "$id" = "$FROM" ] && started=1; }
  [ "$started" = 1 ] || continue

  conflicts=""; lint=""; rules=""; verbs=""; ran=""; result=""; rerere_files=""
  if [ "$CONTINUE" = 1 ] && [ "$id" = "$FROM" ] && [ -f "$(git rev-parse --git-path MERGE_HEAD)" ]; then
    git -c rerere.enabled=true commit -q --no-edit || { echo "merge-train: could not commit the resolved merge of $name" >&2; stop_step=$id; break; }
  elif [ "$CONTINUE" = 1 ] && [ "$id" = "$FROM" ]; then
    :  # committed already: only the checks run
  else
    git -c rerere.enabled=true merge -q --no-edit "$ref" > "$OUT/$id.merge.log" 2>&1
    rc=$?
    unresolved=$(git diff --name-only --diff-filter=U)
    if [ -n "$unresolved" ]; then
      # rerere resolved a file from the cache when its file has no conflict markers left: stage it; the rest need a person
      hand=""
      for f in $unresolved; do
        if grep -q '^<<<<<<< ' "$f"; then hand="$hand $f"; else git add -- "$f"; rerere_files="$rerere_files $f"; fi
      done
      if [ -n "$hand" ]; then
        echo "| $id | $name | $3 | - | - | CONFLICT (rerere resolved:${rerere_files:- none}) | - | - | - | - | STOP: resolve by hand, git add, then --continue --from $id |" >> "$TABLE"
        echo "merge-train: step $id ($name, origin/$3) needs a person for:$hand" >&2
        echo "merge-train: resolve them, git add, then: tools/merge-train.sh --into $INTO --continue --from $id" >&2
        stop_step=$id; break
      fi
      git -c rerere.enabled=true commit -q --no-edit || { echo "merge-train: could not commit the rerere-resolved merge of $name" >&2; stop_step=$id; break; }
      conflicts="rerere:${rerere_files# }"
    elif [ "$rc" -ne 0 ]; then
      echo "merge-train: step $id merge failed (see $OUT/$id.merge.log)" >&2; stop_step=$id; break
    fi
  fi

  # a fixup (cross-branch semantic resolution, on top of the step's merge): applies cleanly or the train stops as stale
  fixup="$ROOT/tools/merge-train.fixups/$id.patch"
  if [ -f "$fixup" ]; then
    apply_fixup "$id" "$name" "$fixup" || { stop_step=$id; break; }
  fi

  head=$(git rev-parse --short HEAD)
  changed=$(git diff --name-only HEAD^1 HEAD 2>/dev/null | wc -l | tr -d ' ')
  npm run lint > "$OUT/$id.lint.log" 2>&1 && lint=PASS || lint=FAIL
  # the gate's invariant tests: cheap, stamp-free, whole-tree. test_entrypoints runs only once its lane has landed; the table says which ran
  gate="tests/test_repo_rules.py tests/test_single_source.py"; ran="repo_rules, single_source"
  if [ -f tests/test_entrypoints.py ]; then gate="$gate tests/test_entrypoints.py"; ran="$ran, entrypoints"; else ran="$ran, entrypoints skipped (absent)"; fi
  uv run pytest -q -p no:cacheprovider --noconftest $gate > "$OUT/$id.rules.log" 2>&1 && rules=PASS || rules=FAIL
  # the verb tests: report-only at each step (the column names the failing ids); a stop only at the final step
  uv run pytest -q -p no:cacheprovider --noconftest tests/test_verbs.py tests/test_verbs_parity.py > "$OUT/$id.verbs.log" 2>&1 && verbs=PASS \
    || verbs="FAIL $(grep -E '^FAILED ' "$OUT/$id.verbs.log" | sed -e 's/^FAILED //' -e 's/ - .*//' | tr '\n' ' ' | sed 's/ *$//')"
  if [ "$lint" = PASS ] && [ "$rules" = PASS ] && { [ "$verbs" = PASS ] || [ "$id" != "$LAST" ]; }; then result=PASS; else result=FAIL; nfail=$((nfail + 1)); fi
  detail=$(grep -hE " - error|closure-guard: [0-9]+ files|FAILED tests/" "$OUT/$id.lint.log" "$OUT/$id.rules.log" 2>/dev/null | head -2 | cut -c1-150 | tr '\n' ';')
  echo "| $id | $name | $3 | $head | $changed | ${conflicts:-none} | $lint | $rules | $ran | $verbs | $result${detail:+ ($detail)} |" >> "$TABLE"
  if [ "$result" = FAIL ]; then
    echo "merge-train: step $id ($name) FAILED: lint=$lint rules=$rules verbs=${verbs%% *} (report-only unless final); logs in $OUT/$id.*.log" >&2
    stop_step=$id
    [ "$KEEP" = 1 ] || break
  fi
done

echo; cat "$TABLE"; echo
echo "merge-train: table at $TABLE; worktree $WT"
if [ -n "$stop_step" ]; then
  echo "merge-train: stopped at step $stop_step" >&2
  exit 1
fi
[ "$nfail" = 0 ] || { echo "merge-train: $nfail step(s) failed (--keep-going): not pushing" >&2; exit 1; }

if [ -n "$PUSH" ]; then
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
