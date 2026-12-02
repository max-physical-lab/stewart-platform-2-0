#!/bin/sh
# deploy/install.sh <sim|real|camd|backup|lanewatch|resume> [--uninstall|status]: (re)load com.stewart2.<svc> in this user's launchd from its
# template (deploy/launchd/<label>.plist.in, @HOME@ and @SVC@ filled in). Idempotent: an installed plist equal to the rendering, loaded,
# is left alone. `real` passes the deploy gate first (host/tools/deploygate.py, the same gate as deploy-felix.sh): bootstrapping it
# starts the hub that owns the G474. --uninstall boots it out and moves the plist to ~/sp2-state/legacy/ (kept, not deleted).
# status prints whether the plist is installed and whether launchd has it loaded.
# lanewatch: an ad hoc watchdog (started by hand, its pid in ~/tmp/sp2/lanewatch.pid, its command line naming lanewatch.sh) is retired
# first, so two watchdogs never demote the same jobs; the service releases what the ad hoc one demoted (lanewatch.demoted).
# Run on felix from a checkout that has the template (the deploy dir or the main checkout).
set -u
svc=${1:-} action=${2:-install}
here=$(cd "$(dirname "$0")" && pwd)
. "$here/endpoints.sh"
names=$(sp2_services "$here/endpoints.json") && jobs=$(sp2_jobs "$here/endpoints.json") || { echo "install: needs jq and $here/endpoints.json" >&2; exit 78; }
sp2_has "$names|$jobs" "$svc" || { echo "usage: sh deploy/install.sh $names|$jobs [--uninstall|status]" >&2; exit 64; }
case $action in install | --uninstall | status) ;; *) echo "install: unknown option $action" >&2; exit 64 ;; esac
label=com.stewart2.$svc
domain=gui/$(id -u)
state=${SP2_STATE_DIR:-$HOME/sp2-state}
dest="$HOME/Library/LaunchAgents/$label.plist"

if [ "$action" = status ]; then
  if [ -e "$dest" ]; then echo "installed: $dest"; else echo "installed: no"; fi
  if launchctl print "$domain/$label" >/dev/null 2>&1; then echo "loaded: yes"; else echo "loaded: no"; fi
  exit 0
fi

if [ "$action" = --uninstall ]; then
  launchctl bootout "$domain/$label" 2>/dev/null || true
  if [ "$svc" = lanewatch ]; then  # after the watchdog has stopped: the lane jobs it demoted go back to normal QoS
    sh "$(dirname "$here")/tools/lanewatch.sh" --restore || echo "install: the lane jobs could not be restored (lanewatch.sh --restore)" >&2
  fi
  if [ -e "$dest" ]; then
    mkdir -p "$state/legacy"
    mv -f "$dest" "$state/legacy/$label.plist.$(date -u +%Y%m%d-%H%M%S)"
  fi
  echo "install: $label unloaded; its plist is in $state/legacy/"
  exit 0
fi

if [ "$svc" = lanewatch ]; then
  pidf="$HOME/tmp/sp2/lanewatch.pid"
  pid=$(cat "$pidf" 2>/dev/null)
  if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null && ps -o command= -p "$pid" | grep -q lanewatch.sh; then
    kill "$pid"  # TERM: the watchdog keeps no state the next start cannot read (lanewatch.demoted); the service's first safe tick releases the jobs
    i=0
    while kill -0 "$pid" 2>/dev/null && [ "$i" -lt 10 ]; do sleep 1; i=$((i + 1)); done
    kill -0 "$pid" 2>/dev/null && { echo "install: the ad hoc lanewatch ($pid) did not stop within 10 s" >&2; exit 1; }
    echo "install: the ad hoc lanewatch ($pid) is retired"
  fi
  mkdir -p "$HOME/tmp/sp2"  # the plist's log files live here
fi

if [ "$svc" = real ]; then
  (cd "$(dirname "$here")" && uv run --frozen python -m host.tools.deploygate real) || { echo "install: the deploy gate refuses real (above)" >&2; exit 2; }
fi
tmp=$(mktemp "${TMPDIR:-/tmp}/sp2-plist.XXXXXX")
trap 'rm -f "$tmp"' EXIT
sed -e "s|@HOME@|$HOME|g" -e "s|@SVC@|$svc|g" "$here/launchd/$label.plist.in" > "$tmp" || exit 1
if command -v plutil >/dev/null 2>&1; then  # launchd is macOS only: a host without plutil cannot load the plist anyway, so there is nothing to lint
  plutil -lint "$tmp" >/dev/null || { echo "install: the rendered $label plist does not lint" >&2; exit 1; }
else
  echo "install: no plutil on this host: $label is not linted (launchd is macOS only)" >&2
fi
if cmp -s "$tmp" "$dest" && launchctl print "$domain/$label" >/dev/null 2>&1; then
  echo "install: $label is installed and loaded as rendered: nothing to do"
  exit 0
fi
[ ! -e "$dest" ] || diff -u "$dest" "$tmp" || true
mkdir -p "$state/logs" "$HOME/Library/LaunchAgents"
launchctl bootout "$domain/$label" 2>/dev/null || true
cp "$tmp" "$dest"
chmod 644 "$dest"
launchctl bootstrap "$domain" "$dest" || { echo "install: launchctl bootstrap $label failed" >&2; exit 1; }
echo "install: $label loaded ($dest)"
