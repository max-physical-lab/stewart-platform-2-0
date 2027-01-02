#!/bin/sh
# The first contact with the gimbal's CANable2, in order; it stops at the first step that does not pass. No motor supply is
# needed. A person is asked to hold BOOT once and to replug the cable ten times.
#   sh firmware/g474/first_contact.sh <backup dir, outside the repository>
# (build first: pio run -d firmware/g474 -e canable2 -e canable2_bootdrill). A rerun keeps the backup already there.
# Back to the old firmware, at any time (BOOT held while plugging in): dfu-util -a 0 -s 0x08000000:leave -D <backup dir>/flash.bin
set -eu
dir=${1:?usage: first_contact.sh <backup dir>}
here=$(cd "$(dirname "$0")" && pwd)
export SP2_BUILD_MACHINE=gimbal
good=$here/.pio/build/canable2/firmware.bin
drill=$here/.pio/build/canable2_bootdrill/firmware.bin
dfu=$(command -v dfu-util || echo "$HOME/.platformio/packages/tool-dfuutil/bin/dfu-util")
target() { uv run --frozen --no-sync --project "$here/../.." python "$here/target.py" "$@"; }
in_dfu() { "$dfu" -l 2>/dev/null | grep -q '0483:df11'; }
have_port() { [ -n "$(target port gimbal 2>/dev/null)" ]; }
die() { echo "FAIL: $*" >&2; exit 1; }
pass() { echo "PASS: $*"; }
# <seconds> <what is awaited> <command...>: until the command succeeds
await() {
    limit=$(($(date +%s) + $1))
    what=$2
    shift 2
    until "$@"; do
        [ "$(date +%s)" -lt "$limit" ] || die "no $what"
        sleep 0.5
    done
}
no_port() { ! have_port; }

for image in "$good" "$drill"; do [ -f "$image" ] || die "not built: $image"; done

if [ ! -f "$dir/report.txt" ]; then
    echo "USB as it is plugged in now:"
    ioreg -p IOUSB -l -w0 | grep -E '"(USB Product Name|USB Vendor Name|idVendor|idProduct)"' || true
    echo ">> unplug, hold BOOT, plug in"
    await 120 "DFU device" in_dfu
    # listing, flash size, IDCODE, option bytes (read protection off), the whole old firmware; writes nothing
    sh "$here/flash.sh" --read-only "$dir" || die "identify and backup"
    pass "identified and backed up in $dir"
fi

# checks the image, the die and the flash size against the board, writes, waits for the serial port
if ! in_dfu && ! have_port; then
    echo ">> hold BOOT, plug in"
    await 120 "DFU device" in_dfu
fi
sh "$here/flash.sh" "$good" || die "first flash"
target booted gimbal || die "first boot"
pass "flashed and booted"

for n in 1 2 3 4 5 6 7 8 9 10; do
    echo ">> unplug ($n/10)"
    await 120 "unplug" no_port
    echo ">> plug in, BOOT not held"
    await 120 "serial port after the plug" have_port
    sleep 1
    target booted gimbal || die "cold boot $n"
done
pass "10 cold boots"

# each one: DFU! (a software reset into the ROM), the write, leave
for n in 1 2 3 4 5 6 7 8 9 10; do
    sh "$here/flash.sh" "$good" || die "soft reset $n"
    sleep 1
    target booted gimbal || die "boot after soft reset $n"
done
pass "10 soft resets"

# the drill image faults on every boot: the watchdog resets it until the ROM's DFU, by itself, and the good image goes back
sh "$here/bootdrill.sh" "$drill" "$good" || die "watchdog reset drill"
target booted gimbal || die "boot after the drill"
pass "watchdog reset: the board recovers with no person"
