#!/bin/sh
# A cloud session as a machine that judges branches (docs/workflow.md 〈推送閘〉). In a checkout of this repository:
#   sh tools/cloud-runner.sh start serve                 judge what `python -m source.cloudgreen ask` asks for, commit after commit, until nothing
#                                                        was asked for IDLE_S (1800) seconds
#   sh tools/cloud-runner.sh start shard BRANCH I/K      once: share I of K of the tests BRANCH reaches; `lint` for I/K: its push gate
#   sh tools/cloud-runner.sh start cmd BRANCH NAME CMD   once: CMD in BRANCH's checkout, with OUT set to a folder for its files; the output goes to
#                                                        the branch review/run-NAME (run-out/: rc, log, times and what CMD wrote)
#   sh tools/cloud-runner.sh wait                        returns within 9 minutes; the last line begins with ENDED once the run is over
#   sh tools/cloud-runner.sh report                      what to say at the end
# `start` returns at once. serve reads one branch of origin, cloud/gate, once a minute; its machines share the work out by themselves
# (source/cloudwork.py Taker), so any number of them can be started, or be lost, at any time.
D=${RUN_DIR:-/tmp/cloud-run}
GATE=refs/remotes/origin/cloud/gate
export SP2_NO_JOBDESK='cloud session: no jobdesk'
now() { date +%s; }
fetch() { b=$1; shift; git fetch -q origin "+refs/heads/$b:refs/remotes/origin/$b" "$@"; }

# prepare BRANCH [COMMIT]: the warm checkout on that commit, everything it needs up to date
prepare() {
  T0=$(now); export T0
  fetch main && fetch "$1" && git checkout -q -f --detach "${2:-refs/remotes/origin/$1}" && git clean -fdq || { echo "no commit ${2:-of} $1" >"$D/ready.log"; return 1; }
  t1=$(now)
  npm run bootstrap >"$D/ready.log" 2>&1; rc=$?
  echo "$1 $(git rev-parse --short=9 HEAD): checkout $((t1 - T0)) s, ready $(($(now) - T0)) s, bootstrap rc=$rc"
  return $rc
}

green() { uv run python -m source.cloudgreen "$@"; }

# taken BRANCH COMMIT TIME: every share of that ask has a machine (the names of their branches end in <i>of<k>)
taken() { git ls-remote origin "refs/heads/cloud/green-$1-$(printf %.9s "$2")-$3-*" | awk -F of '{ k = $NF } END { exit !(NR && NR >= k) }'; }

# asked: the first line of the gate's list (BRANCH COMMIT TIME, newest first) this machine has something to do for. judged/TIME-COMMIT is
# there once it has worked on it, or found every share taken, and holds the time at which to look again for a share whose machine is overdue.
asked() {
  sha=$(git ls-remote origin refs/heads/cloud/gate | cut -f1)
  [ -n "$sha" ] || return 1
  [ "$sha" = "$(git rev-parse -q --verify $GATE)" ] || fetch cloud/gate || return 1
  git show $GATE:list | while read -r b c t; do
    [ -e "$D/judged/$t-$c" ] || ! taken "$b" "$c" "$t" || echo $(($(now) + 900)) >"$D/judged/$t-$c"
    due=$(cat "$D/judged/$t-$c" 2>/dev/null) || due=0
    if [ -n "$due" ] && [ "$(now)" -ge "$due" ]; then echo "$b $c $t"; break; fi
  done | grep .
}

serve() {
  mkdir -p "$D/judged"
  asked >/dev/null || prepare main || tail -5 "$D/ready.log"
  idle=$(now)
  while [ $(($(now) - idle)) -lt "${IDLE_S:-1800}" ]; do
    if job=$(asked); then
      # shellcheck disable=SC2086 # three words
      set -- $job
      : >"$D/judged/$3-$2"
      if prepare "$1" "$2"; then green work "$1" --again "$D/judged/$3-$2" || green broken "$1" "$D/log"
      else tail -5 "$D/ready.log"; green broken "$1" "$D/ready.log"; fi
      idle=$(now)
    else sleep 60; fi
  done
  echo "nothing asked for ${IDLE_S:-1800} s"
}

# cmd BRANCH NAME CMD...: run it and push what came of it
cmd() {
  branch=$1 name=$2; shift 2
  export OUT="$D/out"; mkdir -p "$OUT"
  if prepare "$branch"; then sh -c "$*" >"$OUT/log" 2>&1; rc=$?; else rc=1; cp "$D/ready.log" "$OUT/log"; fi
  sha=$(git rev-parse HEAD)
  echo $rc >"$OUT/rc"; echo "cmd $branch $sha rc=$rc seconds=$(($(now) - T0)) host=$CLOUD_MACHINE" | tee "$OUT/times"
  git checkout -q -f --detach "$sha" && rm -rf run-out && cp -R "$OUT" run-out && git add -f run-out &&
    git -c core.hooksPath=/dev/null commit -q -m "Raw output of $name: rc $rc on $sha" &&
    git -c core.hooksPath=/dev/null push -q -f origin "HEAD:refs/heads/review/run-$name" || { echo "review/run-$name could not be pushed"; rc=1; }
  return $rc
}

verb=${1:-}; [ $# -eq 0 ] || shift
case $verb in
  start)
    if [ -f "$D/pid" ] && [ ! -f "$D/rc" ] && kill -0 "$(cat "$D/pid")" 2>/dev/null; then echo "a run is going on here: wait for it" >&2; exit 1; fi
    cd "$(git rev-parse --show-toplevel)" && rm -rf "$D" && mkdir -p "$D" || exit 1
    cp "$0" "$D/runner.sh"  # the checkout under this script changes while it runs
    CLOUD_MACHINE=$(hostname)-$(od -An -N3 -tx1 /dev/urandom | tr -d ' \n')
    export CLOUD_MACHINE
    nohup sh "$D/runner.sh" do "$@" >"$D/log" 2>&1 &
    echo $! >"$D/pid"; echo "started $CLOUD_MACHINE" ;;
  do)
    what=${1:-}; [ $# -eq 0 ] || shift
    case $what in
      serve) serve; rc=0 ;;
      shard) if prepare "$1"; then green run "$1" --shard "$2"; rc=$?; else tail -5 "$D/ready.log"; green broken "$1" "$D/ready.log"; rc=1; fi ;;
      cmd) cmd "$@"; rc=$? ;;
      *) echo "unknown: $what"; rc=64 ;;
    esac
    echo $rc >"$D/rc" ;;
  wait)
    i=0; while [ $i -lt 52 ] && [ ! -f "$D/rc" ]; do sleep 10; i=$((i + 1)); done
    if [ -f "$D/rc" ]; then echo "ENDED rc=$(cat "$D/rc")"; else tail -2 "$D/log" | cut -c1-200; echo "still running: wait again"; fi ;;
  report) grep -vE '^(ok |warning: |.*UV_)' "$D/log" | cut -c1-240 | tail -60 ;;
  *) sed -n '2,/^[^#]/p' "$0" | sed -n 's/^# \{0,1\}//p' >&2; exit 64 ;;
esac
