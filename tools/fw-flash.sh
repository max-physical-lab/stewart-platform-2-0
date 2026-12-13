#!/bin/sh
# A planned G474 reset, the one way (#938): settle the plate, stop the real hub, flash, start the hub, wait for it to be up.
#   sh tools/fw-flash.sh <firmware.bin>     (the caller's env: UV_PROJECT_ENVIRONMENT / SP2_STATE_DIR of the deploy, as for any host.client)
# Every reset cuts the drives' supply, so a plate still holding or still sagging then sags unseen and its whole turns cannot be told apart (the
# hub's `fw settle`, host/session/settle.py: release, wait for rest, write the pose), after a move home when the drives are on (gravity's torque on the
# legs is lowest there: #938's 10.3 deg sag was from a sweep pose; the gearbox holds a released plate, backlash at home <= 0.7 deg). Settling is a
# step, not a gate: with no live hub (or one that refuses) the flash goes on and the line says NOT SETTLED. The hub is stopped for the flash and started after it only when launchd had it loaded.
# The reset is the flasher's (firmware/g474/flash.sh; SP2_FLASHER overrides it for the tests); the hub restores the supply itself afterwards (#912).
set -u
bin=${1:?usage: sh tools/fw-flash.sh <firmware.bin>}
root=$(cd "$(dirname "$0")/.." && pwd)
cd "$root" || exit 2
hub=${SP2_HUB:-real}
label=gui/$(id -u)/com.stewart2.real
plist=$HOME/Library/LaunchAgents/com.stewart2.real.plist
poll=${SP2_FLASH_POLL:-3}
C() { uv run --frozen --no-sync python -m host.client --hub "$hub" "$@" 2>&1 | tail -1; }

st=$(C status)
case "$st" in
*'"power": "on"'*) # (drives on: home first; a refused or failed move does not stop the rest)
    m=$(C --timeout 180 move --target home)
    case "$m" in *'"ok": true'*) echo "moved home" ;; *) echo "NOT HOME: ${m:-no answer}" ;; esac
    ;;
esac
r=$(C --timeout 40 fw settle)
case "$r" in
*'"settled": true'*) echo "settled: $(echo "$r" | cut -c1-600)" ;;
*) echo "NOT SETTLED: ${r:-no answer} (the flash goes on)" ;;
esac

booted_out=0
if launchctl print "$label" >/dev/null 2>&1; then
    launchctl bootout "$label" && booted_out=1
    i=0
    while pgrep -f "host.server 8731" >/dev/null 2>&1 && [ $i -lt 30 ]; do
        i=$((i + 1))
        sleep 0.5
    done
fi

sh "${SP2_FLASHER:-firmware/g474/flash.sh}" "$bin"
rc=$?

if [ "$booted_out" = 1 ]; then
    sleep "$poll"
    launchctl bootstrap "gui/$(id -u)" "$plist" || echo "the hub did not start again: launchctl bootstrap $plist" >&2
    s=
    i=0
    while [ $i -lt 40 ]; do
        i=$((i + 1))
        sleep "$poll"
        s=$(C status)
        case "$s" in *'"motor": "on"'*'"fault": null'*) break ;; esac
    done
    echo "hub after the flash: $(echo "$s" | cut -c1-300)"
fi
exit $rc
