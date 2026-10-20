# Sourced by tools/cloud-pull.sh, tools/cloud-ship.sh: a pull into a checkout (tools/cloud-pull.sh, usually in the background after a lane) is
# visible to whoever snapshots that checkout next. Without it, the next lane would take the half-pulled build products (the old files, a
# .pull.tmp) for the caller's own and ship them. A pull leaves a marker for as long as it runs:
#   $CLOUD_STATE/pull-active/<cksum of the checkout's path>.<pid>   "<pid> <log file or ->"
# cloud_pull_wait <checkout>: waits until no live pull into it is left (a marker whose pid is gone, or is not a cloud-pull, is a killed
# pull's: removed), says so on stderr, and afterwards repeats what those pulls reported as kept or failed (the log of a background pull is
# otherwise read by nobody). SP2_PULL_WAIT_MAX_S (900): after that it goes on anyway, with a warning.
pull_mark_dir() { echo "${CLOUD_STATE:-$HOME/.cache/sp2-cloud}/pull-active"; }

# pull_mark <checkout> <pid> <log>: writes the marker and prints its path
pull_mark() {
  local d f
  d=$(pull_mark_dir); mkdir -p "$d"
  f=$d/$(printf '%s' "$1" | cksum | cut -d' ' -f1).$2
  echo "$2 ${3:--}" > "$f"
  echo "$f"
}

# _pull_alive <marker>: its pid is a running cloud-pull
_pull_alive() {
  local pid
  pid=$(cut -d' ' -f1 "$1" 2>/dev/null) || return 1
  [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null && ps -o command= -p "$pid" 2>/dev/null | grep -q 'cloud-pull'
}

cloud_pull_wait() {
  local d key f live logs= waited=0 said=0 max=${SP2_PULL_WAIT_MAX_S:-900} log
  set -- "$(cd "$1" && pwd -P)"; d=$(pull_mark_dir); key=$(printf "%s" "$1" | cksum | cut -d" " -f1)
  while :; do
    live=0
    for f in "$d/$key".*; do
      [ -e "$f" ] || continue
      if _pull_alive "$f"; then
        live=1; log=$(cut -d' ' -f2- "$f"); case " $logs " in *" $log "*) ;; *) logs="$logs $log" ;; esac
      else rm -f "$f"; fi
    done
    [ $live -eq 1 ] || break
    if [ $waited -ge "$max" ]; then echo "lane: a pull into $1 is still running after $max s; going on without it (its products may be half there)" >&2; return 0; fi
    [ $said -eq 1 ] || { echo "lane: waiting for the pull of build products into $1 (the previous job's)" >&2; said=1; }
    sleep 1; waited=$((waited + 1))
  done
  for log in $logs; do
    [ "$log" != - ] && [ -f "$log" ] || continue
    grep -E 'changed here since the ship|could not fetch|is not in S3' "$log" >&2 || :
  done
}
