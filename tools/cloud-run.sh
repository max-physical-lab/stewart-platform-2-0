#!/bin/bash
# bash tools/cloud-run.sh [flags] <ref|@work> '<command>' [path …]: run a command
# of a commit on AWS Graviton (c8g), copy the named paths back to
# design/out/cloud/<short ref>/. Opt-in since 2026-10-23 (the cloud is reserved for the formal RL phase): the heavy lane is
# oscar's and felix's own (tools/lane.sh, tools/felix-run.sh).
#
#   bash tools/cloud-up.sh                      # once per session: the warm box (idle 20 min, then it terminates itself)
#   bash tools/cloud-run.sh HEAD 'npm run space' web/assets design/out
#
# Warm: a lane box that tools/cloud-up.sh started is used when it is up; jobs
# share it concurrently through tools/lane.sh on the box (sized to its RAM),
# each in its own worktree + venv, sharing the numba cache (~/.cache/sp2-numba),
# node_modules and uv's cache; bootstrap and kernel compiles are paid once per
# session. Cold (no lane, or --cold): a box of its own, bootstrapped, used for
# this one job and terminated on every exit path (trap), spot unless --on-demand.
# Code goes as a git bundle of only what the box lacks (no GitHub credentials
# there); the build products (web/assets, cad/out: this working tree's) as a
# tar when their hash is new. `@work` = HEAD plus the working tree's changes,
# untracked files included (a commit made in a temporary index; nothing of
# yours is touched). The job runs detached on the box (tools/cloud-job.sh) and this follows its log; a lost ssh does not end it.
#
# Money: spot, the box's own `shutdown -h +MAX` (hard cap; instance-initiated
# shutdown = terminate), the lane's idle watchdog, this script's trap, and
# tools/cloud-gc.sh for what all of them missed. Everything is tagged sp2=1.
#
# Flags:  -t TYPE        cold box type (default c8g.8xlarge; c8g.4xlarge fits the on-demand quota)
#         --on-demand    cold box on demand (CLOUD_OD_TYPE unless -t: the quota is 16 vCPU)
#         --fallback     cold box spot, on demand if there is no capacity
#         --cold         ignore a warm lane
#         --up           no lane up: start one (tools/cloud-up.sh), then use it
#         -w N           processes the job takes in the lane (default: half the box's vCPUs, so two jobs fit)
#         --max-min N    cold box self-destruct after N minutes (default 120)
#         --allow-tests  let a test command through (see below)
#         --mem GB       what each process holds at its peak (the box's lane charges it; default: tools/cloud_mem.py, from measured peaks)
#         --lane-prio N  0 test gate (test:changed; leaves $CLOUD_STATE/gate.<pid>, which holds the batch), 1 normal (default); batch jobs 1 gate … 4 filler: who gets the box's room first when jobs wait for memory
#         --opp          preemptible (tools/cloud-batch-opp.sh): the job's processes run at oom_score_adj 1000, so the kernel kills them first, in a lane of their own
#         --assets AH    the build products are the S3 set AH (a queued job's spec, tools/cloud-batch.sh): this tree's files are not read
#         --dry-run      validate the exact launch spec (`aws ec2 run-instances --dry-run`) and stop
#
# Not for: `npm test` / `test:changed` / pytest (refused unless --allow-tests:
# the tests marked `timing` are RTF or wall-time measurements (only this Mac's clock counts;
# `npm run test:changed` splits them for you), and RTF or
# timing measurements (another CPU: on oscar). For: `npm run space|assets|
# delivery`, `space.audit`, studies, batteries, non-timing tests, A/B of two
# commits on the same box (diff the two outputs).
#
# A baked image: bootstrap is ~3–4 min (about $0.04 of spot) and a warm box
# pays it once, so none is kept. To bake one by hand (a snapshot of ~8 GB used
# is ~$0.40/month): start a box, `aws ec2 create-image --instance-id <id> --name
# sp2-base`, put the ami- id in CLOUD_AMI_CACHE (tools/cloud.env), terminate.
set -eu
(set -o pipefail) 2>/dev/null && set -o pipefail
main() {
  tool=cloud-run
  . "$(dirname "$0")/cloud-lib.sh"
  . "$here/cloud-ship.sh"
  . "$here/cloud-follow.sh"
  type= od=0 fb=0 max=120 tests=0 dry=0 cold=0 up=0 p= job_gb= lane_prio= opp=
  while [ $# -gt 0 ]; do case $1 in
    -t) type=${2:?}; shift 2 ;;
    -w) p=${2:?}; shift 2 ;;
    --on-demand) od=1; shift ;;
    --fallback) fb=1; shift ;;
    --cold) cold=1; shift ;;
    --up) up=1; shift ;;
    --max-min) max=${2:?}; shift 2 ;;
    --allow-tests) tests=1; shift ;;
    --dry-run) dry=1; shift ;;
    --assets) export SP2_SHIP_AH=${2:?}; shift 2 ;;
    --mem) job_gb=${2:?}; shift 2 ;;
    --lane-prio) lane_prio=${2:?}; shift 2 ;;
    --opp) opp=1; shift ;;
    -*) echo "$tool: unknown flag $1" >&2; exit 2 ;;
    *) break ;;
  esac; done
  [ $# -ge 2 ] || { echo "usage: bash tools/cloud-run.sh [flags: see the header] <ref|@work> '<command>' [path …]" >&2; exit 2; }
  case $max in ''|*[!0-9]*) echo "$tool: --max-min wants minutes" >&2; exit 2 ;; esac
  case "$p" in *[!0-9]*) echo "$tool: -w wants a number" >&2; exit 2 ;; esac
  case "$job_gb" in *[!0-9.]*|.*) echo "$tool: --mem wants GB (a number)" >&2; exit 2 ;; esac
  case "$lane_prio" in *[!0-9]*) echo "$tool: --lane-prio wants a number" >&2; exit 2 ;; esac
  cmd=$2
  # a gate (--lane-prio 0) tells the batch runner of this machine that it is on its way, from now until it ends: the batch starts nothing new meanwhile
  # and the memory it frees goes to the gate (tools/cloud-batch-mem.sh set_budget)
  if [ "$lane_prio" = 0 ]; then gate_mark=$CLOUD_STATE/gate.$$; date +%s > "$gate_mark"; fi
  [ -n "$job_gb" ] || [ "$lane_prio" != 0 ] || job_gb=$(gate_mem_gb) || job_gb=  # a gate: what gates measured (cloud-state.sh)
  [ -n "$job_gb" ] || job_gb=$(uv run --no-project python "$here/cloud_mem.py" est "$cmd" 2>/dev/null) || job_gb=
  gate_need() {  # a gate's marker also says the memory it will hold (MB: processes x GB each), once both are known: the batch stops opportunistic jobs only for a gate that is short of it
    [ -n "${gate_mark:-}" ] && [ -n "$p" ] && [ -n "$job_gb" ] || return 0
    echo "$(cut -d' ' -f1 "$gate_mark") $(awk -v g="$job_gb" -v n="$p" 'BEGIN { printf "%d", g * n * 1024 }')" > "$CLOUD_STATE/.gate-new.$$" && mv -f "$CLOUD_STATE/.gate-new.$$" "$gate_mark" || :
  }
  gate_need
  top=$(git rev-parse --show-toplevel)
  mode=spot; [ $od -eq 0 ] || mode=od
  [ -n "$type" ] || { type=$CLOUD_TYPE; [ $od -eq 0 ] || type=$CLOUD_OD_TYPE; }
  tmp=$(mktemp -d "${TMPDIR:-/tmp}/sp2-cloud.XXXXXX")
  iid= cidr= tmpref= pid= jobid= box=
  trap cloud_cleanup EXIT
  trap '[ -z "$pid" ] || kill $pid 2>/dev/null || :; exit 130' INT TERM
  if [ $dry -eq 1 ]; then cloud_dry $mode "$type" oneshot "$max" 0; exit $?; fi

  case $1 in
    @work)  # HEAD + the working tree, as a commit of a temporary index
      cloud_work_ref ;;
    *) ref=$(git rev-parse --verify "$1^{commit}"); short=$(git rev-parse --short "$ref")
      if [ -z "${SP2_SHIP_AH:-}" ] && { [ "$ref" != "$(git rev-parse HEAD)" ] || ! git diff --quiet HEAD 2>/dev/null; }; then
        echo "$tool: the assets (web/assets, cad/out) are this working tree's, built from other sources than $short's" >&2
      fi ;;
  esac
  shift 2
  case " $cmd " in
    *"npm test"*|*"npm run test"*|*pytest*|*test:changed*)
      [ $tests -eq 1 ] || { echo "$tool: refused: tests marked timing measure this Mac's clock (-m 'not timing' leaves them out; npm run test:changed -- --remote). --allow-tests overrides." >&2; exit 2; } ;;
  esac
  # unavail <reason> <message>: no box for this job (exit 69). The reason is a tag callers read: nokey (there is no cloud on this machine at
  # all), budget (the total spend is at the cap), ship (the code or build products did not reach the box), box (anything else: AWS, boot, ssh).
  # Exit 66 (`@@SP2 unavailable=gone`, SET-GONE): the --assets set a queued job was made with is no longer in S3 (confirmed by a 404, not a failed link): it never comes back, so no retry.
  unavail() { echo "$tool: $2" >&2; echo "@@SP2 unavailable=$1" >&2; exit 69; }
  why_not() { cloud_budget_ok >/dev/null 2>&1 && echo "$1" || echo budget; }  # why_not <default reason>: a launch that failed over the budget is budget
  [ -f "$CLOUD_KEY_FILE" ] || unavail nokey "no key $CLOUD_KEY_FILE"
  back=$top/design/out/cloud/$short

  cloud_open_door || unavail box "could not open the SSH door (checkip or AWS did not answer)"
  t0=$(date +%s)
  lane_id= lane_ip=
  stopped_id= resumed=0
  if [ $cold -eq 0 ]; then  # a running lane, else a stopped one started again; a new box only when there is no lane box at all
    cloud_lane_or_resume || unavail box "AWS did not answer (describe-instances failed 3 times)"
    [ -n "$lane_id" ] || [ -z "$stopped_id" ] || unavail "$(why_not box)" "the stopped lane box $stopped_id would not start; not launching another (the spot quota is one lane box). bash tools/cloud-up.sh retries"
  fi
  if [ -z "$lane_id" ] && [ $up -eq 1 ]; then
    bash "$here/cloud-up.sh" ${type:+-t "$type"} || unavail "$(why_not box)" "cloud-up could not give a lane box"
    cloud_find_lane || unavail box "AWS did not answer (describe-instances)"
    # --up asked for the warm lane: none after it is an error, not a cold box of its own
    [ -n "$lane_id" ] || unavail box "--up: cloud-up succeeded but no running instance is tagged sp2-role=lane (untagged box? tools/cloud-gc.sh)"
  fi
  if [ -n "$lane_id" ]; then
    box=ubuntu@$lane_ip where="warm lane $lane_id"
  else
    cloud_start $mode "$type" oneshot "$max" 0 "$short" $fb || unavail "$(why_not box)" "could not start a box"
    if [ $resumed -eq 1 ]; then cloud_adopt_resumed; box=ubuntu@$lane_ip where="warm lane $lane_id (resumed)"  # (the quota was full: it started the stopped lane box)
    else where="$mode $_t $iid"; fi
  fi
  [ -n "$p" ] || p=$(( $(ssh_ "$box" nproc --all) / 2 ))
  gate_need
  t1=$(date +%s)
  cloud_ship_retry "$ref" "$short-$$" || {
    ship_rc=$?
    if [ $ship_rc -eq 66 ]; then  # the queued build products are gone from S3: no box and no retry can ship them (infra, not the job)
      echo "$tool: ${SHIP_LAST_ERR:-SET-GONE}" >&2; echo "@@SP2 unavailable=gone" >&2; exit 66
    fi
    unavail ship "shipping to the box failed${SHIP_LAST_ERR:+: $SHIP_LAST_ERR}"; }
  t2=$(date +%s)
  status=0
  [ -z "$job_gb" ] || echo "$tool: $p processes of ${job_gb} GB each in the box's lane (lane priority ${lane_prio:-1})" >&2
  cloud_job "$p" "$cmd" "$@" || status=$?  # (the paths are the results to publish)
  t3=$(date +%s)
  if [ $# -gt 0 ]; then
    if cloud_back "$back" "$@"; then echo "$tool: copied $* to $back" >&2
    else echo "$tool: copying $* back failed" >&2; [ "$status" -ne 0 ] || status=1; fi
  fi
  t4=$(date +%s)
  echo "@@SP2 times boot=$((t1 - t0)) ship=$((t2 - t1)) job=$((t3 - t2)) back=$((t4 - t3))" >&2  # (tools/cloud_kpi.py: where a job's wall went)
  echo "$tool: $cmd at $short on $where: exit $status, $(((t4 - t0 + 59) / 60)) min" >&2
  exit $status
}
main "$@"
exit
