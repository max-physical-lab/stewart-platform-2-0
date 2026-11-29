#!/usr/bin/env bash
# tools/merge-train-fixup.sh: sourced by tools/merge-train.sh. apply_fixup <id> <name> <patch>
#   0: the fixup applied as its own commit ("merge-train fixup <id>"), or it was already in place (rerere or an earlier run)
#   1: STALE: the patch does not apply to this step's base; the conflicting hunks are printed; nothing is committed
# A fixup never applies over a conflict: the train's merge must already be clean or rerere-resolved (the fixup is on top).
apply_fixup() {
  local id=$1 name=$2 patch=$3
  local err
  if err=$(git apply --check "$patch" 2>&1); then
    git apply --index "$patch" || { echo "merge-train: fixup $id ($patch) could not be staged" >&2; return 1; }
    git -c rerere.enabled=true commit -q -m "merge-train fixup $id ($name): $(basename "$patch")" \
      || { echo "merge-train: fixup $id did not commit" >&2; return 1; }
    echo "merge-train: step $id: fixup applied ($(basename "$patch"))" >&2
    return 0
  fi
  if git apply --reverse --check "$patch" 2>/dev/null; then
    echo "merge-train: step $id: fixup already in place ($(basename "$patch"))" >&2
    return 0
  fi
  echo "merge-train: fixup $id stale: $(basename "$patch") does not apply to this step's base (the base moved)" >&2
  echo "$err" | head -40 >&2
  echo "merge-train: regenerate it deliberately from the new base, or resolve by hand; nothing was merged over it" >&2
  return 1
}
