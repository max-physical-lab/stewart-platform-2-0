# Sourced by tools/cloud-run.sh after cloud-lib.sh: put a commit and this working
# tree's build products on the box, incrementally, the way a warm box keeps
# them (tools/cloud-job.sh lists what lives there). Needs $box, $top, $tmp.
# scp_: the same door as ssh_.
scp_() { scp -q -i "$CLOUD_KEY_FILE" -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR $(mux_opts) "$@"; }

# cloud_ship <ref> <id>: sets $jobid; 0 when the job's worktree is ready on the box. Three ssh
# calls when the box has the code and the build products (the warm case): one that leaves the
# shims and lane.sh, says whether it has the commit and the build products; the missing ones
# (a git bundle of only what the box lacks: the box's tips this checkout has are its
# prerequisites; the build products as a tar, when their hash is new); the worktree (prep).
# The hash is the build products' content (0.6 s for 150 MB): a mtime key re-shipped all of it
# (~5 min) for every worktree that copied the assets in with `cp -R`.
cloud_ship() {
  local ref=$1 id=$2 ex=() sha reply names ah=none
  tmpref=refs/sp2-cloud/$$
  git update-ref "$tmpref" "$ref" || return 1
  names=$(cd "$top" && ls -d web/assets cad/out 2>/dev/null | tr '\n' ' ')  # none: a fresh worktree has no build products
  [ -z "$names" ] || ah=$(cd "$top" && find $names -type f -print0 | LC_ALL=C sort -z | xargs -0 shasum -a 256 | shasum -a 256 | cut -c1-16)
  # shims and lane.sh are replaced only when they differ (a job running beside this one keeps its files), by
  # rename: shims is a symlink to shims.d/<id>, swapped by one rename (mv -T), so PATH never sees it missing
  # (a box from before this still has a real dir: moved aside once)
  reply=$(COPYFILE_DISABLE=1 tar --no-xattrs -C "$here" -cf - cloud-shims lane.sh plat.sh | ssh_ "$box" "mkdir -p stage.$id && tar -C stage.$id -xf - \
    && { diff -rq stage.$id/cloud-shims shims >/dev/null 2>&1 && rm -rf stage.$id/cloud-shims || { mkdir -p shims.d && rm -rf shims.d/$id && mv stage.$id/cloud-shims shims.d/$id \
      && { [ ! -d shims ] || [ -L shims ] || mv shims shims.legacy.$id; } && ln -sfn shims.d/$id shims.new.$id && mv -T shims.new.$id shims \
      && { ls -dt shims.d/* | tail -n +4 | xargs rm -rf; true; }; }; } \
    && mkdir -p assets/none && mv -f stage.$id/plat.sh plat.sh && mv -f stage.$id/lane.sh lane.sh && rm -rf stage.$id && { [ -d sp2.git ] || git init -q --bare sp2.git; } \
    && { if git -C sp2.git cat-file -e $ref^{commit} 2>/dev/null; then echo HAVE-CODE; else echo NEED-CODE; git -C sp2.git for-each-ref --format='%(objectname)' refs/heads; fi; \
         if [ -d assets/$ah ] || [ $ah = none ]; then echo HAVE-ASSETS; else echo NEED-ASSETS; fi; }") || return 1
  case $reply in
    *NEED-CODE*)
      for sha in $(printf '%s\n' "$reply" | grep -E '^[0-9a-f]{40}$'); do
        git cat-file -e "$sha^{commit}" 2>/dev/null && ex+=("^$sha")
      done
      git bundle create "$tmp/code.bundle" "$tmpref" ${ex[@]+"${ex[@]}"} 2>/dev/null || return 1
      echo "$tool: bundle $(du -h "$tmp/code.bundle" | cut -f1) (${#ex[@]} tips the box has)" >&2
      ssh_ "$box" "cat > code-$id.bundle && flock ~/git.lock git -C sp2.git fetch -q ~/code-$id.bundle $tmpref:refs/heads/in-$id \
        && git -C sp2.git update-ref -d refs/heads/in-$id; r=\$?; rm -f code-$id.bundle; exit \$r" < "$tmp/code.bundle" || return 1 ;;
  esac
  case $reply in
    *NEED-ASSETS*)
      echo "$tool: build products $ah: $(cd "$top" && du -shc $names | tail -1 | cut -f1)" >&2
      COPYFILE_DISABLE=1 tar --no-xattrs -C "$top" -cf - $names | ssh_ "$box" "rm -rf assets/$ah.new.$id; mkdir -p assets/$ah.new.$id && tar -C assets/$ah.new.$id -xf - && { mv -T assets/$ah.new.$id assets/$ah 2>/dev/null || rm -rf assets/$ah.new.$id; }" || return 1 ;;  # own staging dir: jobs with the same content hash ship at once
  esac
  jobid=$id
  ssh_ "$box" "sh -s -- prep $id $(git rev-parse "$ref") $ah" < "$here/cloud-job.sh"
}

