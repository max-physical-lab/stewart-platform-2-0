# Sourced (bash) by tools/cloud-queue.sh: a queued job's immutable spec. When a job is added, everything it will run is pinned,
# so nothing that happens to the working tree afterwards reaches it (stale build products, a moved branch, an edit made while it
# waited: each of those failed a job in the first batches):
#   code      the commit's SHA, kept alive by refs/sp2-spec/<sha> in the checkout (a branch may move or be deleted); for @work,
#             a commit of HEAD plus the working tree (untracked files included) made in a temporary index, nothing of the
#             caller's touched
#   products  web/assets + cad/out published to the S3 store as a manifest + objects (tools/cloud-publish.sh: only what S3
#             lacks goes up), named by the asset hash; the run ships exactly that set (cloud-run --assets <hash>)
# SP2_BATCH_SNAPSHOT=0 skips the products (the run reads the tree as it is then: the old behaviour; tests without S3);
# SP2_BATCH_PUBLISH replaces tools/cloud-publish.sh (a command that prints the hash).

spec_work_commit() {  # spec_work_commit <checkout>: prints a commit of HEAD + the working tree
  local idx c
  idx=$(mktemp "${TMPDIR:-/tmp}/sp2-spec-index.XXXXXX")
  # (a fresh index from HEAD, not a copy of the real one: its stat data would let git skip a file edited within the same second
  # and byte count as the entry — "racy git" — and the snapshot would silently miss the edit)
  c=$(cd "$1" && rm -f "$idx" && export GIT_INDEX_FILE=$idx && git read-tree HEAD && git add -A \
      && git commit-tree "$(git write-tree)" -p HEAD -m "work in progress") || { rm -f "$idx"; return 1; }
  rm -f "$idx"
  printf '%s\n' "$c"
}

spec_make() {  # spec_make <checkout> <ref|@work>: prints "<sha> <asset hash|->"; the hash is "none" for a tree without build products
  local dir=$1 ref=$2 sha ah=-
  if [ "$ref" = @work ]; then sha=$(spec_work_commit "$dir") || { echo "add: could not snapshot the working tree" >&2; return 1; }
  else sha=$(git -C "$dir" rev-parse --verify "$ref^{commit}") || return 1; fi
  git -C "$dir" update-ref "refs/sp2-spec/$sha" "$sha" || return 1
  if [ "${SP2_BATCH_SNAPSHOT:-1}" != 0 ]; then
    ah=$(bash "${SP2_BATCH_PUBLISH:-$here/cloud-publish.sh}" "$dir") || { echo "add: could not publish the build products of $dir to S3 (SP2_BATCH_SNAPSHOT=0 skips)" >&2; return 1; }
    ah=${ah:-none}
  fi
  printf '%s %s\n' "$sha" "$ah"
}
