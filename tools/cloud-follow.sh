# Sourced (bash) after tools/cloud-ship.sh by tools/lane-remote.sh and tools/cloud-run.sh: submit a job to the box,
# follow it, fetch its results. A job is DETACHED (tools/cloud-job.sh): the box runs it as a systemd unit and
# publishes its log (every 30 s), results and status.json to s3://$CLOUD_BUCKET/jobs/<id>/; no ssh connection
# holds it. This side follows with one short ssh per poll; when ssh fails (a dropped or very slow link, a changed
# IP) it follows the S3 copies instead and keeps retrying ssh. A bad link only delays when results show up here.
# Needs $box, $jobid, $tmp, $tool. SP2_FOLLOW_POLL (s between polls, 2), SP2_FOLLOW_LOST (s of no ssh with the box
# gone from AWS before the job is called lost, 600), SP2_SHIP_LEGACY=1: the attached protocol (one ssh for the job's life).
# While the ssh is down, every SP2_FOLLOW_CHECK s (60) cloud_lost_check looks at the box: none running, or launched after
# the job was submitted (a restart) -> exit 255, which the batch requeues at once (X15: a dead job's S3 log never ends).

# cloud_submit <p> <cmd> [result path …]: start the job on the box; 0 when it says SUBMITTED. Result paths are
# the checkout's paths to bring back; none: every file the job wrote.
cloud_submit() {
  local p=$1 cmd=$2 paths= f out; shift 2
  for f in "$@"; do paths="$paths $(q "$f")"; done
  out=$(ssh_ "$box" "SP2_BUCKET=$CLOUD_BUCKET AWS_DEFAULT_REGION=$CLOUD_REGION ${pub_as:+SP2_PUBLISH_AS=$pub_as SP2_PUBLISH_SHA=$pub_sha }${job_gb:+SP2_JOB_GB=$job_gb }${lane_prio:+SP2_LANE_PRIO=$lane_prio }${opp:+SP2_OPP=1 }sh job.sh submit $jobid $p $(q "$cmd")$paths") || return 1
  [ "$out" = SUBMITTED ]
}

# cloud_status: EXIT <n> | RUNNING | NOTSTARTED | UNREACHABLE (ssh failed 3 times): how the job stands on the box
cloud_status() {
  local t out
  for t in 1 2 3; do
    out=$(ssh_ "$box" "sh job.sh status $jobid" 2>/dev/null) && { echo "$out"; return; }
    sleep 3
  done
  echo UNREACHABLE
}

# _follow_s3: one look at the S3 copies. Prints new log bytes, advances $off; 0 when status.json is there (the box
# writes it after the final log and the results): the job's exit status is then in $s3code. 1 while it is not.
_follow_s3() {
  local sz
  if s3_aws s3 cp --only-show-errors "$S3/jobs/$jobid/log" "$tmp/s3log" 2>/dev/null; then
    sz=$(plat_size "$tmp/s3log")
    if [ "$sz" -gt "$off" ]; then tail -c "+$((off + 1))" "$tmp/s3log"; off=$sz; fi
  fi
  s3_aws s3 cp --only-show-errors "$S3/jobs/$jobid/status.json" "$tmp/s3status" 2>/dev/null || return 1
  s3code=$(sed -n 's/.*"exit":\([0-9]*\).*/\1/p' "$tmp/s3status")
  s3code=${s3code:-1}
}

# cloud_follow: print the job's log as it grows; returns the job's exit status. A lost link is not a failed job.
# cloud_lost_check: 0 when the job is gone with its box, else 1 (AWS did not answer: unknown). Gone: no box is running
# (stopped, or none), or the running box was launched after the job was submitted ($job_iso: a spot stop and start, a
# replaced box). The job's S3 log is no signal: a stage may be silent for hours (space/: about 3 h).
cloud_lost_check() {
  [ -n "${job_iso:-}" ] || return 1
  cloud_find_lane 2>/dev/null || return 1
  [ -z "$lane_id" ] && return 0
  [[ "${lane_t%%.*}" > "$job_iso" ]] && return 0
  return 1
}

