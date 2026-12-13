#!/bin/sh
# Stands in for ~/.local/bin/jobdesk (SP2_JOBDESK) in the lane's tests: every call is written to $FAKE_JOBDESK/calls; `exec` runs the
# command as the real one does (a child's output and exit code); the answers come from files a test writes there.
d=$FAKE_JOBDESK
echo "$*" >>"$d/calls"
verb=$1
shift
case $verb in
  room) printf '{"cpu": 8, "gb": 8, "max": %s, "waiting": 0, "idle": true}\n' "$(cat "$d/max" 2>/dev/null || echo 12)" ;;
  fit) cat "$d/fit" 2>/dev/null || echo "1 0.00" ;;
  place) [ ! -e "$d/noplace" ] || { echo "jobdesk place: no machine answered" >&2; exit 1; }  # $d/noplace: the placement fails
    cat "$d/place" 2>/dev/null || echo here  # where `jobdesk place` says a job goes (a test writes the name)
    echo "jobdesk place: fake answer" >&2 ;;
  busy)  # 0 when a job "runs" in that checkout (a line of $d/busy), 10 when free; $d/mute: no answer
    [ ! -e "$d/mute" ] || exit 1
    grep -qx "$1" "$d/busy" 2>/dev/null && exit 0
    exit 10 ;;
  board) echo "== fake board" ;;
  node) echo "u@$2" ;;  # `node ssh NAME`: a machine of its table
  exec)
    while [ $# -gt 0 ] && [ "$1" != -- ]; do shift; done
    shift
    exec "$@" ;;
  *) echo "fake jobdesk: unknown verb $verb" >&2; exit 2 ;;
esac
