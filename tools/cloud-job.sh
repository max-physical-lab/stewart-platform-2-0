#!/bin/sh
# On the box. Run as `sh ~/job.sh <mode> <id> …` (the caller's tools/cloud-job.sh as of the ship; tools/cloud-ship.sh
# leaves it there) or, for the verbs that need no job.sh, piped: `ssh box sh -s -- <mode> <id> …`. Shared state in ~
# (all of it survives between jobs on a warm box):
#   sp2.git          bare repo: every ref shipped so far (the next bundle is relative to them)
#   assets/<hash>/   web/assets + cad/out as sent (tools/cloud-store.sh)
#   nm/<hash>/       node_modules by package-lock hash
#   .cache/sp2-numba the kernels' cache (source/jitdir.py): shared by every job's checkout
#   jobs/<id>/       one job: a worktree + its own .venv (uv's cache makes `uv sync` seconds)
#   jobs/<id>.{cmd,paths,env,log,pid,exit,out/}   the detached job's command, result paths, env, log, pid, exit, results
# A job is DETACHED: `submit` starts it as the systemd unit sp2-job-<id> and returns at once; it runs, logs to
# jobs/<id>.log and publishes (log every 30 s; results and status.json when it ends) to
# s3://$SP2_BUCKET/jobs/<id>/ whether or not anybody is connected. The caller follows with `poll` over short ssh
# calls, falling back to the S3 copies when the link is down. No ssh connection holds the job.
# Modes:
#   gitfetch <id> <sha> <url>  fetch commit <sha> from GitHub with the read-only deploy key (SSM /sp2/deploy-key)
#   hwcget <id> <rev>        ~/hwc-<id>.bundle (hw-console at <rev>, tools/cloud-hwc.sh) into ~/hwc.git, the job's hwc source
#   patchget <id> <s3 key>   a big patch from S3 to ~/patch-<id>.diff (a small one comes down the ssh as that file)
#   prep <id> <ref> <hash> [patch file]  worktree of <ref> in jobs/<id> (the patch, a `git diff --binary`, applied: the caller's uncommitted changes), assets copied in, node_modules linked
#   submit <id> <p> <cmd> [path …]  start the job (p processes in the lane); result paths: those paths of the checkout,
#                            none: every file the job wrote (newer than its start mark). Prints SUBMITTED.
#   poll <id> <offset>       stdout: the log from byte <offset>; stderr: "@@STATUS RUNNING|EXIT <n>|NOTSTARTED" (read first,
#                            so a log that ends with the status is complete)
#   status <id>              EXIT <n> | RUNNING | NOTSTARTED
#   run  <id> <p> <cmd>      the same body attached to this ssh (SP2_SHIP_LEGACY=1: no unit, no S3)
#   back <id>                tar of what the job wrote (newer than its start mark): the results when S3 is not used
#   finish <id>              stop what still runs in jobs/<id>, remove it, keep the last 6 refs and 3 asset sets
#   busy x                   what keeps the box from being stopped, one line each (exit 0 = busy): an active sp2-job-* unit, a
#                            process in ~/jobs, a fresh lease. Nothing printed, exit 1 = free
#   lease <name> / release <name>  ~/lease/<name> touched (renewed every minute by a cloud-batch run, which holds the box
#                            between its jobs; the idle watchdog and `busy` count a lease younger than $SP2_LEASE_MIN, 10 min) / removed
set -eu
mode=$1 id=$2; shift 2
export PATH=$HOME/shims:$HOME/.local/bin:/usr/local/bin:$PATH
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1  # one BLAS summation order on every box (tests/conftest.py sets the same)
export MKL_NUM_THREADS=1 NUMEXPR_NUM_THREADS=1 NUMBA_NUM_THREADS=1  # a worker is one thread: running more processes than cores (cloud-batch-cpu.sh) is extra processes, never threads x processes
cd ~
case $mode in prep|finish|gitfetch|hwcget) exec 9>>~/git.lock; flock 9 ;; esac  # jobs share one bare repo: one at a time in it

