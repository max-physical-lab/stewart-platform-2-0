#!/bin/sh
# A cloud session as a plain test runner (branch cloud/runner, not part of main).
#   sh run.sh start pool                    judge what `python -m source.cloudgreen ask` asks for (main's tools/cloud-runner.sh), and between that
#                                           take the tasks of the branch cloud/queue one after the other, until none is left for 15 minutes
#                                           or it takes a `ID stop` line (cloudq.sh release N: only a machine with nothing to do gets to one)
#   sh run.sh start shard BRANCH I K        one task: shard I of K of the files BRANCH reaches (source.cloudgreen pushes the green verdict itself)
#   sh run.sh start cmd BRANCH NAME CMD     one task: CMD in BRANCH's checkout, with OUT set to a folder for its files
#   sh run.sh wait                          returns within 9 minutes; prints ENDED once the run is over
#   sh run.sh report                        what to say at the end
# cloud/queue holds one file, `queue`: a task a line, most urgent first: ID shard BRANCH I K  |  ID cmd BRANCH NAME CMD...  |  ID stop
# A task belongs to the machine whose push creates cloud/claim-ID (the server takes only the first). Every task ends with the branch
# review/run-ID (review/run-NAME for a cmd): run-out/ holds rc, log, times, meter (what the machine used, a line every 2 s) and what the command wrote.
D=${RUN_DIR:-/tmp/run}
export SP2_NO_JOBDESK='cloud session: no jobdesk'
# Since 2027-01-02 these machines list the package sites in NO_PROXY but have no route of their own (no name lookup): only the configured
# proxy reaches anything. Where that is so, everything but the machine itself and Anthropic's own hosts goes through that proxy.
if [ -n "${HTTPS_PROXY:-}" ] && ! getent hosts files.pythonhosted.org > /dev/null 2>&1; then
  NO_PROXY=$(printf '%s' "${NO_PROXY:-}" | tr ',' '\n' | grep -E '^(localhost|::1?$|[0-9]|.*anthropic\.com$)' | paste -sd, -)
  no_proxy=$NO_PROXY; export NO_PROXY no_proxy
  echo "package sites through the proxy: $(curl -sS -m 20 -o /dev/null -w '%{http_code}' https://files.pythonhosted.org/ 2>&1 | cut -c1-120)"
fi
now() { date +%s; }
# sample: what this machine has used by now: the time, CPU seconds of all processes, CPU seconds its host took away, MB of memory in use
sample() {
  awk -v t="$(now)" '/^cpu /{c = ($2 + $3 + $4 + $7 + $8) / 100; s = $9 / 100} /^MemTotal/{m = $2} /^MemAvailable/{m -= $2}
    END {printf "%d %.2f %.2f %d\n", t, c, s, m / 1024}' /proc/stat /proc/meminfo
}
# used FILE: over a file of samples the CPU seconds, how many cores that is, and the most memory in use above what was in use at the start
used() {
  awk 'NR == 1 {t = $1; c = $2; m = $4} $4 > p {p = $4} {T = $1; C = $2}
    END {printf "cpu_s=%d cores=%.2f mem_mb=%d", C - c, (T > t) ? (C - c) / (T - t) : 0, p - m}' "$1"
}
push() { git -c core.hooksPath=/dev/null push -q "$@"; }

# setup LOG: this checkout ready to run its tests. A branch cut before the bootstrap learned to do without jobdesk borrows the newer one (bootstrap.sh here)
setup() {
  npm run bootstrap > "$1" 2>&1 && return 0
  # npm 10 now and then ends with "Exit handler never called!" behind a proxy (two machines of one batch, 2027-01-02): the same call again works
  for again in 1 2; do grep -q 'Exit handler never called' "$1" || break; npm run bootstrap > "$1" 2>&1 && return 0; done
  git fetch -q origin +refs/heads/cloud/runner:refs/remotes/origin/cloud/runner
  git show refs/remotes/origin/cloud/runner:bootstrap.sh > tools/bootstrap.sh; npm run bootstrap >> "$1" 2>&1; r=$?
  git checkout -q -- tools/bootstrap.sh; return $r
}

