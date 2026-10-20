# LEGACY (SP2_SHIP_LEGACY=1; to be removed after one release): the build products as a tar over the job's ssh, and the
# attached job protocol. Sourced by tools/cloud-ship.sh only when that variable is set. Oscar's uplink is
# ~150-270 kB/s: this is the path that stalled (a 149 MB set, a saturated link, a job that held ssh for its life).
# The default is S3 (tools/cloud-s3.sh). It also needs tools/ship-watch.pl (kills a stalled upload) and the
# `need`/`put`/`clean` verbs of tools/cloud-store.sh.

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


# cloud_job_attached <p> <cmd>: the old protocol, the whole job on one ssh; the exit status
cloud_job_attached() {
  local st=0
  # In the background and waited for: a TERM runs the cleanup now, not once the job ends.
  ssh_ "$box" "sh -s -- run $jobid $1 $(q "$2")" < "$here/cloud-job.sh" &
  pid=$!
  wait $pid || st=$?
  pid=
  return $st
}