newer() {  # NUL-separated paths of what the job wrote (not the venv, node_modules, caches), relative to jobs/<id>; $xprune: more to leave out
  find . \( -path ./.venv -o -path ./node_modules -o -path ./.git -o -name __pycache__ -o -name .pytest_cache -o -name .ruff_cache ${xprune:-} \) -prune \
    -o -type f -newer .sp2-mark ! -name .sp2-mark -print0
}
hwc_private() {  # hwc_private <checkout>: refuse a checkout whose uv.lock pins a rev of the private hwc (max-physical-lab/hw-console)
  # that ~/hwc.git lacks: the box has no key for that repo, the caller ships each pinned rev as a bundle (tools/cloud-hwc.sh `hwc_ship`)
  for r in $(grep -oE 'max-physical-lab/hw-console\?rev=[0-9a-f]{40}' "$1/uv.lock" 2>/dev/null | sed 's/.*rev=//' | sort -u); do
    git -C "$HOME/hwc.git" cat-file -e "$r^{commit}" 2>/dev/null && continue
    echo "cloud-job: hw-console $r (pinned by uv.lock) is not in ~/hwc.git: the caller ships it with the code (tools/cloud-hwc.sh); ship this job through tools/cloud-run.sh" >&2
    return 78
  done
}
hwc_env() {  # git (uv's git fetch) reads the hwc GitHub URL from ~/hwc.git; never a credential prompt
  export GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0="url.file://$HOME/hwc.git.insteadOf" GIT_CONFIG_VALUE_0=https://github.com/max-physical-lab/hw-console GIT_TERMINAL_PROMPT=0
}
body() {  # uv sync, then the command in tools/lane.sh (p processes; the box's RAM sizes the lane)
  p=$1 cmd=$2
  ts=$(date +%s)
  cd "jobs/$id"
  mem=$(awk '/MemTotal/ {print int($2/1048576)}' /proc/meminfo)
  echo "box: $(nproc --all) vCPU, ${mem} GB, $(uname -m); job $id, $p processes, numba cache $(du -sh ~/.cache/sp2-numba 2>/dev/null | cut -f1)"
  hwc_private . || return $?
  hwc_env  # (the command's own `uv run` syncs through it too)
  uv sync --frozen -q || return $?  # (the caller runs body inside `||`, where set -e is off)
  echo "@@SP2 setup=$(($(date +%s) - ts))"  # (tools/cloud_kpi.py: venv sync before the command)
  touch .sp2-mark; sleep 1  # what the job writes is newer than this (`back`)
  # The lane is ~/lane.sh, the caller's tools/lane.sh as of the ship. Its slots are half GB of the RAM jobs may hold (90 % of the
  # box: SP2_LANE_MEMGB); a process takes what it holds at its peak (-m: SP2_JOB_GB, the caller's measured estimate) or its share of
  # the vCPUs (2 processes a vCPU: jobs hold their slots through serial phases, so 1× left the box at load 7 of 32), whichever is
  # more. EVERY job of the box goes through it, a batch job and a gate alike: nothing oversubscribes the RAM (at 40 batch slots on
  # 62 GB a gate's workers died of memory), and SP2_LANE_PRIO (0 gate … 3 filler) orders the jobs waiting for room.
  # SP2_ON_BOX: a lane.sh called by the job does not forward again. SP2_NO_STAGES: no tools/stages.py wrapper (~/lane.sh has no stages.py beside it,
  # and this script already keeps the job's log, status and peak; its same-command refusal would refuse a batch's sibling jobs).
  # An opportunistic job (SP2_OPP: the batch started it on the box's measured idle room, tools/cloud-batch-opp.sh) is not charged to the RAM the guaranteed jobs hold:
  # a lane of its own (a slot a process, SP2_OPP_SLOTS = 128 for all of them), so it neither waits behind a job's charged peak nor makes a guaranteed one wait.
  lane_unset=
  if [ -n "${SP2_OPP:-}" ]; then lane_unset="-u SP2_LANE_MEMGB" lane_mem="SP2_LANE_SLOTS=${SP2_OPP_SLOTS:-128} SP2_LANE_DIR=$HOME/lane-opp"
  else lane_mem="SP2_LANE_MEMGB=${SP2_LANE_MEMGB:-$(awk '/MemTotal/ { printf "%d", $2 / 1048576 * 0.9 }' /proc/meminfo 2>/dev/null)}"; fi
  env $lane_unset SP2_ON_BOX=1 SP2_NO_STAGES=1 SP2_LANE_CPU=1 $lane_mem \
    SP2_LANE_PRIO="${SP2_LANE_PRIO:-1}" sh ~/lane.sh -m "${SP2_JOB_GB:-2}" "$p" sh -c "$cmd"  # lockf, sysctl: ~/shims
}
peakwatch() {  # (run in the background: exec makes $! the python itself) every 2 s the resident memory of the processes whose cwd is in this job's checkout (what tools/clouddash/sampler.py
  # reports per job); the largest sum so far in jobs/<id>.peak (GB). The job's log ends with `@@SP2 peak_gb=<GB> p=<processes>`
  # and the caller learns it (tools/cloud_mem.py): the next estimate of this kind of job is measured, not a flat guess.
  command -v python3 >/dev/null 2>&1 || return 0
  exec python3 - "$HOME/jobs/$id" "$HOME/jobs/$id.peak" <<'PY'
import os, sys, time
d, out = sys.argv[1], sys.argv[2]
page, peak = os.sysconf("SC_PAGE_SIZE"), 0
while True:
    tot = 0
    for pid in os.listdir("/proc"):
        try:
            cwd = os.readlink(f"/proc/{pid}/cwd")
            if cwd != d and not cwd.startswith(d + "/"):
                continue
            with open(f"/proc/{pid}/statm") as f:
                tot += int(f.read().split()[1]) * page
        except (OSError, IndexError, ValueError):
            continue
    if tot > peak:
        peak = tot
        with open(out, "w") as f:
            f.write(f"{peak / 2**30:.2f}\n")
    time.sleep(2)
PY
}
cpu_used() {  # sets $cpu_s: the CPU seconds the job used so far, all its processes. The unit's own cgroup (v2 cpu.stat usage_usec: the same number as systemd's
  # CPUUsageNSec, children and leftovers included); without the unit (SP2_NO_SYSTEMD, the nohup path) the CPU time of the children this shell has reaped (`times`: a
  # redirection and no pipe, a forked `times` would read its own empty counters). Empty when neither says. tools/cloud_cpu.py learns cpu_s / wall_s / p.
  cpu_s= cu_f= cu_cg=$(sed -n 's/^0:://p' "${SP2_PROC_CGROUP:-/proc/self/cgroup}" 2>/dev/null | head -1) || cu_cg=
  case $cu_cg in */sp2-job-"$id".service) cu_f="${SP2_CGROUP_ROOT:-/sys/fs/cgroup}$cu_cg/cpu.stat" ;; esac  # (any other cgroup is the ssh session's, not the job's)
  if [ -n "$cu_f" ] && [ -r "$cu_f" ]; then cpu_s=$(awk '$1 == "usage_usec" { printf "%.1f", $2 / 1000000 }' "$cu_f" 2>/dev/null) || cpu_s=; fi
  if [ -z "$cpu_s" ]; then
    times > "$HOME/jobs/$id.times" 2>/dev/null || :
    cpu_s=$(awk 'NR == 2 { for (i = 1; i <= NF; i++) { split($i, a, /[ms]/); s += a[1] * 60 + a[2]; k = 1 } if (k) printf "%.1f", s }' "$HOME/jobs/$id.times" 2>/dev/null) || cpu_s=
    rm -f "$HOME/jobs/$id.times"
  fi
}
s3up() {  # s3up <file> <key under jobs/<id>/>: best effort (the results are also fetchable over ssh)
  aws s3 cp --only-show-errors "$1" "s3://$SP2_BUCKET/jobs/$id/$2" >/dev/null 2>&1
}
products() {  # the job's web/assets + cad/out, when it wrote some (not just read them): published as a manifest + objects
  [ -n "${SP2_BUCKET:-}" ] && [ -f "$HOME/tools/cloud-publish.sh" ] && command -v aws >/dev/null 2>&1 || return 0
  as=; [ "$1" != 0 ] || [ -z "${SP2_PUBLISH_AS:-}" ] || as="--as $SP2_PUBLISH_AS"  # only a job that succeeded moves the pointer
  SP2_S3_PAR=16 bash "$HOME/tools/cloud-publish.sh" "$HOME/jobs/$id" --if-changed "$(cat "jobs/$id.ah" 2>/dev/null || echo none)" \
    --job "$id" --sha "${SP2_PUBLISH_SHA:-}" $as 2>> "jobs/$id.log"
}
publish() {  # the results to s3://…/jobs/<id>/out/, then status.json (its existence = the results are complete)
  [ -n "${SP2_BUCKET:-}" ] && command -v aws >/dev/null 2>&1 || return 0
  rm -rf "jobs/$id.out"; mkdir -p "jobs/$id.out"
  if [ -s "jobs/$id.paths" ]; then
    (cd "jobs/$id" && while IFS= read -r f; do [ ! -e "$f" ] || cp -al --parents "$f" "../$id.out/"; done < "../$id.paths")
  elif [ -f "jobs/$id/.sp2-mark" ]; then  # (published build products are pulled on demand: tools/cloud-pull.sh, not part of the results)
    (cd "jobs/$id" && xprune=${4:+"-o -path ./web/assets -o -path ./cad/out"}; newer | xargs -0 -r cp -al --parents -t "../$id.out/")
  fi
  aws s3 sync --only-show-errors --no-progress "jobs/$id.out/" "s3://$SP2_BUCKET/jobs/$id/out/" >/dev/null 2>&1 || return 0
  rm -rf "jobs/$id.out"
  s3up "jobs/$id.log" log
  printf '{"id":"%s","exit":%s,"start":%s,"end":%s,"wall":%s%s}\n' "$id" "$1" "$2" "$3" "$(($3 - $2))" "${4:+,\"assets\":\"$4\"}" > "jobs/$id.status.json"
  s3up "jobs/$id.status.json" status.json
}