# task ID KIND BRANCH ...: run one task and push what came of it; returns its exit code
task() {
  id=$1 kind=$2 branch=$3; shift 3; t0=$(now); L=$D/$id; rm -rf "$L"; mkdir -p "$L"; export OUT="$L"; name=$id
  if git fetch -q origin "$branch" && git checkout -q -f -B "$branch" FETCH_HEAD && git clean -fdq; then
    setup "$L/bootstrap.log"; rc=$?
    [ $rc -eq 0 ] || echo "bootstrap rc=$rc" > "$L/log"
  else rc=1; echo "no branch $branch" > "$L/log"; fi
  sha=$(git rev-parse HEAD) t1=$(now)
  while :; do sample; sleep 2; done > "$L/meter" 2>&1 & meter=$!
  if [ $rc -ne 0 ]; then bad=$((${bad:-0} + 1)); [ "$kind" = shard ] || name=$1
  elif [ "$kind" = shard ]; then uv run python -m source.cloudgreen run "$branch" --shard "$1/$2" -j 4 > "$L/log" 2>&1; rc=$?; bad=0
  else bad=0 name=$1; shift; sh -c "$*" > "$L/log" 2>&1; rc=$?; fi
  kill $meter; sample >> "$L/meter" 2>&1
  echo $rc > "$L/rc"; echo "$id $kind $branch $sha rc=$rc ready_s=$((t1 - t0)) run_s=$(($(now) - t1)) host=$(hostname) ended=$(date -u +%H:%M:%SZ) $(used "$L/meter")" | tee "$L/times"
  git checkout -q -f --detach "$sha" && rm -rf run-out && mkdir run-out && cp -R "$L"/. run-out/ && git add -f run-out \
    && git -c core.hooksPath=/dev/null commit -q -m "Raw output of $name: rc $rc on $sha" && push -f origin "HEAD:refs/heads/review/run-$name" || echo "push of review/run-$name failed"
  return $rc
}

# next: print the first task nobody has claimed, after claiming it; `- stop` when MACHINES (5) others are at work on the list already
next() {
  git fetch -q origin +refs/heads/cloud/queue:refs/remotes/origin/cloud/queue || return 1
  refs=$(git ls-remote origin 'refs/heads/cloud/claim-*' 'refs/heads/review/run-*' | sed 's#.*refs/heads/##')
  taken=$(printf '%s\n' "$refs" | sed -n 's#^cloud/claim-##p')
  git show refs/remotes/origin/cloud/queue:queue | grep -v '^#\|^up-' | grep . > "$D/list"
  busy=$(printf '%s\n' "$refs" | awk 'NR == FNR {r[$1] = 1; next} $2 != "stop" && (("cloud/claim-" $1) in r) && !(("review/run-" ($2 == "shard" ? $1 : $4)) in r) {n++} END {print n + 0}' - "$D/list")
  [ "$busy" -lt "${MACHINES:-5}" ] || { echo '- stop'; return; }
  while read -r id rest; do
    printf '%s\n' "$taken" | grep -qx -- "$id" && continue
    mark=$(git commit-tree "$(git mktree < /dev/null)" -m "$id taken by $(hostname) $$ at $(date -u +%FT%TZ)")
    push origin "$mark:refs/heads/cloud/claim-$id" 2>/dev/null || continue
    printf '%s %s\n' "$id" "$rest"; break
  done < "$D/list"
}

case $1 in
start) shift; rm -rf "$D"; mkdir -p "$D"; nohup sh "$0" do "$@" > "$D/log" 2>&1 & echo started ;;
do)
  shift
  if [ "$1" = pool ]; then
    # ends after 15 minutes without a task, on a stop line, after 4 hours, or when two branches in a row could not be set up (this machine is at fault then,
    # and would go through the whole list); a newer run.sh takes over between two tasks
    began=${BEGAN:-$(now)} idle=$(now) bad=0
    while [ $(($(now) - idle)) -lt "${IDLE_S:-900}" ] && [ $(($(now) - began)) -lt 14400 ] && [ "$bad" -lt 2 ]; do
      git fetch -q origin +refs/heads/cloud/runner:refs/remotes/origin/cloud/runner && git show refs/remotes/origin/cloud/runner:run.sh > "$D/new.sh" &&
        ! cmp -s "$D/new.sh" "$0" && n="$D/run-$(now).sh" && cp "$D/new.sh" "$n" && BEGAN=$began exec sh "$n" do pool
      git fetch -q origin +refs/heads/main:refs/remotes/origin/main && git show refs/remotes/origin/main:tools/cloud-runner.sh > "$D/judge.sh" &&
        RUN_DIR="$D/gate" sh "$D/judge.sh" judge && idle=$(now) && continue
      line=$(next)
      if [ -n "$line" ]; then
        printf '== %s\n' "$line" | cut -c1-200
        case $line in *' stop') break ;; esac
        # shellcheck disable=SC2086 # the line is words
        set -f; task $line; set +f; idle=$(now)
      else sleep "${POLL_S:-60}"; fi
    done
    rc=0
  elif [ "$1" = shard ]; then task "$2-$3of$4" "$@"; rc=$?
  else kind=$1 branch=$2 name=$3; shift 3; task "$name" "$kind" "$branch" "$name" "$*"; rc=$?; fi
  echo $rc > "$D/rc" ;;
wait) i=0; while [ $i -lt 52 ] && [ ! -f "$D/rc" ]; do sleep 10; i=$((i + 1)); done
  [ -f "$D/rc" ] && echo "ENDED rc=$(cat "$D/rc")" || { echo "still running"; tail -2 "$D/log" | cut -c1-200; } ;;
report) nproc; free -g | head -2; grep -E '^==|rc=|failed' "$D/log" | cut -c1-220 | tail -60 ;;
esac
