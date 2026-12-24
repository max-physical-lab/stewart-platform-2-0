#!/bin/sh
# sh tools/felix-run.sh [-m GB] [-i path …] <n> <ref> '<command>' [path …]: a heavy job of a commit on felix's lane
# (user, 2026-10-23: felix, the always-on M3 Air, is a full lane beside oscar's; `jobdesk board`
# says which has room). The commit is fetched from this laptop over ssh (felix's remote `oscar`, else
# origin when pushed) into a run worktree /tmp/sp2-run-<sha>-<pid> on felix, the command runs there
# under felix's own `sh tools/lane.sh [-m GB] <n> sh -c '<command>'` (n processes of GB each, as for
# the local lane; its memory gate and slots apply), niced (10); the output streams here; the named
# paths are copied back under design/out/felix/<short ref>/ (never in place); the worktree goes. -i <path> (repeat it) ships a gitignored input
# of this checkout (law JSON (generated in design/out/rl/): nothing but web/assets and cad/out goes unless named), into the same place in the worktree.
# SP2_REMOTE=oscar sends it to oscar instead (design/out/oscar/<short>/; from felix, tools/run.sh does when oscar has the room: the commit must be
# on origin, oscar's main checkout is never fast-forwarded). SP2_RUN_STARTED=<file> is touched when the job is launched: without it nothing ran there
# (tools/run.sh then runs the job here). Used by tools/run.sh; by hand it is the same.
# Before each run felix's main checkout is fast-forwarded to oscar's main when it is clean: lane.sh
# hands over to that checkout's copy of itself, so this keeps felix's lane current.
# Build products: web/assets and cad/out are this checkout's. When their asset signature is felix
# main's (space/signature.py; same bytes of rig/catalog/joint_limits and the same code constants) the
# run worktree links to felix main's two directories (SP2_FELIX_ASSETS=ship instead tars this checkout's
# for a job that rewrites them — `npm run assets` — a link would write into felix main's);
# otherwise the run gets its own copy: felix main's two cloned (APFS) and only the files that differ tarred over (tar | ssh: macOS
# openrsync cannot push). Stale ones go too (#733): what reads a product judges it there as it would here (plant/fresh.py,
# host/machine/timing.py), so a task that does not read it runs and one that does refuses as locally. venv: the keyed venv for this
# checkout's uv.lock (tools/felix-venv.sh); node_modules: the one for its package-lock.json (the same tool, ensure-node: #367).
# REBOOT: a job does not survive a reboot of its Mac (its group dies with the machine; no rc is written). Its record then reads
# "lost (rerunnable)" in --jobs; `sh tools/felix-run.sh --rerun <id>` starts it again from the beginning (same commit and command, a new id).
# DETACHED (2026-12-02): the job starts on felix in its own session (tools/felix-job.sh: record ~/sp2-state/jobs/<id>/), so a client that
# goes away (laptop sleep, network blip, closed terminal, kill -9) does not kill it. The client follows its log from a local mirror
# (<git dir>/sp2-runs/<id>.log, which is also where a reattach starts) until its rc is written, reconnecting with backoff (2 s doubling to
# 60 s; SP2_ATTACH_GIVEUP_S, default 21600, then exit 75 with the reattach command). Cancelled (INT/TERM): the job's group on felix is killed
# (its rc is 128+signal), its worktree goes. HUP and a lost connection leave the job running.
#   sh tools/felix-run.sh --attach <id> [--from-start]  the rest of a job's output (from any client), its outputs copied back, exit with its rc
#   sh tools/felix-run.sh --rerun <id>                  a lost job (reboot) starts again from its beginning, as a new job
#   sh tools/felix-run.sh --jobs                        every job on felix and oscar: id, state, age, sha, cmd, last log line
# Whole script in main(): the shell reads a function whole, so editing this file while a run waits
# does not shift the bytes it reads next. Locked on felix for the run's life (tools/felix-lib.sh
# felix_hold) so tools/felix-gc.sh never sweeps a run that is still going; a cleanup that fails says
# so (felix-gc sweeps what it left).
#   sh tools/felix-run.sh 1 HEAD 'uv run pytest -q tests/test_lane.py'
#   sh tools/felix-run.sh -m 2 4 HEAD 'npm run space' motion_space JSON (generated in web/assets/)
set -eu
(set -o pipefail) 2>/dev/null && set -o pipefail  # a failed tar is a failure
main() {
  case ${1:-} in
    --jobs) [ $# -eq 1 ] || usage_; tool=felix-run; . "$(dirname "$0")/felix-lib.sh"; jobs_list; exit 0 ;;
    --attach) [ $# -ge 2 ] || usage_; tool=felix-run; attach_main "$@"; exit 0 ;;
    --rerun) [ $# -eq 2 ] || usage_; tool=felix-run; rerun_main "$2"; exit 0 ;;
  esac
  gb= ins=
  while :; do
    case ${1:-} in
      -m) [ $# -ge 2 ] || usage_; gb=$2; shift 2 ;;
      -i) [ $# -ge 2 ] || usage_; ins="$ins $2"; shift 2 ;;  # a gitignored input the job reads (web/assets and cad/out go on their own)
      *) break ;;
    esac
  done
  [ $# -ge 3 ] || usage_
  case $gb in '' | [0-9]*) ;; *) usage_ ;; esac
  case $1 in '' | *[!0-9]* | 0*) usage_ ;; esac
  n=$1 cmd=$3
  . "$(dirname "$0")/felix-lib.sh"
  tool=felix-run
  ref=$(git rev-parse --verify "$2^{commit}") || exit 2
  shift 3
  top=$(git rev-parse --show-toplevel)
  for f in $ins; do  # before anything is started on the other Mac: a missing input is the caller's mistake, not a remote failure
    case $f in /* | ../* | */../* | .. ) echo "felix-run: -i $f: a path inside this checkout, relative" >&2; exit 2 ;; esac
    [ -e "$top/$f" ] || { echo "felix-run: -i $f: no such file in $top (build it first)" >&2; exit 2; }
  done
  short=$(git rev-parse --short "$ref")
  id=$ref-$$
  run=$run_marker$id
  back=$top/design/out/$target_name/$short
  helper=$(dirname "$0")/felix-job.sh
  mirror=$(git rev-parse --absolute-git-dir)/sp2-runs/$id.log
  launched=0  # set once the job is on felix: from then a client that exits (or is hung up on) leaves the job running

  # one git transfer of this run. 600 s: the whole repository (183 MiB packed) at 0.35 MB/s, and a run moves only the new commits
  push_cap=${SP2_PUSH_CAP_S:-600}
  cut_text="perl -e $(q "$CUT")"  # the cut as text, for the other Mac's shell
  capped="$cut_text $push_cap"
  # Where a send's time goes: seconds per step, one line once the job is launched (jobdesk keeps it in its ledger)
  lap=$(clock_) steps=
  felix_hold  # (the other Mac down: it says so and fails; no job was started: SP2_RUN_STARTED below)
  heartbeat_start  # while the run is alive, felix's queue and locks are named every SP2_FELIX_HEARTBEAT_S (600) s on stderr
  trap 'heartbeat_stop; [ "$launched" = 1 ] || felix_cleanup' EXIT
  trap 'cancel_run 2' INT
  trap 'cancel_run 15' TERM
  trap on_hup HUP
  step_ hold

  # What the machine holds already, in one call: a ship sends one commit a hundred times, and each git transfer below is ~5 s to a far node.
  om=$(git rev-parse -q --verify refs/remotes/origin/main) || om=
  ask="git cat-file -e $ref 2>/dev/null && echo commit; [ \"\$(git rev-parse -q --verify refs/remotes/origin/main)\" = \"$om\" ] && echo origin"
  if [ "$target_name" = felix ]; then ask="$ask; git merge-base --is-ancestor $om refs/heads/main 2>/dev/null && echo main"; fi
  held=$(ssh_ "$target" "cd $repo && test -d .git && echo checkout && { $ask; }") || :
  step_ ask

  # felix main fast-forwarded from origin/main (clean, on main only; every commit is pushed there. It used to fetch oscar's main,
  # a person's checkout that never moves: felix main sat at the plan's base for a day and lane.sh's hand-over ran its old tools),
  # then the commit: from oscar
  # by its sha (served while a ref here holds it, below), else origin; kept under refs/runs/<id> (the cleanup deletes it) for the worktree.
  # Sent from felix to oscar the commit must be on origin (tools/run.sh checks).
  # The fast-forward is a courtesy, not the run: a fetch that hangs (a stuck HTTPS connection: task 2848, a 17 s test waited minutes) is cut at 20 s
  # ($CUT, below; no `timeout` on macOS) and the run goes on with felix main as it is. A main that has this checkout's origin/main needs none.
  # Never FETCH_HEAD (11-30: runs share it, and one run's fetch of an oscar snapshot landed between another's fetch of main and its
  # merge of FETCH_HEAD: felix main fast-forwarded onto a working-tree snapshot. Main merges origin's ref by name; no fetch writes FETCH_HEAD.
  if [ "$target_name" = felix ]; then
    holds main || ssh_ "$target" "cd $repo && if [ \"\$(git branch --show-current)\" = main ] && git diff --quiet && git diff --cached --quiet \
      && $cut_text 20 git fetch -q --no-write-fetch-head origin +refs/heads/main:refs/remotes/origin/main 2>/dev/null \
      && git merge -q --ff-only refs/remotes/origin/main 2>/dev/null; then :; \
      else echo 'felix-run: felix main not fast-forwarded (dirty, off main, or no news)' >&2; fi" || :
    fetch="$capped git fetch -q --no-write-fetch-head oscar $ref:refs/runs/$id/ref || $capped git fetch -q --no-write-fetch-head origin $ref:refs/runs/$id/ref"
  elif [ "$target_name" = oscar ]; then fetch="$capped git fetch -q --no-write-fetch-head origin $ref:refs/runs/$id/ref"
  else fetch=:  # a compute node (jobdesk's host table) holds no credential and no remote: this checkout pushes the commit, below
  fi
  # Run worktrees a killed run left behind: felix-gc.sh sweeps them, with its one rule (a worktree goes only when no process holds it and its
  # job is neither running nor has uncollected outputs; tools/felix-gc.sh job_busy). The inline sweep this replaced deleted uncollected outputs.
  # In the background: this run needs nothing of it (it was 4 s of every send to a far node), and it does not get the hold (fd 9).
  step_ main
  sh "$(dirname "$0")/felix-gc.sh" >/dev/null 2>&1 9>&- &
  # upload-pack serves a sha only when a ref reaches it, and a commit held only by a detached worktree HEAD is reached by none (issue #313):
  # a ref here holds it for the fetch, and goes as soon as the fetch is done
  hold=
  if [ "$target_name" = felix ] && git update-ref "refs/runs/$id/out" "$ref" 2>/dev/null; then hold=refs/runs/$id/out; fi
  fetched=0  # (set -e: the status is taken, so the hold is dropped and the refusal named, whatever the fetch did)
  case $target_name in felix | oscar) ;; *)
    holds checkout || { echo "felix-run: $target_name has no checkout at ~/$repo (jobdesk node add makes the machine, then: git push $target:$repo main)" >&2; exit 69; }
    holds commit || within git push -q "$target:$repo" "$ref:refs/runs/$id/ref" || { echo "felix-run: could not push $short to $target_name" >&2; exit 69; } ;;
  esac
  step_ push
  ssh_ "$target" "cd $repo && { git cat-file -e $ref 2>/dev/null && git update-ref refs/runs/$id/ref $ref \
    || $fetch; } \
    && git worktree add -q --detach $run $ref" || fetched=$?
  [ -z "$hold" ] || git update-ref -d "$hold" 2>/dev/null || :
  [ "$fetched" = 0 ] || { echo "felix-run: $short could not be fetched on $target_name (not on the other repo or origin?)" >&2; exit 69; }
  step_ worktree
  # This checkout's origin/main goes too (#700): lint.sh diffs from it and a rule test reads it, a node has no remote to fetch it from
  # and felix's fetch above may have failed. Never forced: a run does not wind back the newer one another run brought (main only grows).
  if [ -n "$om" ] && ! holds origin; then
    err=$(within git push -q "$target:$repo" "$om:refs/remotes/origin/main" 2>&1) \
      || echo "felix-run: origin/main not moved on $target_name: $(printf '%s\n' "$err" | grep -m1 -E 'rejected|fatal|error|no end after')" >&2
  fi
  step_ main_push

  assets_
  step_ products
  ins_sha=  # the digest of each shipped input, as shipped: a rerun ships the same bytes or refuses (rerun_main)
  if [ -n "$ins" ]; then
    . "$(dirname "$0")/plat.sh"
    for p in $ins; do ins_sha="$ins_sha $(plat_sha256 "$top/$p" | cut -d' ' -f1)"; done
  fi
  if [ -n "$ins" ]; then  # same tar | ssh as assets_ (macOS openrsync cannot push)
    COPYFILE_DISABLE=1 tar --no-xattrs -C "$top" -cf - $ins | ssh_ "$target" "tar -C $run -xf -" || { echo "felix-run: could not ship$ins" >&2; exit 69; }
  fi
  # The venv for this checkout's uv.lock: built once per key (tools/felix-venv.sh: bounded, logged, stamped last, one build at a time
  # per key), then used as it is: a stamped venv costs no uv call. The build's own output is on felix (<venv>.log); its failure says where.
  # UV_FROZEN: the run never rewrites uv.lock.
  # The ensure's own lines (present/built/waiting) go to a file shown only on failure: on success they are transport chatter (§9).
  venv_log=$(mktemp)
  venv=$(ssh_ "$target" "cd $run && sh tools/felix-venv.sh ensure \$HOME/.cache/sp2-venv" 2>"$venv_log" | tail -n 1) || {
    cat "$venv_log" >&2; rm -f "$venv_log"
    echo "felix-run: the venv for this uv.lock is not ready on $target_name (see the lines above; $(felix_state_cmd) names felix's queue)" >&2
    ssh_ "$target" "$(felix_state_cmd)" 2>&1 | sed 's/^/felix-run:   /' >&2 || :
    exit 1
  }
  rm -f "$venv_log"
  case $venv in /*) ;; *) echo "felix-run: no venv path from $target_name: got '$venv'" >&2; exit 1 ;; esac
  step_ venv
  # node_modules the same way, keyed by package-lock.json (#367: a run linked felix main's, whatever three it held, and web_imports went red)
  node_log=$(mktemp)  # link-node's own lines, shown only on failure (as the venv ensure above)
  ssh_ "$target" "cd $run && sh tools/felix-venv.sh link-node \$HOME/.cache/sp2-node" >"$node_log" 2>&1 || {
    cat "$node_log" >&2; rm -f "$node_log"
    echo "felix-run: node_modules for this package-lock.json are not ready on $target_name (see the lines above)" >&2
    exit 1
  }
  rm -f "$node_log"
  # the venvs and node_modules no run has used for 2 days (#349); their removal is not the job's result, nor waited for
  ssh_ "$target" "cd $run && sh tools/felix-venv.sh gc \$HOME/.cache/sp2-venv; sh tools/felix-venv.sh gc \$HOME/.cache/sp2-node" >/dev/null 2>&1 9>&- &
  step_ node
  # the job runs in the keyed venv, with no sync of its own (the stamp says it matches this uv.lock)
  job="cd $(q "$run") && nice -n 10 env PATH=\"\$HOME/.local/bin:/opt/homebrew/bin:\$PATH\" UV_FROZEN=1 UV_NO_SYNC=1 UV_PROJECT_ENVIRONMENT=$(q "$venv") SP2_LOCAL=1 sh tools/lane.sh ${gb:+-m $gb} $n sh -c $(q "$cmd")"
  mkdir -p "$(dirname "$mirror")"
  [ -z "${SP2_RUN_STARTED:-}" ] || : >"$SP2_RUN_STARTED"  # from here the job may have run: tools/run.sh does not run it again here
  rjob start "$id" "$run" "$ref" "$short" "$n" "$gb" "$cmd" "$job" "$ins" "$ins_sha" "$@" >/dev/null || {
    # The start may have run on felix before its reply was lost: a record means the job is there, so it is attached, never cleaned up.
    # Only a definite "no record" (ssh answered) lets the worktree go.
    if ssh_ "$target" "test ! -d ~/sp2-state/jobs/$id"; then echo "felix-run: the job did not start on $target_name" >&2; exit 1; fi
    echo "felix-run: the start's reply was lost; the job may be running on $target_name. Reattach: sh tools/felix-run.sh --attach $id" >&2
    launched=1
    exit 75
  }
  launched=1
  step_ start
  echo "felix-run: send steps (s):$steps" >&2
  finish "$@"
}
holds() { case " $(echo $held) " in *" $1 "*) ;; *) return 1 ;; esac; }  # holds <checkout|commit|origin|main>: the machine has the main checkout, this run's commit, this origin/main, a main with it
clock_() { perl -MTime::HiRes=time -e 'printf "%.2f", time'; }
step_() {  # step_ <name>: the seconds since the last one, under that name
  _now=$(clock_)
  steps="$steps $1=$(awk -v a="$lap" -v b="$_now" 'BEGIN { printf "%.1f", b - a }')"
  lap=$_now
}
# rjob <verb> [arg …]: tools/felix-job.sh on $target, sent over ssh on stdin (the client's copy runs, whatever commit the job is).
rjob() {
  _args=
  for _a in "$@"; do _args="$_args $(q "$_a")"; done
  ssh_ "$target" "sh -s --$_args" <"$helper"
}
size_of() { wc -c <"$1" | tr -d ' '; }
# pump: one ssh session from the mirror's size on: the job's new output goes to stdout and to the mirror (tee: what was shown is in the mirror).
# In the background and waited for: a trapped signal runs its handler at once (a foreground pump would hold it until the job's end).
pump() { ( rjob follow "$id" "$(size_of "$mirror")" | tee -a "$mirror" ) & _pump=$!; wait "$_pump"; }
# kill_tree <pid>: the process and all its descendants (the pump's subshells and ssh).
# The cut of a git transfer (#740, #768), one program for this Mac (within) and, as text, the other Mac's shell ($capped):
# `perl -e "$CUT" <seconds> <command …>`. The keepalive (hwc's GIT_SSH_COMMAND) ends a dead link; this ends a live one whose far end
# never answers. git's ssh outlives a killed git and holds the channel open, so the command gets its own process group and the group
# goes: at <seconds> (status 124), when git itself ends and left something behind, and on a cancel (INT, TERM, HUP are passed on).
CUT='
  $t = shift; $p = fork // die "fork: $!\n";
  unless ($p) { setpgrp; exec @ARGV; die "$ARGV[0]: $!\n" }
  setpgrp $p, $p;
  sub end { kill "TERM", -$p; for (1 .. 20) { waitpid $p, 1; return unless kill 0, -$p; select undef, undef, undef, 0.1 } kill "KILL", -$p }
  $SIG{ALRM} = sub { print STDERR "felix-run: no end after $t s: @ARGV\n"; end(); exit 124 };
  $SIG{INT} = $SIG{TERM} = $SIG{HUP} = sub { my ($n) = @_; end(); $SIG{$n} = "DEFAULT"; kill $n, $$ };
  alarm $t; waitpid $p, 0; $rc = $? & 127 ? 128 + ($? & 127) : $? >> 8; alarm 0; end(); exit $rc'
within() { perl -e "$CUT" "$push_cap" "$@"; }
kill_tree() { for _c in $(pgrep -P "$1" 2>/dev/null); do kill_tree "$_c"; done; kill "$1" 2>/dev/null || :; }
# on_hup: the terminal went away. The job is untouched (no cancel); the client says how to come back.
on_hup() {
  trap - HUP
  heartbeat_stop
  [ -z "${_pump:-}" ] || kill_tree "$_pump"
  [ "$launched" != 1 ] || echo "felix-run: hung up; the job keeps running on $target_name. Reattach: sh tools/felix-run.sh --attach $id" >&2
  exit 129
}
# attach_wait: the job's output until it is over. A lost connection is retried, 2 s doubling to 60 s; a connection that moved the output on
# starts a new episode (the give-up clock restarts). Gives up after SP2_ATTACH_GIVEUP_S (21600) s of no progress: exit 75.
attach_wait() {
  : >>"$mirror"
  _d=2 _t0= _gu=${SP2_ATTACH_GIVEUP_S:-21600}
  while :; do
    _before=$(size_of "$mirror")
    if pump; then return 0; fi
    if [ "$(size_of "$mirror")" -gt "$_before" ]; then _t0=; _d=2; fi
    if [ -z "$_t0" ]; then _t0=$(date +%s); echo "felix-run: lost connection to $target_name, reattaching (job keeps running)" >&2; fi
    if [ $(( $(date +%s) - _t0 )) -ge "$_gu" ]; then
      echo "felix-run: no connection to $target_name for $_gu s; the job keeps running there. Reattach: sh tools/felix-run.sh --attach $id" >&2
      exit 75
    fi
    sleep "$_d"
    _d=$((_d * 2)); [ "$_d" -le 60 ] || _d=60
  done
}
# finish [path …]: the job's output to its end, its named paths copied back (kept on felix if that fails), the record collected, the
# worktree gone; exits with the job's rc. Called by a run that launched the job and by --attach.
finish() {
  attach_wait
  st=$(rjob status "$id")
  while case $st in running*) true ;; *) false ;; esac; do  # follow ended before the job did: go on following
    sleep 1; attach_wait; st=$(rjob status "$id")
  done
  case $st in
    "done "*) status=${st#done }; status=${status%% *}; coll=${st##* } ;;
    lost*) status=1; coll=0  # no rc and no live group: nothing reruns it by itself, so say so and how (the record is kept for it)
      echo "felix-run: the job on $target_name is lost (no rc, not running: the machine rebooted or the job died with it). Rerun it: sh tools/felix-run.sh --rerun $id" >&2 ;;
    *) status=1; coll=0; echo "felix-run: the job on $target_name has no rc: $st" >&2 ;;
  esac
  if [ $# -gt 0 ] && [ "$coll" = 0 ]; then
    collect "$@" || {
      echo "felix-run: copying back failed; the outputs stay on $target_name: sh tools/felix-run.sh --attach $id" >&2
      [ "$status" -ne 0 ] || status=1
      exit $status
    }
  fi
  rjob collected "$id" || echo "felix-run: could not mark $id collected on $target_name (felix-gc keeps an unmarked record 3 days)" >&2
  felix_cleanup
  rm -f "$mirror"
  echo "$target_name: $cmd at $short: exit $status"
  exit $status
}
collect() {  # collect <path …>: the named paths of the run worktree, under $back (never in place)
  mkdir -p "$back"
  paths=; for f in "$@"; do paths="$paths $(q "$f")"; done
  if ssh_ "$target" "cd $(q "$run") && tar -cf -$paths" | tar -C "$back" -xf -; then
    echo "felix-run: copied$paths to $back"
  else
    echo "felix-run: copying$paths back failed" >&2
    return 1
  fi
}
# cancel_run <signal>: the client was cancelled: the job's group on felix is killed (its rc 128+signal), its worktree goes.
cancel_run() {
  trap - INT TERM HUP
  [ -z "${_pump:-}" ] || kill_tree "$_pump"  # the pump: a cancel must not wait for the job's end
  heartbeat_stop
  if [ "$launched" = 1 ]; then
    rjob cancel "$id" "$1" >/dev/null 2>&1 || echo "$tool: cancel on $target_name failed (felix down?); tools/felix-gc.sh sweeps it" >&2
  fi
  felix_cleanup
  exit $((128 + $1))
}
# --attach <id> [--from-start]: finds the job on felix or oscar and finishes it from the record (the mirror says where to start).
attach_main() {
  id=$2 from=${3:-}
  case $id in '' | *[!A-Za-z0-9._-]*) usage_ ;; esac
  . "$(dirname "$0")/felix-lib.sh"
  helper=$(dirname "$0")/felix-job.sh
  found=
  for m in felix oscar; do
    case $m in felix) target=$felix ;; oscar) target=$oscar ;; esac
    target_name=$m
    if ssh_ "$target" "test -d ~/sp2-state/jobs/$id || test -d ~/sp2-state/runs/$id" 2>/dev/null; then found=1; break; fi  # runs/: a job from before #1064
  done
  [ -n "$found" ] || { echo "felix-run: no job $id on felix or oscar (sh tools/felix-run.sh --jobs)" >&2; exit 66; }
  meta=$(mktemp "${TMPDIR:-/tmp}/felix-run-meta.XXXXXX")
  rjob meta "$id" >"$meta"
  ref=$(jq -r .sha "$meta") short=$(jq -r .short "$meta") run=$(jq -r .run "$meta") cmd=$(jq -r .cmd "$meta")
  back=$(git rev-parse --show-toplevel)/design/out/$target_name/$short
  mirror=$(git rev-parse --absolute-git-dir)/sp2-runs/$id.log
  [ "$from" != --from-start ] || rm -f "$mirror"
  mkdir -p "$(dirname "$mirror")"
  launched=1  # the job is there: a give-up leaves it running
  set --
  while IFS= read -r p; do [ -z "$p" ] || set -- "$@" "$p"; done <<EOF
$(jq -r '.outs[]' "$meta")
EOF
  rm -f "$meta"
  finish "$@"
}
# rerun_main <id>: a job the machine lost (no rc and no live group: a reboot, or a death with it) starts again from its beginning as a new job:
# the same commit, command, processes, GB and inputs (the record's meta JSON). A one-off command has no stages to resume, so a rerun is the
# only correct resume; nothing reruns by itself. A running or finished job is refused (--attach follows the one that runs).
rerun_main() {
  id=$1
  case $id in '' | *[!A-Za-z0-9._-]*) usage_ ;; esac
  . "$(dirname "$0")/felix-lib.sh"
  helper=$(dirname "$0")/felix-job.sh
  found=
  for m in felix oscar; do
    case $m in felix) target=$felix ;; oscar) target=$oscar ;; esac
    target_name=$m
    if ssh_ "$target" "test -d ~/sp2-state/jobs/$id || test -d ~/sp2-state/runs/$id" 2>/dev/null; then found=1; break; fi  # runs/: a job from before #1064
  done
  [ -n "$found" ] || { echo "felix-run: no job $id on felix or oscar (sh tools/felix-run.sh --jobs)" >&2; exit 66; }
  st=$(rjob status "$id")
  case $st in lost*) ;; *) echo "felix-run: $id is $st: only a lost job reruns (--attach follows a running one)" >&2; exit 1 ;; esac
  meta=$(mktemp "${TMPDIR:-/tmp}/felix-run-meta.XXXXXX")
  rjob meta "$id" >"$meta"
  ref=$(jq -r .sha "$meta") n=$(jq -r .n "$meta") gb=$(jq -r .gb "$meta") cmd=$(jq -r .cmd "$meta")
  # The inputs: the rerun ships what is in this checkout now, so each must still be the bytes the job started with (its digest in the record),
  # or the rerun is a different job. Refused otherwise; the record of a job started before digests were kept has none, so it is refused too.
  . "$(dirname "$0")/plat.sh"
  top=$(git rev-parse --show-toplevel) || exit 2
  i=0
  while [ "$i" -lt "$(jq '.ins | length' "$meta")" ]; do
    p=$(jq -r ".ins[$i]" "$meta") want=$(jq -r ".ins_sha[$i] // empty" "$meta")
    have=$(plat_sha256 "$top/$p" 2>/dev/null | cut -d' ' -f1)
    [ -n "$want" ] && [ "$want" = "$have" ] || {
      echo "felix-run: --rerun $id refused: input $p is not the bytes the job started with (changed here, missing, or no digest recorded): a rerun would be a different job; start it fresh with sh tools/felix-run.sh" >&2
      rm -f "$meta"; exit 1; }
    i=$((i + 1))
  done
  if [ -n "$gb" ]; then set -- -m "$gb"; else set --; fi
  while IFS= read -r p; do [ -z "$p" ] || set -- "$@" -i "$p"; done <<EOF
$(jq -r '.ins[]' "$meta")
EOF
  set -- "$@" "$n" "$ref" "$cmd"
  while IFS= read -r p; do [ -z "$p" ] || set -- "$@" "$p"; done <<EOF
$(jq -r '.outs[]' "$meta")
EOF
  rm -f "$meta"
  echo "felix-run: rerunning lost job $id on $target_name (same commit and command)" >&2
  SP2_REMOTE=$target_name exec sh "$0" "$@"
}
# jobs_list: tools/felix-job.sh list on felix and on oscar (oscar may be asleep: then it says so).
jobs_list() {
  for m in felix oscar; do
    case $m in felix) h=$felix ;; oscar) h=$oscar ;; esac
    echo "== $m"
    ssh_ "$h" "sh -s -- list" <"$(dirname "$0")/felix-job.sh" || echo "  (not answering)"
  done
}
# heartbeat_start / heartbeat_stop: every SP2_FELIX_HEARTBEAT_S (600) s while the run is alive, felix's queue and locks (tools/felix-state.sh) to
# stderr, one dated line first: a run that waits names what it waits on. A heartbeat that does not reach felix says so.
felix_state_cmd() {  # the run's own copy of the state dump (its sha, expanded here: the remote shell has no $run); felix main's if the run's is gone
  echo "sh \"$run/tools/felix-state.sh\" 2>/dev/null || sh ~/$repo/tools/felix-state.sh"
}
heartbeat_start() {
  _hb_every=${SP2_FELIX_HEARTBEAT_S:-600}
  # its own sleep is a child it waits on (not a foreground sleep): heartbeat_stop kills the sleep too, so no orphan holds the caller's stdout
  ( trap 'exit 0' TERM
    while :; do
      sleep "$_hb_every" & wait $!
      echo "felix-run: heartbeat $(date +%H:%M:%S) $short on $target_name (run $id)" >&2
      ssh_ "$target" "$(felix_state_cmd)" 2>&1 | sed 's/^/felix-run:   /' >&2 || echo "felix-run: heartbeat: felix did not answer" >&2
    done ) &
  hb_pid=$!
}
heartbeat_stop() {  # the sleep goes first (a child of the loop), then the loop: an orphan would hold the caller's pipe open for up to the period
  [ -z "${hb_pid:-}" ] || { pkill -P "$hb_pid" 2>/dev/null; kill "$hb_pid" 2>/dev/null; } || :
}
usage_() { echo "usage: sh tools/felix-run.sh [-m GB] [-i path …] <processes ≥ 1> <ref> '<command>' [path …]" >&2
  echo "       sh tools/felix-run.sh --attach <id> [--from-start] | --rerun <id> | --jobs" >&2; exit 2; }
# assets_: web/assets and cad/out into the run worktree: linked to felix main's when their signature is the same AND its judged records
# (JUDGED: the build's provenance and the delivery measurement, which the signature does not cover) are this checkout's bytes, else ship_.
# 12-06: felix main's delivery record was a day older than oscar's (another timing model); the signature matched, so every run linked it and
# ~40 emulator tests failed at setup: the delivery measurement read as stale (#400).
JUDGED="web/assets/provenance.json web/assets/delivery.json"
assets_() {
  [ -d "$top/web/assets" ] || { echo "felix-run: this checkout has no web/assets: none shipped (npm run assets builds them)" >&2; return 0; }
  mine= there= sums_here= sums_there=
  case $target_name in felix | oscar)  # only a Mac has a main copy to link to; a node is shipped to whatever a signature says (3 s of imports a side)
    sums_here=$(cd "$top" && shasum -a 256 $JUDGED 2>&1) || sums_here=
    sums_there=$(ssh_ "$target" "cd $repo && shasum -a 256 $JUDGED 2>&1") || sums_there=
    step_ sums  # (the two record hashes: one ssh; jobdesk#36 measures each part of the products step)
    # A signature decides only between checkouts whose records agree, and it is seconds of imports a side (they were most of a send, and the
    # records of two builds never agree): asked only then, both at once.
    if [ -n "$sums_here" ] && [ "$sums_here" = "$sums_there" ]; then
      sig='from space.signature import assets_signature as s; print(s())'
      far=$(mktemp)
      ssh_ "$target" "cd $repo && PATH=\$HOME/.local/bin:/opt/homebrew/bin:\$PATH uv run python -c $(q "$sig")" >"$far" 2>/dev/null &
      asked=$!
      mine=$(cd "$top" && uv run python -c "$sig" 2>/dev/null) || mine=
      if wait "$asked"; then there=$(cat "$far"); fi
      rm -f "$far"
      step_ sig  # (the signature each side: both at once, so the longer of the two)
    fi ;;
  esac
  if [ -n "$mine" ] && [ "$mine" = "$there" ] && [ -n "$sums_here" ] && [ "$sums_here" = "$sums_there" ] && [ "${SP2_FELIX_ASSETS:-}" != ship ]; then
    ssh_ "$target" "mkdir -p $run/web $run/cad && ln -sfn ~/$repo/web/assets $run/web/assets && ln -sfn ~/$repo/cad/out $run/cad/out"  # (-n: a link already there is replaced, never followed: a plain -s made main's web/assets/assets)
    echo "felix-run: web/assets, cad/out: felix main's (signature $mine)" >&2
  else
    have=$(cd "$top" && { ls -d web/assets cad/out 2>/dev/null || :; } | tr '\n' ' ')  # cad/out may be absent (a checkout that never built): ship what is here, say what is not
    ship_ || { echo "felix-run: could not ship ${have% }" >&2; exit 69; }
    [ -d "$top/cad/out" ] || echo "felix-run: this checkout has no cad/out: not shipped (a job that reads it fails there; npm run build makes it)" >&2
    case $target_name in
      felix | oscar)
        same=same; [ -n "$sums_here" ] && [ "$sums_here" = "$sums_there" ] || same=differ
        echo "felix-run: ${have% }: shipped $sent file(s) that differ from felix main's (provenance and delivery records $same${mine:+; signature here $mine, felix main ${there:-?}})" >&2 ;;
      *) echo "felix-run: ${have% }: shipped $sent file(s) $target_name did not hold" >&2 ;;
    esac
  fi
}
# ship_: this checkout's $have into the run worktree, sending only what felix main does not already hold (#571: three records differed and
# all 138 MB went over the LAN for every job). The run's copy is its own: a job may rewrite it. Sets $sent, the number of files sent.
# TAKE runs on the other Mac ($1 the run worktree, $2 its main checkout, the rest the directories; stdin: this checkout's sha256 sums):
# main's directories are cloned, what this checkout does not have is removed, what differs or is missing is named on stdout.
TAKE='set -e
cd "$1"; main=$2; key=$3; shift 3
store=$HOME/.cache/sp2-assets; base=$main
if [ -d "$store/$key" ]; then base=$store/$key  # these exact bytes were shipped here before
elif [ ! -d "$main/$1" ]; then base=$(ls -dt "$store"/*/ 2>/dev/null | head -n 1) base=${base%/}; fi  # no main copy on this machine: the newest shipped copy is the base
for d; do mkdir -p "$d"; if [ -n "$base" ] && [ -d "$base/$d" ]; then cp -cR "$base/$d/." "$d" 2>/dev/null || cp -R "$base/$d/." "$d"; fi; done
want=$(mktemp); cat >"$want"
find "$@" -type f | tr "\n" "\0" | xargs -0 shasum -a 256 | awk -v w="$want" '\''
  BEGIN { while ((getline l < w) > 0) h[substr(l, 67)] = substr(l, 1, 64) }
  { p = substr($0, 67); if (!(p in h)) print "x " p; else if (h[p] == substr($0, 1, 64)) delete h[p] }
  END { for (p in h) print "s " p }'\'' | while read -r k p; do if [ "$k" = s ]; then printf "%s\n" "$p"; else rm -f "$p"; fi; done