cloud_follow() {
  local off=0 down=0 door=0 chk=0 chunk=$tmp/chunk err=$tmp/chunk.err s n now s3code=1
  while :; do
    if ssh_ "$box" "sh job.sh poll $jobid $off" > "$chunk" 2> "$err"; then
      [ $down -eq 0 ] || echo "$tool: the ssh to the box is back" >&2
      down=0
      cat "$chunk"; n=$(plat_size "$chunk"); off=$((off + n))
      s=$(sed -n 's/^@@STATUS //p' "$err" | tail -1)
      case $s in
        "EXIT "*) return "${s#EXIT }" ;;
        NOTSTARTED) echo "$tool: the box has no such job" >&2; return 1 ;;
      esac
    else
      now=$(date +%s)
      if [ $down -eq 0 ]; then
        down=$now
        echo "$tool: lost the ssh to the box; the job keeps running there; following its S3 log (up to 30 s behind)" >&2
      fi
      if _follow_s3; then echo "$tool: the job ended while the ssh was down; its results are in S3" >&2; return "$s3code"; fi
      if [ $((now - chk)) -ge "${SP2_FOLLOW_CHECK:-60}" ]; then chk=$now
        if cloud_lost_check; then
          echo "$tool: the job is gone with its box (not running, or launched after the job was submitted at $job_iso): exit 255, the batch requeues it (its S3 log: $S3/jobs/$jobid/log)" >&2
          return 255
        fi
      fi
      if [ $((now - door)) -ge 60 ]; then door=$now; cloud_open_door 2>/dev/null || :; fi  # this machine's IP may have moved
      if [ $((now - down)) -ge "${SP2_FOLLOW_LOST:-600}" ] && cloud_find_lane 2>/dev/null && [ -z "$lane_id" ]; then
        echo "$tool: no ssh for $((now - down)) s and the box is gone from AWS: the job is lost (its S3 log: $S3/jobs/$jobid/log)" >&2
        return 1
      fi
    fi
    sleep "${SP2_FOLLOW_POLL:-2}"
  done
}

# cloud_status_settled: cloud_status, but an UNREACHABLE is asked again (SP2_SUBMIT_CHECK_N times, SP2_SUBMIT_CHECK_S s apart), and the job's
# own S3 log counts as proof that it started: a submit whose reply was lost may well have started the job.
cloud_status_settled() {
  local s i=0
  while :; do
    s=$(cloud_status)
    [ "$s" = UNREACHABLE ] || { echo "$s"; return; }
    if s3_aws s3 cp --only-show-errors "$S3/jobs/$jobid/log" - >/dev/null 2>&1; then echo RUNNING; return; fi
    i=$((i + 1)); [ $i -lt "${SP2_SUBMIT_CHECK_N:-12}" ] || { echo UNREACHABLE; return; }
    sleep "${SP2_SUBMIT_CHECK_S:-10}"
  done
}

# cloud_job <p> <cmd> [result path …]: submit and follow (tools/cloud-run.sh); the exit status. 255: the box has no such job (safe to run
# again). 75: it could not be told whether the job started (the box did not answer for the whole check): NOT 255, because the batch
# requeues a 255 and a job that did start would then run twice.
cloud_job() {
  local s
  if [ "${SP2_SHIP_LEGACY:-0}" = 1 ]; then cloud_job_attached "$1" "$2"; return; fi
  job_iso=$(date -u +%Y-%m-%dT%H:%M:%S)  # UTC, as LaunchTime is (cloud_lost_check compares them)
  if ! cloud_submit "$@"; then
    s=$(cloud_status_settled)
    case $s in
      NOTSTARTED) echo "$tool: could not start the job on the box ($s)" >&2; return 255 ;;
      UNREACHABLE) echo "$tool: the submit got no answer and the box does not say whether the job started; not running it again blind (its S3 log: $S3/jobs/$jobid/log)" >&2; return 75 ;;
    esac
  fi
  cloud_follow
}

