#!/bin/sh
# sh tools/felix-venv.sh key [<uv.lock>]                   — the venv key: sha256 of the lock file (default uv.lock)
# sh tools/felix-venv.sh ensure <cache dir>                 — run in a checkout: the venv for this checkout's uv.lock is <cache dir>/<key>,
#                                                            built once (uv sync --frozen: the default groups; bounded by SP2_FELIX_SYNC_S, default 900 s; its
#                                                            log beside it: <venv>.log) and stamped LAST (<venv>/.sp2-stamp holds the key).
#                                                            A stamp that is missing or names another key means a rebuild; a partial build
#                                                            (no stamp) is removed first. Prints the venv path on stdout; "present" or
#                                                            "built in N s" on stderr. Exit 1 with the log's tail when the build fails.
# sh tools/felix-venv.sh ensure-node <cache dir>            — the same for node: <cache dir>/<sha256 of package-lock.json>, built by `npm ci` (its
#                                                            node_modules stamped the same way); a run links it, never felix main's (#367).
# sh tools/felix-venv.sh link-node <cache dir>              — ensure-node, then this checkout's node_modules is a link to that one: what a run's
#                                                            worktree and a deploy's staged checkout use (the asset build bakes the display model
#                                                            with node: twin/display.py). A checkout with its own node_modules directory keeps it.
# sh tools/felix-venv.sh gc <cache dir> [<days>] [--report] — removes the venvs no run has used for <days> (default 2; `ensure` marks each use,
#                                                            <venv>/.sp2-used) and no process runs from, with their log and build lock;
#                                                            --report only names them (#349: a report-only gc let 27 venvs fill felix).
#
# The wedge surface: every run used to `uv sync` its own worktree (silent, unbounded). Now a gate whose key is stamped uses the venv as it
# is; a build happens once per key, one at a time (lockf: a waiter says so), so two runs of the same lock never race a venv.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
. "$here/lane-lib.sh"  # run_marker: the run worktrees' path (gc keeps a key one of them links)
. "$here/plat.sh"  # plat_sha256, plat_mtime: one spelling on Darwin and Linux (every checkout that runs this has plat.sh beside it)
lockf_cmd=$(plat_lockf_cmd "$here")  # the lockf command word for this platform (build below)

