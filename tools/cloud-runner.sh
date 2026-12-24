#!/bin/sh
# A cloud session as a machine that judges branches (docs/workflow.md 〈推送閘〉). In a checkout of this repository:
#   sh tools/cloud-runner.sh start serve                 judge what `python -m source.cloudgreen ask` asks for, commit after commit, until nothing
#                                                        was asked for IDLE_S (1800) seconds
#   sh tools/cloud-runner.sh judge                       in the foreground, for a machine that has other work too: what is asked now; exit 1 at
#                                                        once when nothing is, or every share has its machine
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

# due BRANCH COMMIT TIME: when that ask has work for one more machine: 0 (a share has no machine: the names of their branches end in <i>of<k>),
# or the time at which the first machine that has one is overdue; nothing when all are judged, or the branch is gone (it has landed)
due() {
  mine=cloud/green-$1-$(printf %.9s "$2")-$3
  at=$(git ls-remote origin "refs/heads/$1" "refs/heads/$mine-*") || return 1
  printf '%s\n' "$at" | grep -q "	refs/heads/$1\$" || return 0
  if printf '%s\n' "$at" | awk -F of '/refs.heads.cloud.green-/ { n++; k = $NF } END { exit n && n >= k }'; then echo 0; return; fi
  git fetch -q origin "+refs/heads/$mine-*:refs/remotes/origin/$mine-*" || return 1
  git for-each-ref --format='%(refname)' "refs/remotes/origin/$mine-*" | while read -r share; do git show "$share:GREEN.json"; done |
    sed -n 's/^.*"until": \([0-9]*\).*/\1/p' | sort -n | head -1
}

# asked: the first line of the gate's list (BRANCH COMMIT TIME) this machine has something to do for, the oldest ask first: branches land in the
# order they were asked. judged/TIME-COMMIT holds what `due` said of it, and is empty once this machine has nothing more to do there. After
# GIVE_UP_S (two hours) no machine starts on what an ask left open: its asker has gone on, or asks again.
asked() {
  sha=$(git ls-remote origin refs/heads/cloud/gate | cut -f1)
  [ -n "$sha" ] || return 1
  [ "$sha" = "$(git rev-parse -q --verify $GATE)" ] || fetch cloud/gate || return 1
  git show $GATE:list | sort -n -k 3,3 | while read -r b c t; do
    at=$(cat "$D/judged/$t-$c" 2>/dev/null) || at=0
    [ -n "$at" ] && [ "$(now)" -ge "$at" ] && [ $(($(now) - t)) -lt "${GIVE_UP_S:-7200}" ] || continue
    at=$(due "$b" "$c" "$t") || break
    echo "$at" >"$D/judged/$t-$c"
    if [ -n "$at" ] && [ "$(now)" -ge "$at" ]; then echo "$b $c $t"; break; fi
  done | grep .
}

# judge: takes shares of one asked commit until none is free; 1 at once when nothing that is asked has work for this machine
judge() {
  job=$(asked) || return 1
  # shellcheck disable=SC2086 # three words
  set -- $job
  echo "== judge $*"
  : >"$D/judged/$3-$2"  # a machine that cannot judge it does not come back to it
  if prepare "$1" "$2"; then green work "$1" --again "$D/judged/$3-$2" || green broken "$1" "$D/log"
  else tail -5 "$D/ready.log"; green broken "$1" "$D/ready.log"; fi
  return 0
}

serve() {
  asked >/dev/null || prepare main || tail -5 "$D/ready.log"
  idle=$(now)
  while [ $(($(now) - idle)) -lt "${IDLE_S:-1800}" ]; do
    if judge; then idle=$(now); else sleep 60; fi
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

# own: this script and the machine's name for the run that follows; the checkout under the script changes while it runs
own() {
  cd "$(git rev-parse --show-toplevel)" && mkdir -p "$D/judged" && cp "$0" "$D/runner.sh" || exit 1
  : "${CLOUD_MACHINE:=$(hostname)-$(od -An -N3 -tx1 /dev/urandom | tr -d ' \n')}"
  export CLOUD_MACHINE
}

verb=${1:-}; [ $# -eq 0 ] || shift
case $verb in
  start)
    if [ -f "$D/pid" ] && [ ! -f "$D/rc" ] && kill -0 "$(cat "$D/pid")" 2>/dev/null; then echo "a run is going on here: wait for it" >&2; exit 1; fi
    rm -rf "$D"; own
    nohup sh "$D/runner.sh" do "$@" >"$D/log" 2>&1 &
    echo $! >"$D/pid"; echo "started $CLOUD_MACHINE" ;;
  judge) own; exec sh "$D/runner.sh" do judge ;;
  do)
    what=${1:-}; [ $# -eq 0 ] || shift
    case $what in
      serve) serve; rc=0 ;;
      judge) judge; rc=$? ;;
      shard) if prepare "$1"; then green run "$1" --shard "$2"; rc=$?; else tail -5 "$D/ready.log"; green broken "$1" "$D/ready.log"; rc=1; fi ;;
      cmd) cmd "$@"; rc=$? ;;
      *) echo "unknown: $what"; rc=64 ;;
    esac
    echo $rc >"$D/rc"; exit $rc ;;
  wait)
    i=0; while [ $i -lt 52 ] && [ ! -f "$D/rc" ]; do sleep 10; i=$((i + 1)); done
    if [ -f "$D/rc" ]; then echo "ENDED rc=$(cat "$D/rc")"; else tail -2 "$D/log" | cut -c1-200; echo "still running: wait again"; fi ;;
  report) grep -vE '^(ok |warning: |.*UV_)' "$D/log" | cut -c1-240 | tail -60 ;;
  *) sed -n '2,/^[^#]/p' "$0" | sed -n 's/^# \{0,1\}//p' >&2; exit 64 ;;
esac
