# Sourced by tools/cloud-run.sh after cloud-lib.sh: put a commit and this working
# tree's build products on the box, incrementally, the way a warm box keeps
# them (tools/cloud-job.sh lists what lives there). Needs $box, $top, $tmp.
# scp_: the same door as ssh_.
scp_() { scp -q -i "$CLOUD_KEY_FILE" -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR "$@"; }

# cloud_ship <ref> <id>: sets $jobid. The code is a git bundle holding only what the box lacks:
# the box says which tips it has, those this checkout has too are the bundle's prerequisites.
# The build products go as a tar only when their hash (paths + contents) is one the box lacks.
cloud_ship() {
  local ref=$1 id=$2 have ex=() sha
  tmpref=refs/sp2-cloud/$$
  git update-ref "$tmpref" "$ref"
  scp_ -r "$here/cloud-shims" "$box:shims.new" && ssh_ "$box" "rm -rf shims; mv shims.new shims"
  ssh_ "$box" "[ -d sp2.git ] || git init -q --bare sp2.git"
  if ssh_ "$box" "git -C sp2.git cat-file -e $ref^{commit}" 2>/dev/null; then
    echo "$tool: the box has $(git rev-parse --short "$ref")" >&2
  else
    for sha in $(ssh_ "$box" "git -C sp2.git for-each-ref --format='%(objectname)' refs/heads"); do
      git cat-file -e "$sha^{commit}" 2>/dev/null && ex+=("^$sha")
    done
    git bundle create "$tmp/code.bundle" "$tmpref" ${ex[@]+"${ex[@]}"} 2>/dev/null
    echo "$tool: bundle $(du -h "$tmp/code.bundle" | cut -f1) (${#ex[@]} tips the box has)" >&2
    scp_ "$tmp/code.bundle" "$box:code-$id.bundle"
    ssh_ "$box" "git -C sp2.git fetch -q ~/code-$id.bundle $tmpref:refs/heads/in-$id && git -C sp2.git update-ref -d refs/heads/in-$id; rm -f code-$id.bundle"
  fi
  local names; names=$(cd "$top" && ls -d web/assets cad/out 2>/dev/null | tr '\n' ' ')
  local ah; ah=$(cd "$top" && find $names -type f -print0 | LC_ALL=C sort -z | xargs -0 shasum -a 256 | shasum -a 256 | cut -c1-16)
  if ssh_ "$box" "[ -d assets/$ah ]"; then
    echo "$tool: the box has the build products $ah" >&2
  else
    echo "$tool: build products $ah: $(cd "$top" && du -shc $names | tail -1 | cut -f1)" >&2
    tar -C "$top" -cf - $names | ssh_ "$box" "rm -rf assets/$ah.new; mkdir -p assets/$ah.new && tar -C assets/$ah.new -xf - && mv assets/$ah.new assets/$ah"
  fi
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