key_of() {  # key_of <lock>: the lock's hash
  plat_sha256 "$1" | cut -d' ' -f1
}
lock_of() {  # lock_of <kind>: the lock file a kind is keyed by
  if [ "$1" = node ]; then echo package-lock.json; else echo uv.lock; fi
}
stamp_ok() {  # stamp_ok <venv> <key> [<kind>]: the stamp names this key and the env's own file is there (a partial build has no stamp)
  if [ "${3:-uv}" = node ]; then own=node_modules/.package-lock.json; else own=bin/python; fi
  [ -f "$1/.sp2-stamp" ] && [ "$(cat "$1/.sp2-stamp")" = "$2" ] && [ -e "$1/$own" ]
}
install() {  # install <venv> <kind>: the build itself, from this checkout's lock (bounded by the caller's alarm)
  if [ "$2" = node ]; then
    mkdir -p "$1" && cp package.json package-lock.json "$1/" && nice -n 10 npm ci --prefix "$1" --no-audit --no-fund
  else
    UV_PROJECT_ENVIRONMENT="$1" nice -n 10 uv sync --frozen
  fi
}
_build() {  # _build <venv> <key> <bound> [<kind>]: the one build, run under the build lock (by build). Re-checks the stamp first.
  venv=$1 key=$2 bound=$3 kind=${4:-uv}
  if stamp_ok "$venv" "$key" "$kind"; then return 0; fi  # another run built it while we waited
  rm -rf "$venv"
  s=$(date +%s)
  # bounded, and the whole install tree killed at the bound (stopped first, so it spawns nothing while it is walked): alarm-then-exec
  # killed only the sh and an orphaned `npm ci` kept writing the key's directory after the lock was released. The install stays in its
  # caller's process group, so a caller killed whole (the lock holder's group) takes it along
  if ! perl -e '$b = shift; $p = fork; defined $p or exit 1; if (!$p) { exec @ARGV or exit 127 }
      sub tree { my @q = @_; my @all; while (@q) { my $x = shift @q; push @all, $x; push @q, split " ", `pgrep -P $x`; } @all }
      $SIG{ALRM} = sub { kill "STOP", tree($p); kill "KILL", tree($p) }; alarm $b; waitpid($p, 0); exit($? & 127 ? 1 : $? >> 8)' \
      "$bound" sh "$0" _install "$venv" "$kind" >"$venv.log" 2>&1; then
    echo "venv $key: the $kind install did not finish ($bound s, or it failed); its log: $venv.log" >&2
    tail -n 8 "$venv.log" >&2
    rm -rf "$venv"
    return 1
  fi
  printf '%s\n' "$key" >"$venv/.sp2-stamp.tmp" && mv "$venv/.sp2-stamp.tmp" "$venv/.sp2-stamp"  # the stamp is last, and atomic
  echo "venv $key: built in $(( $(date +%s) - s )) s" >&2
}
build() {  # build <venv> <key> [<kind>]: one build at a time per key; a waiter says so; the wait itself is bounded
  bound=${SP2_FELIX_SYNC_S:-900}
  if ! $lockf_cmd -k -s -t 0 "$1.build.lock" true 2>/dev/null; then
    echo "venv $2: another run is building it: waiting (its log: $1.log)" >&2
  fi
  $lockf_cmd -k -t "$bound" "$1.build.lock" sh "$0" _build "$1" "$2" "$bound" "${3:-uv}" || {
    echo "venv $2: the build failed, or the wait for the build lock ran out ($bound s)" >&2
    return 1
  }
}
ensure() {  # ensure <cache dir> [<kind>]: this checkout's venv (uv) or node_modules' home (node), built if need be; prints its path
  cache=$1 kind=${2:-uv}
  lock=$(lock_of "$kind")
  [ -f "$lock" ] || { echo "venv: no $lock in $(pwd)" >&2; return 2; }
  key=$(key_of "$lock")
  venv=$cache/$key
  mkdir -p "$cache"
  if stamp_ok "$venv" "$key" "$kind"; then echo "venv $key: present" >&2; : >"$venv/.sp2-used"; echo "$venv"; return 0; fi
  build "$venv" "$key" "$kind" || return 1
  stamp_ok "$venv" "$key" "$kind" || { echo "venv $key: no stamp after the build" >&2; return 1; }
  : >"$venv/.sp2-used"  # the last use: what gc ages a venv by (its directory's mtime is its build)
  echo "$venv"
}
link_node() {  # link_node <cache dir>: node_modules here is the keyed one's (built if need be); a real node_modules directory here stays
  if [ -d node_modules ] && [ ! -L node_modules ]; then echo "node_modules: this checkout's own directory, kept" >&2; return 0; fi
  d=$(ensure "$1" node | tail -n 1) || return 1
  case $d in /*) ln -sfn "$d/node_modules" node_modules ;; *) echo "node_modules: no path from ensure-node (got '$d')" >&2; return 1 ;; esac
}
linked() {  # linked <venv>: a run worktree links its node_modules (a node job's processes name the worktree, not the key: pgrep misses them)
  for l in "$run_marker"*/node_modules; do
    [ -L "$l" ] && [ "$(readlink "$l")" = "$1/node_modules" ] && return 0
  done
  return 1
}
gc() {  # gc <cache dir> [<days>] [--report]: the venvs unused for <days> and idle go (or, with --report, are named)
  cache=$1 days=${2:-2} report=${3:-}
  [ -d "$cache" ] || { echo "venv gc: no $cache"; return 0; }
  now=$(date +%s)
  for v in "$cache"/*/; do
    [ -d "$v" ] || continue
    v=${v%/}
    if [ -e "$v/.sp2-used" ]; then mt=$(plat_mtime "$v/.sp2-used"); else mt=$(plat_mtime "$v"); fi
    age=$(( (now - mt) / 86400 ))
    [ "$age" -ge "$days" ] || continue
    if pgrep -f "$v" >/dev/null 2>&1 || linked "$v"; then echo "venv gc: $v is $age days unused but in use: kept"; continue; fi
    if ! $lockf_cmd -k -s -t 0 "$v.build.lock" true 2>/dev/null; then echo "venv gc: $v is being built: kept"; continue; fi
    if [ "$report" = --report ]; then echo "venv gc: $v is $age days unused, idle (would be removed)"; continue; fi
    rm -rf "$v" "$v.log" "$v.build.lock" && echo "venv gc: removed $v ($age days unused)"
  done
  return 0
}
case ${1:-} in
  key) key_of "${2:-uv.lock}" ;;
  ensure) shift; ensure "$@" ;;
  ensure-node) ensure "$2" node ;;
  link-node) link_node "$2" ;;
  _install) shift; install "$@" ;;
  gc) shift; gc "$@" ;;
  _build) shift; _build "$@" ;;
  *) echo "usage: sh tools/felix-venv.sh key|ensure|ensure-node|link-node|gc ..." >&2; exit 2 ;;
esac