case $mode in
lease) mkdir -p ~/lease && : > ~/lease/"$id"
  # a held box is not stopped by its own hard cap either: each renewal re-arms `shutdown -h +MAX` (cloud_userdata), so MAX counts from the last
  # renewal, a dead-man for a batch that died (2026-10-20 r5: the cap stopped the box 4 h after its boot under a live batch, 14 jobs lost)
  # (a failed re-arm is written to ~/cap-rearm.err and to stderr: `cloud-up.sh --lease` passes it on; not into ~/lease, every file there is a hold)
  cap=${SP2_CAP_FILE:-/etc/sp2-max-min}
  if [ -r "$cap" ] && ! sudo -n shutdown --no-wall -h +"$(cat "$cap")" > ~/cap-rearm.err 2>&1; then
    echo "cloud-job: lease $id: re-arming the hard cap failed: $(head -c 300 ~/cap-rearm.err)" >&2; exit 1
  fi
  rm -f ~/cap-rearm.err ;;
release) rm -f ~/lease/"$id" ;;
busy)
  b=1
  systemctl list-units 'sp2-job-*' --state=active,activating --no-legend --plain 2>/dev/null | awk '{ print "job unit " $1 }' | grep . && b=0
  for c in /proc/[0-9]*/cwd; do
    case $(readlink "$c" 2>/dev/null) in "$HOME"/jobs/*) echo "process in ~/jobs (pid ${c#/proc/})"; b=0; break ;; esac
  done
  find ~/lease -type f -mmin "-${SP2_LEASE_MIN:-10}" 2>/dev/null | sed 's|.*/|lease |' | grep . && b=0
  # a job still being shipped (its first ship call leaves jobs/<id>.shipping, the submit removes it): no unit, no process yet
  find ~/jobs -maxdepth 1 -name '*.shipping' -mmin "-${SP2_SHIP_MIN:-30}" 2>/dev/null | sed 's|.*/|shipping |; s|\.shipping$||' | grep . && b=0
  exit $b ;;
