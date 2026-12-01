#!/bin/sh
# sh tools/felix-run.sh [-m GB] [-i path …] <n> <ref> '<command>' [path …]: a heavy job of a commit on felix's lane
# (user, 2026-10-23: felix, the always-on M3 Air, is a full lane beside oscar's; `sh tools/where.sh`
# says which has room). The commit is fetched from this laptop over ssh (felix's remote `oscar`, else
# origin when pushed) into a run worktree /tmp/sp2-run-<sha>-<pid> on felix, the command runs there
# under felix's own `sh tools/lane.sh [-m GB] <n> sh -c '<command>'` (n processes of GB each, as for
# the local lane; its memory gate and slots apply), niced (10); the output streams here; the named
# paths are copied back under design/out/felix/<short ref>/ (never in place); the worktree goes. -i <path> (repeat it) ships a gitignored input
# of this checkout (design/out/rl/law.json: nothing but web/assets and cad/out goes unless named), into the same place in the worktree.
# SP2_REMOTE=oscar sends it to oscar instead (design/out/oscar/<short>/; from felix, tools/run.sh does when oscar has the room: the commit must be
# on origin, oscar's main checkout is never fast-forwarded). SP2_RUN_STARTED=<file> is touched when the job is launched: without it nothing ran there
# (tools/run.sh then runs the job here). Used by tools/run.sh; by hand it is the same.
# Before each run felix's main checkout is fast-forwarded to oscar's main when it is clean: lane.sh
# hands over to that checkout's copy of itself, so this keeps felix's lane current.
# Build products: web/assets and cad/out are this checkout's. When their asset signature is felix
# main's (space/signature.py; same bytes of rig/catalog/joint_limits and the same code constants) the
# run worktree links to felix main's two directories (SP2_FELIX_ASSETS=ship tars this checkout's
# instead: for a job that rewrites them — `npm run assets` — a link would write into felix main's);
# otherwise they are tarred over (tar | ssh: macOS openrsync cannot push), and only when this checkout's are fresh (host/tools/assetspair.py:
# built from its current inputs, motion space and pair); stale or unknown, the run is refused and says how to fix it. venv: the keyed venv for this
# checkout's uv.lock (tools/felix-venv.sh); node_modules: felix main's.
# Cancelled (INT/TERM), the run's whole process group on felix is killed and its worktree removed.
# Whole script in main(): the shell reads a function whole, so editing this file while a run waits
# does not shift the bytes it reads next. Locked on felix for the run's life (tools/felix-lib.sh
# felix_hold) so tools/felix-gc.sh never sweeps a run that is still going; a cleanup that fails says
# so (felix-gc sweeps what it left).
#   sh tools/felix-run.sh 1 HEAD 'uv run pytest -q tests/test_lane.py'
#   sh tools/felix-run.sh -m 2 4 HEAD 'npm run space' web/assets/motion_space.json
set -eu
(set -o pipefail) 2>/dev/null && set -o pipefail  # a failed tar is a failure
main() {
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
  pid=  # set before the traps: an interrupt before the background ssh starts has nothing to kill

  felix_hold  # (the other Mac down: it says so and fails; no job was started: SP2_RUN_STARTED below)
  heartbeat_start  # while the run is alive, felix's queue and locks are named every SP2_FELIX_HEARTBEAT_S (600) s on stderr
  trap 'heartbeat_stop; felix_cleanup' EXIT
  trap '[ -z "$pid" ] || kill $pid 2>/dev/null || :; exit 130' INT TERM

  # felix main fast-forwarded from origin/main (clean, on main only; every commit is pushed there. It used to fetch oscar's main,
  # a person's checkout that never moves: felix main sat at the plan's base for a day and lane.sh's hand-over ran its old tools),
  # then the commit: from oscar
  # by its sha (git's v2 protocol serves any sha), else origin; kept under refs/runs/<id> (the cleanup deletes it) for the worktree.
  # Sent from felix to oscar the commit must be on origin (tools/run.sh checks).
  # Never FETCH_HEAD (11-30: runs share it, and one run's fetch of an oscar snapshot landed between another's fetch of main and its
  # merge of FETCH_HEAD: felix main fast-forwarded onto a working-tree snapshot. Main merges origin's ref by name; no fetch writes FETCH_HEAD.
  if [ "$target_name" = felix ]; then
    ssh_ "$target" "cd $repo && if [ \"\$(git branch --show-current)\" = main ] && git diff --quiet && git diff --cached --quiet \
      && git fetch -q --no-write-fetch-head origin +refs/heads/main:refs/remotes/origin/main 2>/dev/null \
      && git merge -q --ff-only refs/remotes/origin/main 2>/dev/null; then :; \
      else echo 'felix-run: felix main not fast-forwarded (dirty, off main, or no news)' >&2; fi" || :
    fetch="git fetch -q --no-write-fetch-head oscar $ref:refs/runs/$id/ref || git fetch -q --no-write-fetch-head origin $ref:refs/runs/$id/ref"
  else fetch="git fetch -q --no-write-fetch-head origin $ref:refs/runs/$id/ref"; fi
  # Run worktrees a killed run left behind (its cleanup never ran): idle (no process names the path) and over an hour old go first (a run between
  # its worktree and its job, shipping assets or building its venv, is idle for minutes; a day left them piling up, 11-30).
  # (find, not a glob: felix's login shell is zsh, where an unmatched /tmp/sp2-run-* aborts the command and with it every run, 11-30;
  # /tmp/ with the slash: /tmp is a symlink, which find does not enter)
  ssh_ "$target" "cd $repo && { for d in \$(find ${run_marker%/*}/ -maxdepth 1 -type d -name $(q "${run_marker##*/}*") -mmin +60); do \
    ! pgrep -f \"\$d\" >/dev/null && { git worktree remove --force \"\$d\" 2>/dev/null || rm -rf \"\$d\"; }; done; git worktree prune; } 2>/dev/null || :"
  ssh_ "$target" "cd $repo && { git cat-file -e $ref 2>/dev/null && git update-ref refs/runs/$id/ref $ref \
    || $fetch; } \
    && git worktree add -q --detach $run $ref && ln -s ~/$repo/node_modules $run/node_modules" \
    || { echo "felix-run: $short could not be fetched on $target_name (not on the other repo or origin?)" >&2; exit 69; }

  assets_
  if [ -n "$ins" ]; then  # same tar | ssh as assets_ (macOS openrsync cannot push)
    COPYFILE_DISABLE=1 tar --no-xattrs -C "$top" -cf - $ins | ssh_ "$target" "tar -C $run -xf -" || { echo "felix-run: could not ship$ins" >&2; exit 69; }
    echo "felix-run: shipped$ins" >&2
  fi
  # The venv for this checkout's uv.lock: built once per key (tools/felix-venv.sh: bounded, logged, stamped last, one build at a time
  # per key), then used as it is: a stamped venv costs no uv call. The build's own output is on felix (<venv>.log); its failure says where.
  # UV_FROZEN: the run never rewrites uv.lock.
  venv=$(ssh_ "$target" "cd $run && sh tools/felix-venv.sh ensure \$HOME/.cache/sp2-venv" | tail -n 1) || {
    echo "felix-run: the venv for this uv.lock is not ready on $target_name (see the lines above; $(felix_state_cmd) names felix's queue)" >&2
    ssh_ "$target" "$(felix_state_cmd)" 2>&1 | sed 's/^/felix-run:   /' >&2 || :
    exit 1
  }
  case $venv in /*) ;; *) echo "felix-run: no venv path from $target_name: got '$venv'" >&2; exit 1 ;; esac

  # In the background and waited for: a TERM runs the cleanup now, not once the run ends. A plain sh -c, no
  # exec: its command line holds $run, which is how the cleanup finds the group (the job's own need not).
  status=0
  # the job runs in the keyed venv, with no sync of its own (the stamp says it matches this uv.lock)
  job="cd \"\$1\" && shift && nice -n 10 env PATH=\$HOME/.local/bin:/opt/homebrew/bin:\$PATH UV_FROZEN=1 UV_NO_SYNC=1 UV_PROJECT_ENVIRONMENT=$(q "$venv") SP2_LOCAL=1 sh \"\$@\"; r=\$?; exit \$r"
  [ -z "${SP2_RUN_STARTED:-}" ] || : >"$SP2_RUN_STARTED"  # from here the job may have run: tools/run.sh does not run it again here
  ssh_ "$target" "sh -c $(q "$job") felix-run $(q "$run") tools/lane.sh ${gb:+-m $gb} $n sh -c $(q "$cmd")" </dev/null &
  pid=$!
  wait $pid || status=$?
  if [ $# -gt 0 ]; then
    mkdir -p "$back"
    paths=; for f in "$@"; do paths="$paths $(q "$f")"; done
    if ssh_ "$target" "cd $run && tar -cf -$paths" | tar -C "$back" -xf -; then
      echo "felix-run: copied$paths to $back"
    else
      echo "felix-run: copying$paths back failed" >&2
      [ "$status" -ne 0 ] || status=1
    fi
  fi
  echo "$target_name: $cmd at $short: exit $status"
  exit $status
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
usage_() { echo "usage: sh tools/felix-run.sh [-m GB] [-i path …] <processes ≥ 1> <ref> '<command>' [path …]" >&2; exit 2; }
# assets_: web/assets and cad/out into the run worktree: linked to felix main's when their signature is the same, else tarred.
assets_() {
  [ -d "$top/web/assets" ] || { echo "felix-run: this checkout has no web/assets: none shipped (npm run assets builds them)" >&2; return 0; }
  sig='from space.signature import assets_signature as s; print(s())'
  mine=$(cd "$top" && uv run python -c "$sig" 2>/dev/null) || mine=
  there=$(ssh_ "$target" "cd $repo && PATH=\$HOME/.local/bin:/opt/homebrew/bin:\$PATH uv run python -c $(q "$sig")" 2>/dev/null) || there=
  if [ -n "$mine" ] && [ "$mine" = "$there" ] && [ "${SP2_FELIX_ASSETS:-}" != ship ]; then
    ssh_ "$target" "mkdir -p $run/web $run/cad && ln -s ~/$repo/web/assets $run/web/assets && ln -s ~/$repo/cad/out $run/cad/out"
    echo "felix-run: web/assets, cad/out: felix main's (signature $mine)" >&2
  else
    # Shipping: only assets built from this checkout's inputs (host/tools/assetspair.py: the leaf judge and the pair; the record is source/provenance.py's). A stale or
    # unknown copy would compute on felix with another checkout's geometry. SP2_FELIX_ASSETS=ship skips the check: a job that rebuilds them.
    fresh="freshness not checked (SP2_FELIX_ASSETS=ship)"
    if [ "${SP2_FELIX_ASSETS:-}" != ship ]; then
      rc=0
      fresh=$(cd "$top" && [ -f host/tools/assetspair.py ] && uv run python -m host.tools.assetspair 2>&1) || rc=$?
      [ -n "$fresh" ] || fresh="unknown: this checkout has no host/tools/assetspair.py (or it printed nothing)"
      if [ "$rc" -ne 0 ]; then
        echo "felix-run: web/assets not shipped to $target_name: $fresh. Fix: \`npm run assets\` in this checkout, or run from a checkout whose assets match felix main (signature $there)" >&2
        exit 69
      fi
    fi
    have=$(cd "$top" && { ls -d web/assets cad/out 2>/dev/null || :; } | tr '\n' ' ')  # cad/out may be absent (a checkout that never built): ship what is here, say what is not
    COPYFILE_DISABLE=1 tar --no-xattrs -C "$top" -cf - $have | ssh_ "$target" "tar -C $run -xf -"
    [ -d "$top/cad/out" ] || echo "felix-run: this checkout has no cad/out: not shipped (a job that reads it fails there; npm run build makes it)" >&2
    echo "felix-run: ${have% }: shipped (signature here ${mine:-?}, felix main ${there:-?}; $fresh)" >&2
  fi
}
main "$@"
exit
