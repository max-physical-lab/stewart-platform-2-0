#!/bin/sh
# deploy/install.sh <sim|real|camd|backup> [--uninstall]: (re)load com.stewart2.<svc> in this user's launchd from its template
# (deploy/launchd/<label>.plist.in, @HOME@ and @SVC@ filled in). Idempotent: an installed plist equal to the rendering, loaded,
# is left alone. `real` passes the deploy gate first (host/deploygate.py, the same gate as deploy-felix.sh): bootstrapping it
# starts the hub that owns the G474. --uninstall boots it out and moves the plist to ~/sp2-state/legacy/ (kept, not deleted).
# Run on felix from a checkout that has the template (the deploy dir or the main checkout).
set -u
svc=${1:-} action=${2:-install}
case $svc in sim | real | camd | backup) ;; *) echo "usage: sh deploy/install.sh sim|real|camd|backup [--uninstall]" >&2; exit 64 ;; esac
case $action in install | --uninstall) ;; *) echo "install: unknown option $action" >&2; exit 64 ;; esac
here=$(cd "$(dirname "$0")" && pwd)
label=com.stewart2.$svc
domain=gui/$(id -u)
state=${SP2_STATE_DIR:-$HOME/sp2-state}
dest="$HOME/Library/LaunchAgents/$label.plist"

if [ "$action" = --uninstall ]; then
  launchctl bootout "$domain/$label" 2>/dev/null || true
  if [ -e "$dest" ]; then
    mkdir -p "$state/legacy"
    mv -f "$dest" "$state/legacy/$label.plist.$(date -u +%Y%m%d-%H%M%S)"
  fi
  echo "install: $label unloaded; its plist is in $state/legacy/"
  exit 0
fi

if [ "$svc" = real ]; then
  (cd "$(dirname "$here")" && uv run --frozen python -m host.deploygate real) || { echo "install: the deploy gate refuses real (above)" >&2; exit 2; }
fi
tmp=$(mktemp "${TMPDIR:-/tmp}/sp2-plist.XXXXXX")
trap 'rm -f "$tmp"' EXIT
sed -e "s|@HOME@|$HOME|g" -e "s|@SVC@|$svc|g" "$here/launchd/$label.plist.in" > "$tmp" || exit 1
plutil -lint "$tmp" >/dev/null || { echo "install: the rendered $label plist does not lint" >&2; exit 1; }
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