gitfetch)  # the commit from GitHub, not from the caller's uplink; 1: not possible (the caller sends a bundle)
  sha=$1 url=$2
  key=$HOME/.ssh/sp2-deploy
  mkdir -p ~/.ssh; chmod 700 ~/.ssh
  [ -s "$key" ] || { aws ssm get-parameter --name /sp2/deploy-key --with-decryption --query Parameter.Value --output text > "$key.new" \
    && chmod 600 "$key.new" && mv "$key.new" "$key"; }
  # github.com's ed25519 host key (the fingerprint is the one https://api.github.com/meta publishes)
  echo "github.com ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl" > ~/.ssh/sp2-known-hosts
  [ -d sp2.git ] || git init -q --bare sp2.git
  GIT_SSH_COMMAND="ssh -i $key -o IdentitiesOnly=yes -o BatchMode=yes -o StrictHostKeyChecking=yes -o UserKnownHostsFile=$HOME/.ssh/sp2-known-hosts" \
    git -C sp2.git fetch -q "$url" "$sha:refs/heads/in-$id"
  git -C sp2.git update-ref -d "refs/heads/in-$id"
  git -C sp2.git cat-file -e "$sha^{commit}"
  ;;
hwcget)  # one hw-console rev from the caller's bundle; HEAD names it (uv fetches HEAD and refs/heads/*)
  rev=$1 b=$HOME/hwc-$id.bundle
  [ -d hwc.git ] || git init -q --bare hwc.git
  r=0; git -C hwc.git fetch -q "$b" "refs/heads/pin-$rev:refs/heads/pin-$rev" && git -C hwc.git cat-file -e "$rev^{commit}" \
    && git -C hwc.git symbolic-ref HEAD "refs/heads/pin-$rev" || r=$?
  rm -f "$b"; exit $r ;;
