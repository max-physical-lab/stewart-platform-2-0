# Sourced by tools/cloud-run.sh after cloud-lib.sh: put a commit and this working
# tree's build products on the box, incrementally, the way a warm box keeps
# them (tools/cloud-job.sh lists what lives there). Needs $box, $top, $tmp.
# The build products go through S3 (tools/cloud-s3.sh, cloud-store.sh `s3get`): this machine uploads to the bucket
# only what is missing there, the box downloads inside the region. The tar over ssh (_cloud_ship_assets) is the
# fallback when S3 fails (and SP2_SHIP_LEGACY=1 forces it).
. "$(dirname "${BASH_SOURCE[0]}")/cloud-s3.sh"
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
  local ref=$1 id=$2 ah=none st=0 names
  tmpref=refs/sp2-cloud/$$
  git update-ref "$tmpref" "$ref" || return 1
  # $tmp/manifest: "<sha256>  <path>" a file; $ah is the hash of it (cloud-s3.sh), or none: a fresh worktree has no build products
  cloud_manifest "$top" "$tmp/manifest" || return 1
  # One upload per hash per caller machine: N jobs forwarded at once with new build products would each
  # send their own copy. The lock covers the HAVE/NEED check and the upload, so a waiter re-checks and
  # finds HAVE-ASSETS. Per hash (other hashes go in parallel); no timeout (a parallel upload is the failure).
  [ "$ah" = none ] || ship_lock "$ah"
  _cloud_ship_stage "$ref" "$id" "$ah" "$names" || st=$?
  [ "$ah" = none ] || ship_unlock
  [ $st = 0 ] || return $st
  jobid=$id
  ssh_ "$box" "sh -s -- prep $id $(git rev-parse "$ref") $ah" < "$here/cloud-job.sh"
}

# ship_lock <ah>: an exclusive caller-side lock on $CLOUD_STATE/upload-<ah>.lock, held on fd 9 until
# ship_unlock. flock(2) on the open file description via perl (lockf(1) is Darwin-only, flock(1)
# Linux-only, and neither can wrap a shell function); it dies with the process, like lockf.
ship_lock() {
  local f=${CLOUD_STATE:-$HOME/.cache/sp2-cloud}/upload-$1.lock
  mkdir -p "$(dirname "$f")"
  exec 9>"$f"
  perl -e 'open F, "<&=9"; use Fcntl ":flock"; exit(flock(F, LOCK_EX | LOCK_NB) ? 0 : 1)' && return 0
  echo "cloud-ship: waiting for another job's upload of assets $1" >&"${SHIP_MSG_FD:-2}"
  perl -e 'open F, "<&=9"; use Fcntl ":flock"; flock(F, LOCK_EX) or exit 1'
}
ship_unlock() { exec 9>&-; }

# _cloud_ship_stage <ref> <id> <ah> <names>: the box gets the shims, the commit and (when new) the build products.
_cloud_ship_stage() {
  local ref=$1 id=$2 ah=$3 names=$4 ex=() sha reply
  # (9>&- on each ssh_ below: a mux master it forks must not inherit the lock fd and outlive the unlock)
  # shims and lane.sh are replaced only when they differ (a job running beside this one keeps its files), by
  # rename: shims is a symlink to shims.d/<id>, swapped by one rename (mv -T), so PATH never sees it missing
  # (a box from before this still has a real dir: moved aside once)
  reply=$(COPYFILE_DISABLE=1 tar --no-xattrs -C "$here" -cf - cloud-shims lane.sh plat.sh cloud-store.sh | ssh_ "$box" 9>&- "mkdir -p stage.$id && tar -C stage.$id -xf - \
    && { diff -rq stage.$id/cloud-shims shims >/dev/null 2>&1 && rm -rf stage.$id/cloud-shims || { mkdir -p shims.d && rm -rf shims.d/$id && mv stage.$id/cloud-shims shims.d/$id \
      && { [ ! -d shims ] || [ -L shims ] || mv shims shims.legacy.$id; } && ln -sfn shims.d/$id shims.new.$id && mv -T shims.new.$id shims \
      && { ls -dt shims.d/* | tail -n +4 | xargs rm -rf; true; }; }; } \
    && mkdir -p assets/none && mv -f stage.$id/plat.sh plat.sh && mv -f stage.$id/cloud-store.sh store.sh && mv -f stage.$id/lane.sh lane.sh && rm -rf stage.$id && { [ -d sp2.git ] || git init -q --bare sp2.git; } \
    && { if git -C sp2.git cat-file -e $ref^{commit} 2>/dev/null; then echo HAVE-CODE; else echo NEED-CODE; git -C sp2.git for-each-ref --format='%(objectname)' refs/heads; fi; \
         if [ -d assets/$ah ] || [ $ah = none ]; then echo HAVE-ASSETS; else echo NEED-ASSETS; command -v aws >/dev/null 2>&1 || echo NO-AWS; fi; }") || return 1
  case $reply in
    *NEED-CODE*)
      for sha in $(printf '%s\n' "$reply" | grep -E '^[0-9a-f]{40}$'); do
        git cat-file -e "$sha^{commit}" 2>/dev/null && ex+=("^$sha")
      done
      git bundle create "$tmp/code.bundle" "$tmpref" ${ex[@]+"${ex[@]}"} 2>/dev/null || return 1
      echo "$tool: bundle $(du -h "$tmp/code.bundle" | cut -f1) (${#ex[@]} tips the box has)" >&2
      ssh_ "$box" 9>&- "cat > code-$id.bundle && flock ~/git.lock git -C sp2.git fetch -q ~/code-$id.bundle $tmpref:refs/heads/in-$id \
        && git -C sp2.git update-ref -d refs/heads/in-$id; r=\$?; rm -f code-$id.bundle; exit \$r" < "$tmp/code.bundle" || return 1 ;;
  esac
  case $reply in
    *NEED-ASSETS*)
      echo "$tool: build products $ah: $(cd "$top" && du -shc $names | tail -1 | cut -f1)" >&2
      if [ "${SP2_SHIP_LEGACY:-0}" != 1 ]; then
        case $reply in *NO-AWS*) ssh_ "$box" 9>&- "sh -s" < "$here/cloud-box-aws.sh" >&2 || echo "$tool: could not install the aws CLI on the box" >&2 ;; esac
        _cloud_ship_assets_s3 "$ah" "$id" && return 0
        echo "$tool: S3 path failed; sending the build products over ssh" >&2
      fi
      _cloud_ship_assets "$ah" "$id" || return 1 ;;
  esac
}

