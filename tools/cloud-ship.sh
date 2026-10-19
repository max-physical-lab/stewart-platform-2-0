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
# The hash is paths + sizes + mtimes of the build products (hashing 100 MB of content cost seconds a job).
cloud_ship() {
  local ref=$1 id=$2 ex=() sha reply names ah=none
  tmpref=refs/sp2-cloud/$$
  git update-ref "$tmpref" "$ref" || return 1
  names=$(cd "$top" && ls -d web/assets cad/out 2>/dev/null | tr '\n' ' ')  # none: a fresh worktree has no build products
  [ -z "$names" ] || ah=$(cd "$top" && find $names -type f -print0 | LC_ALL=C sort -z | xargs -0 stat -f '%N %z %m' | shasum -a 256 | cut -c1-16)
  # shims and lane.sh are replaced only when they differ (a job running beside this one keeps its files), by rename
  reply=$(COPYFILE_DISABLE=1 tar --no-xattrs -C "$here" -cf - cloud-shims lane.sh | ssh_ "$box" "mkdir -p stage.$id && tar -C stage.$id -xf - \
    && { diff -rq stage.$id/cloud-shims shims >/dev/null 2>&1 && rm -rf stage.$id/cloud-shims || { rm -rf shims; mv stage.$id/cloud-shims shims; }; } \
    && mkdir -p assets/none && mv -f stage.$id/lane.sh lane.sh && rm -rf stage.$id && { [ -d sp2.git ] || git init -q --bare sp2.git; } \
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
      COPYFILE_DISABLE=1 tar --no-xattrs -C "$top" -cf - $names | ssh_ "$box" "rm -rf assets/$ah.new; mkdir -p assets/$ah.new && tar -C assets/$ah.new -xf - && mv assets/$ah.new assets/$ah" || return 1 ;;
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

# cloud_back_new <dir>: every file the job wrote (newer than its start mark; not the venv,
# node_modules, caches) into <dir>, at the same relative paths: the job's checkout is a ship of
# the caller's, so a path written there is a path of the caller's.
cloud_back_new() {
  ssh_ "$box" "sh -s -- back $jobid" < "$here/cloud-job.sh" | tar -C "$1" -xf -
}