patchget)  # a big patch comes from S3, not down the ssh pipe
  aws s3 cp --only-show-errors "s3://${SP2_BUCKET:?}/$1" "$HOME/patch-$id.diff" ;;
prep)
  ref=$1 hash=$2 patch=${3:-}
  git -C sp2.git update-ref "refs/heads/j-$id" "$ref"
  git -C sp2.git worktree add -q --detach "$HOME/jobs/$id" "$ref"
  if [ -n "$patch" ]; then git -C "jobs/$id" apply --binary --whitespace=nowarn "$HOME/$patch" && rm -f "$HOME/$patch"; fi
  cp -a "assets/$hash/." "jobs/$id/"; echo "$hash" > "jobs/$id.ah"
  cd "jobs/$id"
  if [ -f package-lock.json ]; then
    h=$(sha256sum package-lock.json | cut -c1-16)
    (flock 8; [ -d ~/nm/$h/node_modules ] || { mkdir -p ~/nm/$h; cp package.json package-lock.json ~/nm/$h/
      cd ~/nm/$h && npm ci --silent --no-audit --no-fund; }) 8>>~/nm.lock
    ln -s ~/nm/$h/node_modules node_modules
  fi ;;
submit)
  p=$1 cmd=$2; shift 2
  hwc_private "jobs/$id" || exit $?  # at once, not after the job has queued and failed in its log
  # jobs/<id>.started: the command may have run (a dropped ssh is not a failed job); jobs/<id>.exit: its own exit status
  # (a stale .pid of an earlier run of this id would read as "lost", EXIT 137, until drun writes its own)
  rm -f "jobs/$id.exit" "jobs/$id.status.json" "jobs/$id.pid"; : > "jobs/$id.started"; : > "jobs/$id.log"
  printf '%s' "$cmd" > "jobs/$id.cmd"
  : > "jobs/$id.paths"; for f in "$@"; do printf '%s\n' "$f" >> "jobs/$id.paths"; done
  printf 'SP2_BUCKET=%s\nAWS_DEFAULT_REGION=%s\nSP2_PUBLISH_AS=%s\nSP2_PUBLISH_SHA=%s\nSP2_JOB_GB=%s\nSP2_LANE_PRIO=%s\nSP2_OPP=%s\n' "${SP2_BUCKET:-}" "${AWS_DEFAULT_REGION:-ap-northeast-1}" "${SP2_PUBLISH_AS:-}" "${SP2_PUBLISH_SHA:-}" "${SP2_JOB_GB:-2}" "${SP2_LANE_PRIO:-1}" "${SP2_OPP:-}" > "jobs/$id.env"
  if [ -z "${SP2_NO_SYSTEMD:-}" ] && command -v systemd-run >/dev/null 2>&1 && sudo -n true 2>/dev/null; then
    sudo systemd-run -q --unit "sp2-job-$id" --collect --uid "$(id -u)" --gid "$(id -g)" --working-directory "$HOME" \
      -p "StandardOutput=append:$HOME/jobs/$id.log" -p "StandardError=append:$HOME/jobs/$id.log" --setenv "HOME=$HOME" \
      ${SP2_OPP:+-p OOMScoreAdjust=1000 -p OOMPolicy=kill} sh "$HOME/job.sh" drun "$id" "$p" || { rm -f "jobs/$id.started"; exit 1; }
    rm -f "jobs/$id.shipping"  # (the unit holds the box from here)
  else  # no systemd (or no sudo): still detached from this ssh
    s=; ! command -v setsid >/dev/null 2>&1 || s=setsid
    $s nohup sh "$HOME/job.sh" drun "$id" "$p" >> "jobs/$id.log" 2>&1 < /dev/null &
    rm -f "jobs/$id.shipping"
  fi
  echo SUBMITTED ;;