# _cloud_ship_assets_s3 <ah> <id>: this machine puts what S3 lacks into the bucket (no job pipe involved), the box
# fetches the set from the bucket and links it together. A box that cannot read the bucket (no instance profile:
# a box from before the S3 store) gets the profile attached and one more try.
_cloud_ship_assets_s3() {
  local ah=$1 id=$2 try
  s3_publish "$ah" "$top" "$tmp/manifest" || return 1
  for try in 1 2; do
    ssh_ "$box" 9>&- "SP2_BUCKET=$CLOUD_BUCKET AWS_DEFAULT_REGION=$CLOUD_REGION sh store.sh s3get $id $ah" < "$tmp/manifest" && return 0
    [ $try = 2 ] || cloud_attach_profile "${box#*@}" || return 1
  done
  return 1
}

# store_ <verb> <id> <ah>: a verb of tools/cloud-store.sh on the box (the script is the command, so stdin is the verb's data).
store_() { ssh_ "$box" 9>&- "sh -c $(q "$(cat "$here/cloud-store.sh")") store $1 $2 $3 ${4:-}"; }  # $4: put's compression (dropped before: the box read zstd as none)

# _cloud_ship_assets <ah> <id>: the build products, content-addressed. The box keeps every file once by its
# sha256 (~/assets/objects, tools/cloud-store.sh); the caller sends the manifest ($tmp/manifest), the box
# names the shas it lacks, only those files go up (a worktree's delta is a few files, not the 149 MB of the
# set: oscar's uplink is ~270 kB/s), and the box links the set together. The upload goes through
# ship-watch.pl, which kills it when it stalls (no byte for 120 s, or under 1 MB/s for 5 min: 2026-10-20 a
# saturated uplink kept a tar trickling for 2.6 h and the box idle at full price) and says so on the
# caller's stderr; the ship then fails and lane-remote exits 69 instead of waiting.
_cloud_ship_assets() {
  local ah=$1 id=$2 pidf=$tmp/ship-ssh.pid st total z
  total=$(wc -l < "$tmp/manifest" | tr -d ' ')
  store_ need "$id" "$ah" < "$tmp/manifest" > "$tmp/missing" || return 1
  # compression of the delta: zstd when both ends have it (the box says "#zstd"; SP2_SHIP_ZSTD=0 opts out), else gzip -1
  z=gzip; { [ "$(head -1 "$tmp/missing")" = "#zstd" ] && command -v zstd >/dev/null 2>&1 && [ "${SP2_SHIP_ZSTD:-1}" = 1 ]; } && z=zstd
  sed -i.bak '/^#/d' "$tmp/missing"; rm -f "$tmp/missing.bak"
  # one path a missing sha ("<sha>  <path>": the path starts at column 67)
  awk 'NR == FNR { m[$1] = 1; next } ($1 in m) && !s[$1]++ { print substr($0, 67) }' "$tmp/missing" "$tmp/manifest" > "$tmp/send"
  if [ ! -s "$tmp/send" ]; then
    echo "$tool: build products $ah: all $total files are on the box" >&2
    store_ build "$id" "$ah" < /dev/null; return
  fi
  echo "$tool: build products $ah: $(wc -l < "$tmp/send" | tr -d ' ') of $total files are new to the box ($(cd "$top" && tr '\n' '\0' < "$tmp/send" | xargs -0 du -ch | tail -1 | cut -f1))" >&2
  # (bash 3.2 on Darwin has no $BASHPID: `sh -c 'echo $PPID'` is this pipeline subshell's pid, the one ssh_ runs under)
  COPYFILE_DISABLE=1 tar --no-xattrs -C "$top" -cf - -T "$tmp/send" | { if [ $z = zstd ]; then zstd -q -3 -T0; else gzip -1; fi; } | perl "$here/ship-watch.pl" "$ah" "$pidf" 2>&"${SHIP_MSG_FD:-2}" \
    | { sh -c 'echo $PPID' > "$pidf"; store_ put "$id" "$ah" $z; }
  st=("${PIPESTATUS[@]}")
  [ "${st[*]}" = "0 0 0 0" ] && return 0
  store_ clean "$id" "$ah" < /dev/null 2> /dev/null || :
  return 1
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
