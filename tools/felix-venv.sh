#!/bin/sh
# sh tools/felix-venv.sh key [<uv.lock> <group>]           — the venv key: sha256 of the lock file and the group (default uv.lock, rl)
# sh tools/felix-venv.sh ensure <cache dir> [<group>]       — run in a checkout: the venv for this checkout's uv.lock is <cache dir>/<key>,
#                                                            built once (uv sync --frozen, bounded by SP2_FELIX_SYNC_S, default 900 s; its
#                                                            log beside it: <venv>.log) and stamped LAST (<venv>/.sp2-stamp holds the key).
#                                                            A stamp that is missing or names another key means a rebuild; a partial build
#                                                            (no stamp) is removed first. Prints the venv path on stdout; "present" or
#                                                            "built in N s" on stderr. Exit 1 with the log's tail when the build fails.
# sh tools/felix-venv.sh gc <cache dir> [<days>]            — report only (never deletes): venvs older than <days> (default 7) with no
#                                                            process running from them.
#
# X25 (the wedge surface): every run used to `uv sync` its own worktree (silent, unbounded). Now a gate whose key is stamped uses the venv as it
# is; a build happens once per key, one at a time (lockf: a waiter says so), so two runs of the same lock never race a venv.
set -eu

sha() {  # sha <file>: the file's sha256, hex
  if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | cut -d' ' -f1; else shasum -a 256 "$1" | cut -d' ' -f1; fi
}
key_of() {  # key_of <lock> <group>: the lock's hash and the group, hashed together
  printf '%s %s\n' "$(sha "$1")" "$2" | sha /dev/stdin
}
stamp_ok() {  # stamp_ok <venv> <key>: the stamp names this key and the venv's python is there (a partial build has no stamp)
  [ -f "$1/.sp2-stamp" ] && [ "$(cat "$1/.sp2-stamp")" = "$2" ] && [ -e "$1/bin/python" ]
}
_build() {  # _build <venv> <key> <group> <bound>: the one build, run under the build lock (by build). Re-checks the stamp first.
  venv=$1 key=$2 group=$3 bound=$4
  if stamp_ok "$venv" "$key"; then return 0; fi  # another run built it while we waited
  rm -rf "$venv"
  s=$(date +%s)
  if ! UV_PROJECT_ENVIRONMENT="$venv" perl -e 'alarm shift; exec @ARGV' "$bound" nice -n 10 uv sync --frozen --group "$group" >"$venv.log" 2>&1; then
    echo "venv $key: uv sync did not finish ($bound s, or it failed); its log: $venv.log" >&2
    tail -n 8 "$venv.log" >&2
    rm -rf "$venv"
    return 1
  fi
  printf '%s\n' "$key" >"$venv/.sp2-stamp.tmp" && mv "$venv/.sp2-stamp.tmp" "$venv/.sp2-stamp"  # the stamp is last, and atomic
  echo "venv $key: built in $(( $(date +%s) - s )) s" >&2
}
build() {  # build <venv> <key> <group>: one build at a time per key; a waiter says so; the wait itself is bounded
  bound=${SP2_FELIX_SYNC_S:-900}
  if ! lockf -k -s -t 0 "$1.build.lock" true 2>/dev/null; then
    echo "venv $2: another run is building it: waiting (its log: $1.log)" >&2
  fi
  lockf -k -t "$bound" "$1.build.lock" sh "$0" _build "$1" "$2" "$3" "$bound" || {
    echo "venv $2: the build failed, or the wait for the build lock ran out ($bound s)" >&2
    return 1
  }
}
ensure() {  # ensure <cache dir> [<group>]: this checkout's venv, built if need be; prints its path
  cache=$1 group=${2:-rl}
  [ -f uv.lock ] || { echo "venv: no uv.lock in $(pwd)" >&2; return 2; }
  key=$(key_of uv.lock "$group")
  venv=$cache/$key
  mkdir -p "$cache"
  if stamp_ok "$venv" "$key"; then echo "venv $key: present" >&2; echo "$venv"; return 0; fi
  build "$venv" "$key" "$group" || return 1
  stamp_ok "$venv" "$key" || { echo "venv $key: no stamp after the build" >&2; return 1; }
  echo "$venv"
}
gc() {  # gc <cache dir> [<days>]: REPORT ONLY. A venv older than <days>, with no process running from it, is named; nothing is removed.
  cache=$1 days=${2:-7}
  [ -d "$cache" ] || { echo "venv gc: no $cache"; return 0; }
  now=$(date +%s)
  for v in "$cache"/*/; do
    [ -d "$v" ] || continue
    v=${v%/}
    mt=$(stat -f %m "$v" 2>/dev/null || stat -c %Y "$v")
    age=$(( (now - mt) / 86400 ))
    if pgrep -f "$v" >/dev/null 2>&1; then use=in-use; else use=idle; fi
    [ "$age" -lt "$days" ] || echo "venv gc: $v is $age days old, $use (report only: remove by hand if you mean to)"
  done
  return 0
}
case ${1:-} in
  key) key_of "${2:-uv.lock}" "${3:-rl}" ;;
  ensure) shift; ensure "$@" ;;
  gc) shift; gc "$@" ;;
  _build) shift; _build "$@" ;;
  *) echo "usage: sh tools/felix-venv.sh key|ensure|gc ..." >&2; exit 2 ;;
esac