drun)  # the detached body (the unit's command)
  p=$1 cmd=$(cat "jobs/$id.cmd")
  set -a; . "$HOME/jobs/$id.env"; set +a
  echo $$ > "jobs/$id.pid"
  [ -z "${SP2_OPP:-}" ] || echo 1000 2>/dev/null > /proc/self/oom_score_adj || :  # (opportunistic: what this shell starts is the kernel's first victim; also without systemd)
  t0=$(date +%s)
  ( while sleep "${SP2_LOG_SYNC:-30}"; do s3up "jobs/$id.log" log; done ) & syncer=$!
  rm -f "jobs/$id.peak"; peakwatch & pw=$!
  r=0; ( body "$p" "$cmd" ) || r=$?
  kill $syncer $pw 2>/dev/null || :
  [ ! -s "jobs/$id.peak" ] || echo "@@SP2 peak_gb=$(cat "jobs/$id.peak") p=$p" >> "jobs/$id.log"
  t1=$(date +%s)
  cpu_used; [ -z "$cpu_s" ] || echo "@@SP2 cpu_s=$cpu_s wall_s=$((t1 - t0)) p=$p" >> "jobs/$id.log"  # (the batch learns the share of its n that a kind of job burns: tools/cloud_cpu.py)
  ah_pub=$(products "$r") || ah_pub=
  publish "$r" "$t0" "$(date +%s)" "$ah_pub" || :
  echo "@@SP2 publish=$(($(date +%s) - t1))" >> "jobs/$id.log"  # (build products + results to S3; tools/cloud_kpi.py)
  echo "$r" > "jobs/$id.exit.tmp" && mv "jobs/$id.exit.tmp" "jobs/$id.exit"  # last: a caller that sees it can fetch the results
  exit "$r" ;;
