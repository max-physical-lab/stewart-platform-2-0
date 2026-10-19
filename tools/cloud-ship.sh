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
  local ref=$1 id=$2 ah=none st=0 names base= prep_ref prep_patch= gh_url=
  tmpref=refs/sp2-cloud/$$
  git update-ref "$tmpref" "$ref" || return 1
  _ship_base "$ref"  # sets $base ($ref, or its parent, as GitHub has it), $gh_url and $tmp/patch (the rest as a diff)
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
  ssh_ "$box" "sh -s -- prep $id $prep_ref $ah $prep_patch" < "$here/cloud-job.sh"
}

# _ship_base <ref>: the code that need not come from this machine. Sets $base to <ref> if GitHub has it (a
# remote-tracking ref contains it: every commit is pushed, rule 8), else to its parent if GitHub has that (the
# work-in-progress commit of an uncommitted tree is HEAD plus changes), else empty; $gh_url (the ssh URL of
# origin) and $tmp/patch (`git diff --binary base ref`: the uncommitted changes, KB). SP2_SHIP_LEGACY=1: always empty.
_ship_base() {
  local c url
  : > "$tmp/patch"; pub_as= pub_sha=  # (globals: tools/cloud-follow.sh passes them with the submit)
  [ "${SP2_SHIP_LEGACY:-0}" != 1 ] || return 0
  url=$(git -C "$top" config --get remote.origin.url 2>/dev/null) || return 0
  case $url in
    https://github.com/*) gh_url=git@github.com:${url#https://github.com/} ;;
    git@github.com:*) gh_url=$url ;;
    *) return 0 ;;
  esac
  for c in "$1" "$1^"; do
    if [ -n "$(git -C "$top" for-each-ref --contains "$c" --count=1 --format=x refs/remotes 2>/dev/null)" ]; then
      base=$(git -C "$top" rev-parse "$c^{commit}") || base=
      break
    fi
  done
  [ -z "$base" ] || git -C "$top" diff --binary "$base" "$1" > "$tmp/patch" || base=
  # a build of main's own commit, with nothing uncommitted: its products are what `cloud-pull.sh main` serves
  if [ -n "$base" ] && [ ! -s "$tmp/patch" ] && [ "$base" = "$(git -C "$top" rev-parse -q --verify refs/remotes/origin/main 2>/dev/null)" ]; then pub_as=main pub_sha=$base; fi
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
  reply=$(COPYFILE_DISABLE=1 tar --no-xattrs -C "$here" -cf - cloud-shims lane.sh plat.sh cloud-store.sh cloud-job.sh cloud-idle.sh cloud-s3.sh cloud-publish.sh cloud-state.sh cloud.env | ssh_ "$box" 9>&- "mkdir -p stage.$id && tar -C stage.$id -xf - \
    && { diff -rq stage.$id/cloud-shims shims >/dev/null 2>&1 && rm -rf stage.$id/cloud-shims || { mkdir -p shims.d && rm -rf shims.d/$id && mv stage.$id/cloud-shims shims.d/$id \
      && { [ ! -d shims ] || [ -L shims ] || mv shims shims.legacy.$id; } && ln -sfn shims.d/$id shims.new.$id && mv -T shims.new.$id shims \
      && { ls -dt shims.d/* | tail -n +4 | xargs rm -rf; true; }; }; } \
    && mkdir -p assets/none && mv -f stage.$id/plat.sh plat.sh && mkdir -p tools && cp plat.sh tools/plat.sh && for f in cloud-s3.sh cloud-publish.sh cloud-state.sh cloud.env; do mv -f stage.$id/\$f tools/\$f; done && mv -f stage.$id/cloud-store.sh store.sh && mv -f stage.$id/cloud-job.sh job.sh && mv -f stage.$id/lane.sh lane.sh && { cmp -s stage.$id/cloud-idle.sh /usr/local/bin/sp2-idle.sh || { sudo -n install -m 755 stage.$id/cloud-idle.sh /usr/local/bin/sp2-idle.sh && sudo -n systemctl restart sp2-idle; } 2>/dev/null; true; } && rm -rf stage.$id && { [ -d sp2.git ] || git init -q --bare sp2.git; } \
    && { if git -C sp2.git cat-file -e ${base:-$ref}^{commit} 2>/dev/null; then echo HAVE-CODE; else echo NEED-CODE; git -C sp2.git for-each-ref --format='%(objectname)' refs/heads; fi; \
         if [ -d assets/$ah ] || [ $ah = none ]; then echo HAVE-ASSETS; else echo NEED-ASSETS; fi; command -v aws >/dev/null 2>&1 || echo NO-AWS; }") || return 1
  case $reply in  # the box reads and writes the artifact bucket (build products, job logs and results, the deploy key): it needs the CLI
    *NO-AWS*) [ "${SP2_SHIP_LEGACY:-0}" = 1 ] || ssh_ "$box" 9>&- "sh -s" < "$here/cloud-box-aws.sh" >&2 || echo "$tool: could not install the aws CLI on the box" >&2 ;;
  esac
  prep_ref=${base:-$ref}
  case $reply in
    *NEED-CODE*)
      # GitHub has the commit (or its parent): the box fetches it there with a read-only deploy key, nothing of it
      # crosses this machine's uplink. Otherwise (not pushed, GitHub or the key failing) a git bundle of what the box lacks.
      if [ -n "$base" ] && ssh_ "$box" 9>&- "SP2_BUCKET=$CLOUD_BUCKET AWS_DEFAULT_REGION=$CLOUD_REGION sh job.sh gitfetch $id $base $gh_url" >&2; then
        echo "$tool: the box fetched ${base:0:9} from GitHub" >&2
      else
        [ -z "$base" ] || echo "$tool: the box could not fetch from GitHub; sending a git bundle" >&2
        prep_ref=$ref
        for sha in $(printf '%s\n' "$reply" | grep -E '^[0-9a-f]{40}$'); do
          git cat-file -e "$sha^{commit}" 2>/dev/null && ex+=("^$sha")
        done
        git bundle create "$tmp/code.bundle" "$tmpref" ${ex[@]+"${ex[@]}"} 2>/dev/null || return 1
        echo "$tool: bundle $(du -h "$tmp/code.bundle" | cut -f1) (${#ex[@]} tips the box has)" >&2
        ssh_ "$box" 9>&- "cat > code-$id.bundle && flock ~/git.lock git -C sp2.git fetch -q ~/code-$id.bundle $tmpref:refs/heads/in-$id \
          && git -C sp2.git update-ref -d refs/heads/in-$id; r=\$?; rm -f code-$id.bundle; exit \$r" < "$tmp/code.bundle" || return 1
      fi ;;
  esac
  if [ "$prep_ref" = "$base" ] && [ -s "$tmp/patch" ]; then  # the uncommitted changes: a patch of KB (a big one goes via S3)
    prep_patch=patch-$id.diff
    if [ "$(plat_size "$tmp/patch")" -le "${SP2_PATCH_MAX:-262144}" ]; then
      ssh_ "$box" 9>&- "cat > $prep_patch" < "$tmp/patch" || return 1
    else
      s3_aws s3 cp --only-show-errors "$tmp/patch" "$S3/patches/$id.diff" \
        && ssh_ "$box" 9>&- "SP2_BUCKET=$CLOUD_BUCKET AWS_DEFAULT_REGION=$CLOUD_REGION sh job.sh patchget $id patches/$id.diff" || return 1
    fi
    echo "$tool: uncommitted changes as a patch ($(plat_size "$tmp/patch") bytes) on ${base:0:9}" >&2
  fi
  case $reply in
    *NEED-ASSETS*)
      echo "$tool: build products $ah: $(cd "$top" && du -shc $names | tail -1 | cut -f1)" >&2
      if [ "${SP2_SHIP_LEGACY:-0}" != 1 ]; then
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
  local ah=$1 id=$2 try st=1 mp
  s3_objects "$ah" "$top" "$tmp/manifest" || return 1
  s3_manifest_put "$ah" "$top" "$tmp/manifest" 9>&- & mp=$!  # (the box does not need it: it gets the manifest from here)
  for try in 1 2; do
    if ssh_ "$box" 9>&- "SP2_BUCKET=$CLOUD_BUCKET AWS_DEFAULT_REGION=$CLOUD_REGION sh store.sh s3get $id $ah" < "$tmp/manifest"; then st=0; break; fi
    [ $try = 2 ] || cloud_attach_profile "${box#*@}" || break
  done
  wait $mp || echo "$tool: could not write manifests/$ah.json (the next ship of this set writes it)" >&2
  return $st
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

# cloud_work_ref: sets $ref / $short to HEAD plus the working tree's changes (untracked files
# included), a commit of a temporary index; nothing of the caller's is touched. Needs $tmp.
cloud_work_ref() {
  # a copy of the real index, so its stat cache is warm (a fresh read-tree hashes every file: seconds)
  cp "$(git rev-parse --git-path index)" "$tmp/index" 2>/dev/null || :
  ref=$(export GIT_INDEX_FILE=$tmp/index; { [ -s "$tmp/index" ] || git read-tree HEAD; } && git add -A \
    && git commit-tree "$(git write-tree)" -p HEAD -m "work in progress") || return 1
  short=work-$(git rev-parse --short "$ref")
}