# cloud_fetch_out <dir>: the job's results (S3 jobs/<id>/out/) into <dir>; 1 when they are not there (no
# status.json: the box could not publish) or the download failed (it resumes: run again)
cloud_fetch_out() {
  s3_aws s3 cp --only-show-errors "$S3/jobs/$jobid/status.json" "$tmp/job-status.json" >/dev/null 2>&1 || return 1
  # the build products the job wrote were published as a set (not part of out/): their hash, for tools/cloud-pull.sh
  sed -n 's/.*"assets":"\([0-9a-f]*\)".*/\1/p' "$tmp/job-status.json" > "$tmp/out_assets"
  mkdir -p "$1"
  s3_aws s3 sync --only-show-errors --no-progress "$S3/jobs/$jobid/out/" "$1/"
}

# cloud_back <dir> <path …>: the paths of the job's checkout into <dir> (S3 first, else tar over ssh)
cloud_back() {
  local d=$1 paths= f; shift
  mkdir -p "$d"
  if [ "${SP2_SHIP_LEGACY:-0}" != 1 ] && cloud_fetch_out "$d"; then return 0; fi
  for f in "$@"; do paths="$paths $(q "$f")"; done
  ssh_ "$box" "cd jobs/$jobid && tar -cf -$paths" | tar -C "$d" -xf -
}

# cloud_back_new <top> <since epoch> <ref> <short>: every file the job wrote (newer than its start
# mark; not the venv, node_modules, caches) into <top>, at the same relative paths: the job's checkout
# is a ship of the caller's, so a path written there is a path of the caller's. A file the caller
# changed since the ship is not overwritten: the job's copy goes to <top>/design/out/cloud/<short>/
# with a warning. "Changed" is decided by content where the snapshot <ref> has the file (its hash
# against <ref>'s: a file written in the same second as the ship is the snapshot's, an edit with
# the mtime put back is still an edit), else by mtime strictly after <since> (taken after the
# snapshot). 1 when the results could not be fetched (S3 or ssh); it can be run again.
cloud_back_new() {
  local top=$1 since=$2 ref=$3 short=$4 tar=$tmp/back.tar stage=$tmp/back f l h changed
  rm -rf "$stage"; mkdir -p "$stage"
  if [ "${SP2_SHIP_LEGACY:-0}" = 1 ] || ! cloud_fetch_out "$stage"; then
    ssh_ "$box" "sh job.sh back $jobid" > "$tar" || return 1  # (the stream always carries the mark: never empty)
    [ -s "$tar" ] || return 1
    rm -rf "$stage"; mkdir -p "$stage"
    tar -C "$stage" -xf "$tar" || return 1
  fi
  while IFS= read -r -d '' f; do
    f=${f#./}
    [ "$f" != .sp2-mark ] || continue
    l=$top/$f
    if [ -e "$l" ] || [ -L "$l" ]; then
      ! cmp -s "$stage/$f" "$l" || continue
      changed=0
      if h=$(git -C "$top" rev-parse -q --verify "$ref:$f" 2>/dev/null); then
        [ "$h" = "$(git -C "$top" hash-object -- "$l" 2>/dev/null)" ] || changed=1
      else
        [ "$(mtime_of "$l")" -le "$since" ] || changed=1
      fi
      if [ $changed -eq 1 ]; then
        l=$top/design/out/cloud/$short/$f
        echo "$tool: $f changed here since the ship: the job's copy is $l" >&2
      fi
    fi
    mkdir -p "$(dirname "$l")" && cp -p "$stage/$f" "$l" || return 1
  done < <(cd "$stage" && find . -type f -print0)
}
