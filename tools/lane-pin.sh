#!/bin/bash
# Sourced (bash) by tools/lane-remote.sh and tools/run.sh: the commands that stay on this Mac. The caller sets $all (the command's words).
#   timing_cmd   0 when the command times or serves (host.perf, timeline, space.bench, host.server): another CPU makes its number meaningless
#   may_pin      0 (and $why) when the command may run tests marked timing (RTF or wall time: only oscar measures them): `-m timing`, a named
#                file (`::node ids` stripped) with `mark.timing`, a directory or no file at all unless the marker expression says `not timing`,
#                `npm test` and its kin
timing_cmd() { case $all in *host.perf*|*timeline*|*space.bench*|*host.server*|*"npm run serve"*) return 0 ;; esac; return 1; }
may_pin() {
  local a skip=0 nfile=0 ndir=0
  case $all in *"npm test"*|*"npm run test"*|*test:changed*) why="the test suite"; return 0 ;; esac
  case $all in *pytest*) ;; *) return 1 ;; esac
  if printf '%s' "$all" | sed 's/not  *timing//g' | grep -Eq "(^|[ '\"=(])timing([ '\"):]|\$)"; then why="timing tests"; return 0; fi
  printf '%s' "$all" | grep -Eq 'not  *timing' && skip=1
  set -f
  for a in $all; do
    a=${a//\'/}; a=${a//\"/}; a=${a%%::*}
    case $a in
      *.py) nfile=$((nfile + 1))
        if [ -f "$a" ] && grep -Eq '^[[:space:]]*(@pytest\.mark\.timing|pytestmark.*timing)' "$a"; then set +f; why="timing tests ($a)"; return 0; fi ;;
      -*) ;;
      *) [ ! -d "$a" ] || ndir=$((ndir + 1)) ;;
    esac
  done
  set +f
  if [ $skip -eq 0 ] && { [ $nfile -eq 0 ] || [ $ndir -gt 0 ]; }; then why="pytest on a directory or the whole suite (may include timing tests)"; return 0; fi
  return 1
}