# cloud_job <p> <cmd>: the command in the job's checkout (tools/lane.sh, p processes); the exit status.
cloud_job() {
  local st=0
  # In the background and waited for: a TERM runs the cleanup now, not once the job ends.
  ssh_ "$box" "sh -s -- run $jobid $1 $(q "$2")" < "$here/cloud-job.sh" &
  pid=$!
  wait $pid || st=$?
  pid=
  return $st
}

# cloud_back <dir> <path …>: copy paths of the job's checkout to <dir>.
cloud_back() {
  local d=$1 paths= f; shift
  mkdir -p "$d"
  for f in "$@"; do paths="$paths $(q "$f")"; done
  ssh_ "$box" "cd jobs/$jobid && tar -cf -$paths" | tar -C "$d" -xf -
}

# cloud_work_ref: sets $ref / $short to HEAD plus the working tree's changes (untracked files
# included), a commit of a temporary index; nothing of the caller's is touched. Needs $tmp.
cloud_work_ref() {
  # a copy of the real index, so its stat cache is warm (a fresh read-tree hashes every file: seconds)
  cp "$(git rev-parse --git-path index)" "$tmp/index" 2>/dev/null || :
  ref=$(export GIT_INDEX_FILE=$tmp/index; { [ -s "$tmp/index" ] || git read-tree HEAD; } && git add -A \
    && git commit-tree "$(git write-tree)" -p HEAD -m "work in progress") || return 1
  short=work-$(git rev-parse --short "$ref")
}

# cloud_back_new <top> <since epoch> <ref> <short>: every file the job wrote (newer than its start
# mark; not the venv, node_modules, caches) into <top>, at the same relative paths: the job's checkout
# is a ship of the caller's, so a path written there is a path of the caller's. A file the caller
# changed since the ship (<since>: its mtime, or its hash against <ref>'s) is not overwritten: the
# job's copy goes to <top>/design/out/cloud/<short>/ with a warning. 1 when the stream failed or was
# empty (it always carries the mark); it can be run again.
cloud_back_new() {
  local top=$1 since=$2 ref=$3 short=$4 tar=$tmp/back.tar stage=$tmp/back f l h changed
  ssh_ "$box" "sh -s -- back $jobid" < "$here/cloud-job.sh" > "$tar" || return 1
  [ -s "$tar" ] || return 1
  rm -rf "$stage"; mkdir -p "$stage"
  tar -C "$stage" -xf "$tar" || return 1
  while IFS= read -r -d '' f; do
    f=${f#./}
    [ "$f" != .sp2-mark ] || continue
    l=$top/$f
    if [ -e "$l" ] || [ -L "$l" ]; then
      ! cmp -s "$stage/$f" "$l" || continue
      changed=0
      [ "$(mtime_of "$l")" -lt "$since" ] || changed=1
      if h=$(git -C "$top" rev-parse -q --verify "$ref:$f" 2>/dev/null) && [ "$h" != "$(git -C "$top" hash-object -- "$l" 2>/dev/null)" ]; then changed=1; fi
      if [ $changed -eq 1 ]; then
        l=$top/design/out/cloud/$short/$f
        echo "$tool: $f changed here since the ship: the job's copy is $l" >&2
      fi
    fi
    mkdir -p "$(dirname "$l")" && cp -p "$stage/$f" "$l" || return 1
  done < <(cd "$stage" && find . -type f -print0)
}
