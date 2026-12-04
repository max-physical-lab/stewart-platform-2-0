#!/bin/sh
# sh tools/felix-venv.sh key [<uv.lock>]                   — the venv key: sha256 of the lock file (default uv.lock)
# sh tools/felix-venv.sh ensure <cache dir>                 — run in a checkout: the venv for this checkout's uv.lock is <cache dir>/<key>,
#                                                            built once (uv sync --frozen: the default groups; bounded by SP2_FELIX_SYNC_S, default 900 s; its
#                                                            log beside it: <venv>.log) and stamped LAST (<venv>/.sp2-stamp holds the key).
#                                                            A stamp that is missing or names another key means a rebuild; a partial build
#                                                            (no stamp) is removed first. Prints the venv path on stdout; "present" or
#                                                            "built in N s" on stderr. Exit 1 with the log's tail when the build fails.
# sh tools/felix-venv.sh gc <cache dir> [<days>] [--report] — removes the venvs no run has used for <days> (default 2; `ensure` marks each use,
#                                                            <venv>/.sp2-used) and no process runs from, with their log and build lock;
#                                                            --report only names them (#349: a report-only gc let 27 venvs fill felix).
#
# The wedge surface: every run used to `uv sync` its own worktree (silent, unbounded). Now a gate whose key is stamped uses the venv as it
# is; a build happens once per key, one at a time (lockf: a waiter says so), so two runs of the same lock never race a venv.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
. "$here/plat.sh"  # plat_sha256, plat_mtime: one spelling on Darwin and Linux (every checkout that runs this has plat.sh beside it)
lockf_cmd=$(plat_lockf_cmd "$here")  # the lockf command word for this platform (build below)

key_of() {  # key_of <lock>: the lock's hash
  plat_sha256 "$1" | cut -d' ' -f1
}
stamp_ok() {  # stamp_ok <venv> <key>: the stamp names this key and the venv's python is there (a partial build has no stamp)
  [ -f "$1/.sp2-stamp" ] && [ "$(cat "$1/.sp2-stamp")" = "$2" ] && [ -e "$1/bin/python" ]
}
_build() {  # _build <venv> <key> <bound>: the one build, run under the build lock (by build). Re-checks the stamp first.
  venv=$1 key=$2 bound=$3
  if stamp_ok "$venv" "$key"; then return 0; fi  # another run built it while we waited
  rm -rf "$venv"
  s=$(date +%s)
  if ! UV_PROJECT_ENVIRONMENT="$venv" perl -e 'alarm shift; exec @ARGV' "$bound" nice -n 10 uv sync --frozen >"$venv.log" 2>&1; then
    echo "venv $key: uv sync did not finish ($bound s, or it failed); its log: $venv.log" >&2
    tail -n 8 "$venv.log" >&2
    rm -rf "$venv"
    return 1
  fi
  printf '%s\n' "$key" >"$venv/.sp2-stamp.tmp" && mv "$venv/.sp2-stamp.tmp" "$venv/.sp2-stamp"  # the stamp is last, and atomic
  echo "venv $key: built in $(( $(date +%s) - s )) s" >&2
}
build() {  # build <venv> <key>: one build at a time per key; a waiter says so; the wait itself is bounded
  bound=${SP2_FELIX_SYNC_S:-900}
  if ! $lockf_cmd -k -s -t 0 "$1.build.lock" true 2>/dev/null; then
    echo "venv $2: another run is building it: waiting (its log: $1.log)" >&2
  fi
  $lockf_cmd -k -t "$bound" "$1.build.lock" sh "$0" _build "$1" "$2" "$bound" || {
    echo "venv $2: the build failed, or the wait for the build lock ran out ($bound s)" >&2
    return 1
  }
}
ensure() {  # ensure <cache dir>: this checkout's venv, built if need be; prints its path
  cache=$1
  [ -f uv.lock ] || { echo "venv: no uv.lock in $(pwd)" >&2; return 2; }
  key=$(key_of uv.lock)
  venv=$cache/$key
  mkdir -p "$cache"
  if stamp_ok "$venv" "$key"; then echo "venv $key: present" >&2; : >"$venv/.sp2-used"; echo "$venv"; return 0; fi
  build "$venv" "$key" || return 1
  stamp_ok "$venv" "$key" || { echo "venv $key: no stamp after the build" >&2; return 1; }
  : >"$venv/.sp2-used"  # the last use: what gc ages a venv by (its directory's mtime is its build)
  echo "$venv"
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
    if pgrep -f "$v" >/dev/null 2>&1; then echo "venv gc: $v is $age days unused but in use: kept"; continue; fi
    if ! $lockf_cmd -k -s -t 0 "$v.build.lock" true 2>/dev/null; then echo "venv gc: $v is being built: kept"; continue; fi
    if [ "$report" = --report ]; then echo "venv gc: $v is $age days unused, idle (would be removed)"; continue; fi
    rm -rf "$v" "$v.log" "$v.build.lock" && echo "venv gc: removed $v ($age days unused)"
  done
  return 0
}
case ${1:-} in
  key) key_of "${2:-uv.lock}" ;;
  ensure) shift; ensure "$@" ;;
  gc) shift; gc "$@" ;;
  _build) shift; _build "$@" ;;
  *) echo "usage: sh tools/felix-venv.sh key|ensure|gc ..." >&2; exit 2 ;;
esac