rm -f "$want"'
# SAVE: a machine with no main copy of the products (a node) keeps what was shipped, under the hash of its content (the newest three): the next
# run of the same bytes ships nothing, and a rebuilt set ships only what differs from the newest. Felix's main is its copy: nothing saved there.
SAVE='set -e
cd "$1"; main=$2; key=$3; shift 3
store=$HOME/.cache/sp2-assets
[ ! -d "$main/$1" ] || exit 0
[ ! -d "$store/$key" ] || exit 0
mkdir -p "$store"
mkdir "$store/.lock-$key" 2>/dev/null || exit 0  # a run of the same bytes is saving them (a rename onto a directory would nest it)
t=$store/.new-$key.$$; trap "rm -rf \"\$t\"; rmdir \"\$store/.lock-\$key\"" EXIT
mkdir "$t"
for d; do if [ -d "$d" ]; then mkdir -p "$t/$d"; cp -R "$d/." "$t/$d"; fi; done
mv "$t" "$store/$key"
ls -dt "$store"/*/ | tail -n +4 | while read -r o; do rm -rf "${o:?}"; done'
ship_() {
  sums=$(cd "$top" && find -H $have -type f | tr '\n' '\0' | xargs -0 shasum -a 256 | sort -k2) || return 1
  key=$(printf '%s\n' "$sums" | shasum -a 256 | cut -c1-16)
  list=$(printf '%s\n' "$sums" | ssh_ "$target" "sh -c $(q "$TAKE") sh $(q "$run") \$HOME/$repo $key $have") || return 1
  sent=0
  if [ -n "$list" ]; then
    sent=$(printf '%s\n' "$list" | wc -l | tr -d ' ')
    # zstd -3 on the wire: web/assets + cad/out 137.8 MB -> 49.5 MB (gzip -1: 61.7 MB in 8x the time). Both ends need zstd; a missing one fails here, named.
    command -v zstd >/dev/null 2>&1 || { echo "felix-run: zstd is not on this Mac's PATH: web/assets not shipped (brew install zstd)" >&2; return 1; }
    printf '%s\n' "$list" | COPYFILE_DISABLE=1 tar --no-xattrs -C "$top" -cf - -T - | zstd -q -3 -c | ssh_ "$target" "command -v zstd >/dev/null || { echo 'felix-run: zstd is not installed on $target_name: web/assets not shipped (brew install zstd)' >&2; exit 1; }; zstd -dq -c | tar -C $run -xf -" || return 1
  fi
  ssh_ "$target" "sh -c $(q "$SAVE") sh $(q "$run") \$HOME/$repo $key $have" >&2 || echo "felix-run: could not keep the shipped products on $target_name (the next run ships them again)" >&2
}
main "$@"; exit  # one line: parsed whole before main runs, so this file edited in place mid-run cannot shift what runs after it
