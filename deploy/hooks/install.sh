# Sourced by hwc's install.sh (hwc/ops/sh/install.sh) with $svc, $action, $phase, $state and $root set: the steps of this project's launchd jobs.
# lanewatch: an ad hoc watchdog (started by hand, its pid in ~/tmp/sp2/lanewatch.pid, its command line naming lanewatch.sh) is retired
# first, so two watchdogs never demote the same jobs; the service releases what the ad hoc one demoted (lanewatch.demoted).
[ "$svc" = lanewatch ] || return 0
case $phase in
  uninstalled)  # after the watchdog has stopped: the lane jobs it demoted go back to normal QoS
    sh "$root/tools/lanewatch.sh" --restore || echo "install: the lane jobs could not be restored (lanewatch.sh --restore)" >&2
    ;;
  install)
    _pidf="$HOME/tmp/sp2/lanewatch.pid"
    _pid=$(cat "$_pidf" 2>/dev/null)
    if [ -n "$_pid" ] && kill -0 "$_pid" 2>/dev/null && ps -o command= -p "$_pid" | grep -q lanewatch.sh; then
      kill "$_pid"  # TERM: the watchdog keeps no state the next start cannot read (lanewatch.demoted); the service's first safe tick releases the jobs
      _i=0
      while kill -0 "$_pid" 2>/dev/null && [ "$_i" -lt 10 ]; do sleep 1; _i=$((_i + 1)); done
      kill -0 "$_pid" 2>/dev/null && { echo "install: the ad hoc lanewatch ($_pid) did not stop within 10 s" >&2; exit 1; }
      echo "install: the ad hoc lanewatch ($_pid) is retired"
    fi
    mkdir -p "$HOME/tmp/sp2"  # the plist's log files live here
    ;;
esac