run)  # attached (SP2_SHIP_LEGACY=1): the old protocol, output on this ssh
  p=$1 cmd=$2
  rm -f "jobs/$id.exit"; : > "jobs/$id.started"
  r=0; ( body "$p" "$cmd" ) || r=$?
  echo "$r" > "jobs/$id.exit"
  exit "$r" ;;
status|poll)  # EXIT <n> | RUNNING | NOTSTARTED
  if [ -f "jobs/$id.exit" ]; then s="EXIT $(cat "jobs/$id.exit")"
  elif [ -f "jobs/$id.started" ]; then
    s=RUNNING  # a job whose process is gone without an exit file (killed, the box rebooted) is lost, not running
    if [ -f "jobs/$id.pid" ] && ! kill -0 "$(cat "jobs/$id.pid")" 2>/dev/null && [ ! -f "jobs/$id.exit" ]; then s="EXIT 137"; fi
  else s=NOTSTARTED; fi
  if [ "$mode" = status ]; then echo "$s"
  else
    off=${1:-0}
    echo "@@STATUS $s" >&2
    tail -c "+$((off + 1))" "jobs/$id.log"
  fi ;;
back)  # the mark itself goes first: the stream is never empty, and a missing job dir fails here
  cd "jobs/$id"
  { printf './.sp2-mark\0'; newer; } | tar --null -T - -cf - ;;
finish)
  sudo -n systemctl stop "sp2-job-$id" 2>/dev/null || :
  for d in /proc/[0-9]*; do  # whatever still has the job dir as its cwd (a dropped ssh does not stop its children)
    c=$(readlink "$d/cwd" 2>/dev/null || :)
    case $c in "$HOME/jobs/$id"|"$HOME/jobs/$id"/*) kill -9 "${d#/proc/}" 2>/dev/null || : ;; esac
  done
  git -C sp2.git worktree remove --force "$HOME/jobs/$id" 2>/dev/null || rm -rf "jobs/$id"
  rm -rf "jobs/$id.started" "jobs/$id.exit" "jobs/$id.cmd" "jobs/$id.paths" "jobs/$id.env" "jobs/$id.pid" "jobs/$id.out" "jobs/$id.status.json" "jobs/$id.ah" "jobs/$id.shipping" "jobs/$id.peak"
  find jobs -maxdepth 1 -name '*.log' -mtime +2 -delete 2>/dev/null || :  # (the log of a job just finished stays: the caller may still read it)
  # a finished job whose caller never came back to finish it (it lost the link for good, or died): its results are in S3
  for e in jobs/*.exit; do
    [ -f "$e" ] && [ -n "$(find "$e" -mmin +360)" ] || continue
    j=${e#jobs/}; j=${j%.exit}
    git -C sp2.git worktree remove --force "$HOME/jobs/$j" 2>/dev/null || rm -rf "jobs/$j"
    rm -rf "jobs/$j.started" "jobs/$j.exit" "jobs/$j.cmd" "jobs/$j.paths" "jobs/$j.env" "jobs/$j.pid" "jobs/$j.out" "jobs/$j.status.json" "jobs/$j.ah"
  done
  git -C sp2.git worktree prune
  # Housekeeping never touches another caller's live job: a ref whose job dir exists stays, an asset set is
  # removed only when it is not one of the 3 newest AND untouched for an hour (a prep may be copying it).
  git -C sp2.git for-each-ref --sort=-committerdate --format='%(refname)' refs/heads/j-\* | tail -n +7 \
    | while read -r r; do [ -d "jobs/${r#refs/heads/j-}" ] || git -C sp2.git update-ref -d "$r"; done
  # (only the 16-hex asset sets: assets/objects is the store, assets/none the empty set; the loop's status must not end the script)
  ls -dt assets/????????????????/ 2>/dev/null | tail -n +4 | while read -r d; do [ -z "$(find "$d" -maxdepth 0 -mmin +60)" ] || rm -rf "$d"; done
  true ;;
esac
