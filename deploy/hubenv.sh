#!/bin/sh
# sh deploy/hubenv.sh <sim|real> KEY=VALUE: set one key of a hub's environment ($SP2_STATE_DIR, default ~/sp2-state: env/<svc>.env, read by deploy/hooks/launch.sh at
# launch) and restart that hub so it takes it. Runs on felix through jobdesk (.jobdesk.toml rule `over = "felix"`). The file is copied to
# <svc>.env.bak-<UTC stamp> first; the old and new lines are printed. A key the file lacks is appended.
set -eu
svc=${1:-}; kv=${2:-}
case $svc in sim|real) ;; *) echo "usage: sh deploy/hubenv.sh <sim|real> KEY=VALUE" >&2; exit 64 ;; esac
key=${kv%%=*}
case $kv in *=*) ;; *) echo "hubenv: '$kv' is not KEY=VALUE" >&2; exit 64 ;; esac
case $key in ''|*[!A-Z0-9_]*) echo "hubenv: '$key' is not an environment name (A-Z, 0-9, _)" >&2; exit 64 ;; esac
f="${SP2_STATE_DIR:-$HOME/sp2-state}/env/$svc.env"
[ -f "$f" ] || { echo "hubenv: $f does not exist (deploy the $svc hub first: sh deploy/deploy-felix.sh $svc <sha>)" >&2; exit 1; }
cp "$f" "$f.bak-$(date -u +%Y%m%dT%H%M%SZ)"
old=$(grep "^$key=" "$f" || true)
grep -v "^$key=" "$f" > "$f.tmp"
printf '%s\n' "$kv" >> "$f.tmp"
mv "$f.tmp" "$f"
echo "hubenv: $svc: ${old:-($key unset)} -> $kv"
launchctl kickstart -k "gui/$(id -u)/com.stewart2.$svc"
echo "hubenv: com.stewart2.$svc restarted"
